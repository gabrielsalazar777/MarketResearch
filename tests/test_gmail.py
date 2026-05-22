import base64
import json
import time
from email.message import EmailMessage
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from research_memory.gmail import (
    GmailApiClient,
    decode_base64url,
    load_oauth_client_credentials,
    resolve_credentials_path,
    sync_gmail_newsletters,
)


def raw_message(subject: str = "Markets Daily: AI IPOs") -> bytes:
    message = EmailMessage()
    message["Subject"] = subject
    message["From"] = "Bloomberg <noreply@news.bloomberg.com>"
    message["Date"] = "Wed, 20 May 2026 10:04:10 +0000"
    message["Message-ID"] = "<sample-newsletter@example.com>"
    message.set_content("A useful market note about AI infrastructure.")
    return message.as_bytes()


def encoded_raw_email(raw_email: bytes) -> str:
    return base64.urlsafe_b64encode(raw_email).decode("ascii").rstrip("=")


def write_credentials(path: Path) -> None:
    path.write_text(
        json.dumps(
            {
                "installed": {
                    "client_id": "client-id.apps.googleusercontent.com",
                    "client_secret": "client-secret",
                    "auth_uri": "https://accounts.google.com/o/oauth2/v2/auth",
                    "token_uri": "https://oauth2.googleapis.com/token",
                }
            }
        ),
        encoding="utf-8",
    )


class FakeGmailRequester:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []
        self.raw_email = raw_message()

    def __call__(self, method, url, headers=None, body=None):
        self.calls.append((method, url))
        if "messages?" in url:
            query = parse_qs(urlparse(url).query)
            assert query["q"] == ["from:noreply@news.bloomberg.com newer_than:2d"]
            assert headers == {"Authorization": "Bearer access-token"}
            if "pageToken" not in query:
                return {
                    "messages": [{"id": "gmail-1"}],
                    "nextPageToken": "next-page",
                }
            return {"messages": [{"id": "gmail-2"}]}
        if "/messages/gmail-1?" in url:
            return {"raw": encoded_raw_email(self.raw_email)}
        if "/messages/gmail-2?" in url:
            return {"raw": encoded_raw_email(raw_message("OpenAI IPO watch"))}
        raise AssertionError(f"Unexpected request: {method} {url}")


def test_decode_base64url_handles_missing_padding():
    encoded = encoded_raw_email(b"Subject: Test\n\nBody")

    decoded = decode_base64url(encoded)

    assert decoded == b"Subject: Test\n\nBody"


def test_resolve_and_load_oauth_credentials(tmp_path: Path):
    credentials_path = tmp_path / "secrets" / "gmail-oauth-client.json"
    credentials_path.parent.mkdir()
    write_credentials(credentials_path)

    resolved = resolve_credentials_path(tmp_path)
    credentials = load_oauth_client_credentials(resolved)

    assert resolved == credentials_path
    assert credentials.client_id == "client-id.apps.googleusercontent.com"
    assert credentials.token_uri == "https://oauth2.googleapis.com/token"


def test_gmail_client_lists_messages_across_pages():
    requester = FakeGmailRequester()
    client = GmailApiClient("access-token", requester=requester)

    message_ids = client.list_message_ids(
        "from:noreply@news.bloomberg.com newer_than:2d",
        max_results=2,
    )

    assert message_ids == ["gmail-1", "gmail-2"]
    assert len([call for call in requester.calls if "messages?" in call[1]]) == 2


def test_sync_gmail_newsletters_downloads_eml_and_records_state(tmp_path: Path):
    credentials_path = tmp_path / "secrets" / "gmail-oauth-client.json"
    token_path = tmp_path / "secrets" / "gmail-token.json"
    state_path = tmp_path / "data" / "gmail" / "state.json"
    credentials_path.parent.mkdir(parents=True)
    write_credentials(credentials_path)
    token_path.write_text(
        json.dumps({"access_token": "access-token", "expires_at": time.time() + 3600}),
        encoding="utf-8",
    )
    requester = FakeGmailRequester()

    result = sync_gmail_newsletters(
        base_dir=tmp_path,
        query="from:noreply@news.bloomberg.com newer_than:2d",
        max_results=1,
        credentials_path=credentials_path,
        token_path=token_path,
        state_path=state_path,
        requester=requester,
        open_browser=False,
    )

    downloaded = list((tmp_path / "inbox" / "newsletters").glob("*.eml"))
    state = json.loads(state_path.read_text(encoding="utf-8"))
    assert result.status == "ok"
    assert result.files_downloaded == 1
    assert result.messages_skipped == 0
    assert len(downloaded) == 1
    assert b"Markets Daily: AI IPOs" in downloaded[0].read_bytes()
    assert state["messages"]["gmail-1"]["message_id"] == "<sample-newsletter@example.com>"


def test_sync_gmail_newsletters_skips_seen_messages(tmp_path: Path):
    credentials_path = tmp_path / "secrets" / "gmail-oauth-client.json"
    token_path = tmp_path / "secrets" / "gmail-token.json"
    state_path = tmp_path / "data" / "gmail" / "state.json"
    credentials_path.parent.mkdir(parents=True)
    state_path.parent.mkdir(parents=True)
    write_credentials(credentials_path)
    token_path.write_text(
        json.dumps({"access_token": "access-token", "expires_at": time.time() + 3600}),
        encoding="utf-8",
    )
    state_path.write_text(
        json.dumps(
            {
                "messages": {
                    "gmail-1": {
                        "message_id": "<already@example.com>",
                        "subject": "Already synced",
                        "path": "old.eml",
                        "sha256": "abc",
                    }
                }
            }
        ),
        encoding="utf-8",
    )

    result = sync_gmail_newsletters(
        base_dir=tmp_path,
        query="from:noreply@news.bloomberg.com newer_than:2d",
        max_results=1,
        credentials_path=credentials_path,
        token_path=token_path,
        state_path=state_path,
        requester=FakeGmailRequester(),
        open_browser=False,
    )

    assert result.files_downloaded == 0
    assert result.messages_skipped == 1
    assert list((tmp_path / "inbox" / "newsletters").glob("*.eml")) == []
