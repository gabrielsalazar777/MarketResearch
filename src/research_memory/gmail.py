"""Read-only Gmail newsletter sync for local Research Memory inboxes."""

from __future__ import annotations

import base64
import hashlib
import json
import secrets
import time
import webbrowser
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime, timezone
from email import policy
from email.parser import BytesParser
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any, Callable, Dict, Mapping, Optional
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlencode, urlparse
from urllib.request import Request, urlopen

GMAIL_READONLY_SCOPE = "https://www.googleapis.com/auth/gmail.readonly"
DEFAULT_GMAIL_QUERY = "from:noreply@news.bloomberg.com newer_than:2d"
DEFAULT_GMAIL_MAX_RESULTS = 25
DEFAULT_CREDENTIALS_PATH = Path("secrets/gmail-oauth-client.json")
DEFAULT_TOKEN_PATH = Path("secrets/gmail-token.json")
DEFAULT_STATE_PATH = Path("data/gmail/newsletter-sync-state.json")

JsonRequester = Callable[
    [str, str, Optional[Mapping[str, str]], Optional[bytes]],
    Dict[str, Any],
]


@dataclass(frozen=True)
class OAuthClientCredentials:
    client_id: str
    client_secret: str
    auth_uri: str
    token_uri: str


@dataclass(frozen=True)
class SyncedEmail:
    gmail_message_id: str
    message_id: str
    subject: str
    path: str
    sha256: str
    status: str


@dataclass(frozen=True)
class GmailSyncResult:
    status: str
    query: str
    max_results: int
    messages_matched: int = 0
    files_downloaded: int = 0
    messages_skipped: int = 0
    output_dir: str = ""
    log_path: str = ""
    skipped_reason: str = ""
    files: list[SyncedEmail] = field(default_factory=list)


class GmailSyncError(RuntimeError):
    """Raised when Gmail sync cannot continue safely."""


class HttpJsonError(GmailSyncError):
    """Raised when an HTTP JSON endpoint returns an error response."""


def http_json_request(
    method: str,
    url: str,
    headers: Optional[Mapping[str, str]] = None,
    body: Optional[bytes] = None,
) -> Dict[str, Any]:
    request = Request(url, data=body, method=method, headers=dict(headers or {}))
    try:
        with urlopen(request, timeout=30) as response:  # noqa: S310 - Google HTTPS only.
            payload = response.read()
    except HTTPError as exc:  # pragma: no cover - network failures are environment-specific.
        detail = http_error_detail(exc)
        raise HttpJsonError(f"{method} {url} failed: HTTP {exc.code}: {detail}") from exc
    except Exception as exc:  # pragma: no cover - network failures are environment-specific.
        raise HttpJsonError(f"{method} {url} failed: {exc}") from exc
    if not payload:
        return {}
    return json.loads(payload.decode("utf-8"))


def http_error_detail(exc: HTTPError) -> str:
    raw = exc.read()
    if not raw:
        return exc.reason
    text = raw.decode("utf-8", errors="replace")
    try:
        payload = json.loads(text)
    except json.JSONDecodeError:
        return text[:500]
    if isinstance(payload, dict):
        error = payload.get("error")
        description = payload.get("error_description")
        if description:
            return f"{error}: {description}" if error else str(description)
        if error:
            return str(error)
    return text[:500]


def credentials_candidates(base_dir: Path) -> list[Path]:
    candidates = [base_dir / DEFAULT_CREDENTIALS_PATH]
    candidates.extend(sorted(base_dir.glob("client_secret*.json")))
    return candidates


def resolve_credentials_path(
    base_dir: Path,
    explicit_path: Optional[Path] = None,
) -> Optional[Path]:
    if explicit_path:
        return explicit_path if explicit_path.exists() else None
    for candidate in credentials_candidates(base_dir):
        if candidate.exists():
            return candidate
    return None


def load_oauth_client_credentials(path: Path) -> OAuthClientCredentials:
    payload = json.loads(path.read_text(encoding="utf-8"))
    client = payload.get("installed") or payload.get("web")
    if not isinstance(client, dict):
        raise GmailSyncError("OAuth client JSON must contain an installed or web client.")
    missing = [
        key
        for key in ("client_id", "auth_uri", "token_uri")
        if not str(client.get(key) or "").strip()
    ]
    if missing:
        raise GmailSyncError(f"OAuth client JSON is missing: {', '.join(missing)}")
    return OAuthClientCredentials(
        client_id=str(client["client_id"]),
        client_secret=str(client.get("client_secret") or ""),
        auth_uri=str(client["auth_uri"]),
        token_uri=str(client["token_uri"]),
    )


def token_is_valid(token: Mapping[str, Any]) -> bool:
    access_token = str(token.get("access_token") or "")
    expires_at = float(token.get("expires_at") or 0)
    return bool(access_token and expires_at > time.time() + 60)


def load_token(path: Path) -> Dict[str, Any]:
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def save_json_private(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
    try:
        path.chmod(0o600)
    except OSError:
        pass


def token_payload_with_expiry(payload: Mapping[str, Any]) -> Dict[str, Any]:
    token = dict(payload)
    expires_in = int(token.get("expires_in") or 0)
    if expires_in:
        token["expires_at"] = time.time() + expires_in
    return token


def post_token_request(
    credentials: OAuthClientCredentials,
    form: Mapping[str, str],
    requester: JsonRequester,
) -> Dict[str, Any]:
    body = urlencode(form).encode("utf-8")
    headers = {"Content-Type": "application/x-www-form-urlencoded"}
    payload = requester("POST", credentials.token_uri, headers, body)
    if "error" in payload:
        raise GmailSyncError(f"OAuth token request failed: {payload.get('error')}")
    return token_payload_with_expiry(payload)


def refresh_access_token(
    credentials: OAuthClientCredentials,
    token: Mapping[str, Any],
    requester: JsonRequester,
) -> Dict[str, Any]:
    refresh_token = str(token.get("refresh_token") or "")
    if not refresh_token:
        return {}
    refreshed = post_token_request(
        credentials,
        {
            "client_id": credentials.client_id,
            "client_secret": credentials.client_secret,
            "refresh_token": refresh_token,
            "grant_type": "refresh_token",
        },
        requester,
    )
    if "refresh_token" not in refreshed:
        refreshed["refresh_token"] = refresh_token
    return refreshed


def pkce_pair() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(64)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")
    return verifier, challenge


def run_loopback_oauth(
    credentials: OAuthClientCredentials,
    requester: JsonRequester,
    open_browser: bool = True,
) -> Dict[str, Any]:
    state = secrets.token_urlsafe(24)
    verifier, challenge = pkce_pair()
    server = HTTPServer(("localhost", 0), OAuthCallbackHandler)
    redirect_uri = f"http://localhost:{server.server_port}/"
    auth_url = build_authorization_url(credentials, redirect_uri, state, challenge)
    print("Opening Google OAuth consent in your browser.")
    print(f"If the browser does not open, visit this URL:\n{auth_url}")
    if open_browser:
        webbrowser.open(auth_url)
    server.handle_request()
    result = getattr(server, "oauth_result", {})
    if result.get("error"):
        raise GmailSyncError(f"OAuth authorization failed: {result['error']}")
    if result.get("state") != state or not result.get("code"):
        raise GmailSyncError("OAuth callback did not include the expected authorization code.")
    return post_token_request(
        credentials,
        {
            "client_id": credentials.client_id,
            "client_secret": credentials.client_secret,
            "code": result["code"],
            "code_verifier": verifier,
            "grant_type": "authorization_code",
            "redirect_uri": redirect_uri,
        },
        requester,
    )


class OAuthCallbackHandler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802 - stdlib handler method name.
        parsed = urlparse(self.path)
        params = parse_qs(parsed.query)
        self.server.oauth_result = {  # type: ignore[attr-defined]
            key: values[0] for key, values in params.items() if values
        }
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.end_headers()
        self.wfile.write(b"Research Memory Gmail authorization complete. You can close this tab.")

    def log_message(self, format: str, *args: Any) -> None:
        return


def build_authorization_url(
    credentials: OAuthClientCredentials,
    redirect_uri: str,
    state: str,
    code_challenge: str,
) -> str:
    return (
        credentials.auth_uri
        + "?"
        + urlencode(
            {
                "client_id": credentials.client_id,
                "redirect_uri": redirect_uri,
                "response_type": "code",
                "scope": GMAIL_READONLY_SCOPE,
                "access_type": "offline",
                "prompt": "consent",
                "state": state,
                "code_challenge": code_challenge,
                "code_challenge_method": "S256",
            }
        )
    )


def get_access_token(
    credentials_path: Path,
    token_path: Path,
    requester: JsonRequester = http_json_request,
    open_browser: bool = True,
) -> str:
    credentials = load_oauth_client_credentials(credentials_path)
    token = load_token(token_path)
    if token_is_valid(token):
        return str(token["access_token"])
    refresh_failed = False
    try:
        refreshed = refresh_access_token(credentials, token, requester)
    except GmailSyncError as exc:
        refresh_failed = True
        if not open_browser:
            raise GmailSyncError(
                "Stored Gmail OAuth token could not be refreshed. "
                "Run without --no-browser to reauthorize Gmail."
            ) from exc
        print("Stored Gmail OAuth token could not be refreshed; starting browser reauthorization.")
        refreshed = {}
    if refreshed and token_is_valid(refreshed):
        save_json_private(token_path, refreshed)
        return str(refreshed["access_token"])
    if not open_browser:
        raise GmailSyncError(
            "No valid Gmail OAuth token is available. Run without --no-browser "
            "to authorize Gmail."
        )
    authorized = run_loopback_oauth(credentials, requester, open_browser=open_browser)
    if not refresh_failed and not authorized.get("refresh_token") and token.get("refresh_token"):
        authorized["refresh_token"] = token["refresh_token"]
    save_json_private(token_path, authorized)
    return str(authorized["access_token"])


class GmailApiClient:
    def __init__(
        self,
        access_token: str,
        requester: JsonRequester = http_json_request,
    ) -> None:
        self.access_token = access_token
        self.requester = requester

    def list_message_ids(self, query: str, max_results: int) -> list[str]:
        message_ids: list[str] = []
        next_page_token = ""
        while len(message_ids) < max_results:
            page_size = min(500, max_results - len(message_ids))
            params = {"q": query, "maxResults": str(page_size)}
            if next_page_token:
                params["pageToken"] = next_page_token
            url = f"https://gmail.googleapis.com/gmail/v1/users/me/messages?{urlencode(params)}"
            payload = self._get(url)
            message_ids.extend(str(item["id"]) for item in payload.get("messages", []))
            next_page_token = str(payload.get("nextPageToken") or "")
            if not next_page_token or not payload.get("messages"):
                break
        return message_ids[:max_results]

    def get_raw_message(self, message_id: str) -> bytes:
        params = urlencode({"format": "raw"})
        url = f"https://gmail.googleapis.com/gmail/v1/users/me/messages/{message_id}?{params}"
        payload = self._get(url)
        raw = str(payload.get("raw") or "")
        if not raw:
            raise GmailSyncError(f"Gmail message {message_id} did not include raw content.")
        return decode_base64url(raw)

    def _get(self, url: str) -> Dict[str, Any]:
        headers = {"Authorization": f"Bearer {self.access_token}"}
        payload = self.requester("GET", url, headers, None)
        if "error" in payload:
            raise GmailSyncError(f"Gmail API error: {payload['error']}")
        return payload


def decode_base64url(value: str) -> bytes:
    padding = "=" * (-len(value) % 4)
    return base64.urlsafe_b64decode((value + padding).encode("ascii"))


def load_sync_state(path: Path) -> Dict[str, Any]:
    if not path.exists():
        return {"messages": {}}
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload.get("messages"), dict):
        payload["messages"] = {}
    return payload


def email_headers(raw_email: bytes) -> tuple[str, str]:
    message = BytesParser(policy=policy.default).parsebytes(raw_email)
    return str(message.get("Message-ID") or ""), str(message.get("Subject") or "")


def safe_filename_part(value: str, fallback: str = "newsletter") -> str:
    allowed = []
    for char in value.lower():
        if char.isalnum():
            allowed.append(char)
        elif char in (" ", "-", "_"):
            allowed.append("-")
    collapsed = "-".join(part for part in "".join(allowed).split("-") if part)
    return (collapsed or fallback)[:80]


def unique_email_path(output_dir: Path, gmail_message_id: str, subject: str) -> Path:
    date_prefix = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    slug = safe_filename_part(subject)
    safe_id = safe_filename_part(gmail_message_id, fallback="gmail")
    candidate = output_dir / f"{date_prefix}-gmail-{safe_id}-{slug}.eml"
    counter = 2
    while candidate.exists():
        candidate = output_dir / f"{date_prefix}-gmail-{safe_id}-{slug}-{counter}.eml"
        counter += 1
    return candidate


def write_sync_log(base_dir: Path, result: GmailSyncResult) -> GmailSyncResult:
    logs_dir = base_dir / "data" / "logs"
    logs_dir.mkdir(parents=True, exist_ok=True)
    log_path = logs_dir / f"gmail-sync-{datetime.now().strftime('%Y%m%d-%H%M%S')}.json"
    updated = replace(result, log_path=str(log_path))
    log_path.write_text(json.dumps(asdict(updated), indent=2), encoding="utf-8")
    return updated


def skipped_result(base_dir: Path, query: str, max_results: int, reason: str) -> GmailSyncResult:
    return write_sync_log(
        base_dir,
        GmailSyncResult(
            status="skipped",
            query=query,
            max_results=max_results,
            skipped_reason=reason,
        ),
    )


def sync_gmail_newsletters(
    base_dir: Path,
    query: str = DEFAULT_GMAIL_QUERY,
    max_results: int = DEFAULT_GMAIL_MAX_RESULTS,
    credentials_path: Optional[Path] = None,
    token_path: Optional[Path] = None,
    state_path: Optional[Path] = None,
    force: bool = False,
    skip_if_missing_credentials: bool = False,
    requester: JsonRequester = http_json_request,
    open_browser: bool = True,
) -> GmailSyncResult:
    resolved_credentials = resolve_credentials_path(base_dir, credentials_path)
    if not resolved_credentials:
        reason = "No Gmail OAuth client JSON found."
        if skip_if_missing_credentials:
            return skipped_result(base_dir, query, max_results, reason)
        raise FileNotFoundError(reason)
    token_file = token_path or base_dir / DEFAULT_TOKEN_PATH
    state_file = state_path or base_dir / DEFAULT_STATE_PATH
    output_dir = base_dir / "inbox" / "newsletters"
    output_dir.mkdir(parents=True, exist_ok=True)
    state = load_sync_state(state_file)
    access_token = get_access_token(
        resolved_credentials,
        token_file,
        requester=requester,
        open_browser=open_browser,
    )
    client = GmailApiClient(access_token, requester=requester)
    message_ids = client.list_message_ids(query, max_results=max_results)
    files = download_messages(client, message_ids, output_dir, state, force=force)
    save_json_private(state_file, state)
    result = GmailSyncResult(
        status="ok",
        query=query,
        max_results=max_results,
        messages_matched=len(message_ids),
        files_downloaded=sum(1 for item in files if item.status == "downloaded"),
        messages_skipped=sum(1 for item in files if item.status == "skipped"),
        output_dir=str(output_dir),
        files=files,
    )
    return write_sync_log(base_dir, result)


def download_messages(
    client: GmailApiClient,
    message_ids: list[str],
    output_dir: Path,
    state: Dict[str, Any],
    force: bool = False,
) -> list[SyncedEmail]:
    files: list[SyncedEmail] = []
    messages = state.setdefault("messages", {})
    for gmail_message_id in message_ids:
        existing = messages.get(gmail_message_id)
        if existing and not force:
            files.append(
                SyncedEmail(
                    gmail_message_id=gmail_message_id,
                    message_id=str(existing.get("message_id") or ""),
                    subject=str(existing.get("subject") or ""),
                    path=str(existing.get("path") or ""),
                    sha256=str(existing.get("sha256") or ""),
                    status="skipped",
                )
            )
            continue
        raw_email = client.get_raw_message(gmail_message_id)
        message_id, subject = email_headers(raw_email)
        destination = unique_email_path(output_dir, gmail_message_id, subject)
        destination.write_bytes(raw_email)
        digest = hashlib.sha256(raw_email).hexdigest()
        record = {
            "message_id": message_id,
            "subject": subject,
            "path": str(destination),
            "sha256": digest,
            "downloaded_at": datetime.now(timezone.utc).isoformat(),
        }
        messages[gmail_message_id] = record
        files.append(
            SyncedEmail(
                gmail_message_id=gmail_message_id,
                message_id=message_id,
                subject=subject,
                path=str(destination),
                sha256=digest,
                status="downloaded",
            )
        )
    return files
