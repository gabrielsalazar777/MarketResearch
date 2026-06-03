"""Bidirectional shared theme pack import/export."""

from __future__ import annotations

import json
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

from psycopg import Connection
from psycopg.types.json import Jsonb

from .entities import normalize_alias, normalize_ticker
from .graph import ensure_stock_entity

PROJECT_DIR = Path(__file__).resolve().parents[2]
DEFAULT_THEME_PACK_PATH = PROJECT_DIR / "shared" / "themes" / "theme-pack.json"
SCHEMA_VERSION = 1
THEME_STATUSES = {"proposed", "canonical", "rejected", "parked"}
MEMBERSHIP_STATUSES = {"proposed", "canonical", "rejected"}
TERMINAL_STATUSES = {"canonical", "rejected"}


@dataclass(frozen=True)
class ThemeChange:
    key: str
    incoming: Dict[str, Any]
    current: Optional[Dict[str, Any]] = None
    fields: List[str] = field(default_factory=list)


@dataclass(frozen=True)
class ThemeConflict:
    key: str
    incoming: Dict[str, Any]
    current: Dict[str, Any]
    reason: str


@dataclass(frozen=True)
class ThemePackDelta:
    themes_to_add: List[ThemeChange] = field(default_factory=list)
    themes_to_update: List[ThemeChange] = field(default_factory=list)
    theme_conflicts: List[ThemeConflict] = field(default_factory=list)
    memberships_to_add: List[ThemeChange] = field(default_factory=list)
    memberships_to_update: List[ThemeChange] = field(default_factory=list)
    membership_conflicts: List[ThemeConflict] = field(default_factory=list)
    themes_skipped: List[ThemeChange] = field(default_factory=list)
    memberships_skipped: List[ThemeChange] = field(default_factory=list)

    def has_changes(self) -> bool:
        return bool(
            self.themes_to_add
            or self.themes_to_update
            or self.memberships_to_add
            or self.memberships_to_update
        )

    def has_conflicts(self) -> bool:
        return bool(self.theme_conflicts or self.membership_conflicts)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "themes_to_add": [change_to_dict(item) for item in self.themes_to_add],
            "themes_to_update": [change_to_dict(item) for item in self.themes_to_update],
            "theme_conflicts": [conflict_to_dict(item) for item in self.theme_conflicts],
            "memberships_to_add": [
                change_to_dict(item) for item in self.memberships_to_add
            ],
            "memberships_to_update": [
                change_to_dict(item) for item in self.memberships_to_update
            ],
            "membership_conflicts": [
                conflict_to_dict(item) for item in self.membership_conflicts
            ],
            "themes_skipped": [change_to_dict(item) for item in self.themes_skipped],
            "memberships_skipped": [
                change_to_dict(item) for item in self.memberships_skipped
            ],
        }


def change_to_dict(change: ThemeChange) -> Dict[str, Any]:
    return {
        "key": change.key,
        "incoming": change.incoming,
        "current": change.current,
        "fields": change.fields,
    }


def conflict_to_dict(conflict: ThemeConflict) -> Dict[str, Any]:
    return {
        "key": conflict.key,
        "incoming": conflict.incoming,
        "current": conflict.current,
        "reason": conflict.reason,
    }


def empty_theme_pack(*, exported_by: Optional[str] = None) -> Dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION,
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "exported_by": exported_by,
        "themes": [],
        "memberships": [],
    }


def load_theme_pack(path: Path) -> Dict[str, Any]:
    if not path.exists():
        return empty_theme_pack()
    payload = json.loads(path.read_text(encoding="utf-8"))
    return normalize_theme_pack(payload)


def write_theme_pack(path: Path, pack: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = normalize_theme_pack(pack)
    path.write_text(
        json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )


def normalize_theme_pack(pack: Dict[str, Any]) -> Dict[str, Any]:
    if int(pack.get("schema_version", SCHEMA_VERSION)) != SCHEMA_VERSION:
        raise ValueError(f"Unsupported theme pack schema_version: {pack.get('schema_version')}")
    normalized = {
        "schema_version": SCHEMA_VERSION,
        "exported_at": pack.get("exported_at") or datetime.now(timezone.utc).isoformat(),
        "exported_by": pack.get("exported_by"),
        "themes": [normalize_theme_record(item) for item in pack.get("themes", [])],
        "memberships": [
            normalize_membership_record(item) for item in pack.get("memberships", [])
        ],
    }
    normalized["themes"] = sorted(normalized["themes"], key=theme_key)
    normalized["memberships"] = sorted(
        normalized["memberships"],
        key=lambda item: membership_key(item),
    )
    return normalized


def normalize_theme_record(record: Dict[str, Any]) -> Dict[str, Any]:
    name = str(record.get("name") or "").strip()
    if not name:
        raise ValueError("Theme record is missing name.")
    status = str(record.get("status") or "proposed").strip()
    if status not in THEME_STATUSES:
        raise ValueError(f"Unsupported theme status for {name}: {status}")
    aliases = unique_sorted([name, *record.get("aliases", [])])
    return {
        "name": name,
        "status": status,
        "description": record.get("description"),
        "aliases": aliases,
        "created_by": record.get("created_by"),
        "updated_by": record.get("updated_by"),
        "metadata": record.get("metadata") or {},
    }


def normalize_membership_record(record: Dict[str, Any]) -> Dict[str, Any]:
    theme = str(record.get("theme") or "").strip()
    if not theme:
        raise ValueError("Theme membership record is missing theme.")
    status = str(record.get("status") or "proposed").strip()
    if status not in MEMBERSHIP_STATUSES:
        raise ValueError(f"Unsupported theme membership status for {theme}: {status}")
    ticker = record.get("ticker")
    normalized_ticker = normalize_ticker(ticker) if ticker else None
    entity_type = str(record.get("entity_type") or "stock").strip()
    canonical_name = str(record.get("canonical_name") or normalized_ticker or "").strip()
    if not canonical_name:
        raise ValueError(f"Theme membership for {theme} is missing entity identity.")
    return {
        "theme": theme,
        "entity_type": entity_type,
        "canonical_name": canonical_name,
        "ticker": normalized_ticker,
        "status": status,
        "reason": record.get("reason"),
        "created_by": record.get("created_by"),
        "updated_by": record.get("updated_by"),
        "metadata": record.get("metadata") or {},
    }


def unique_sorted(values: Iterable[Any]) -> List[str]:
    seen = set()
    output: List[str] = []
    for value in values:
        text = str(value or "").strip()
        if not text:
            continue
        key = normalize_alias(text)
        if key in seen:
            continue
        seen.add(key)
        output.append(text)
    return sorted(output, key=lambda item: item.lower())


def theme_key(record: Dict[str, Any]) -> str:
    return normalize_alias(record["name"])


def entity_key(record: Dict[str, Any]) -> str:
    if record.get("ticker"):
        return f"ticker:{normalize_ticker(record['ticker'])}"
    return f"{record.get('entity_type', 'stock')}:{normalize_alias(record['canonical_name'])}"


def membership_key(record: Dict[str, Any]) -> str:
    return f"{normalize_alias(record['theme'])}|{entity_key(record)}"


def theme_pack_from_db(
    conn: Connection,
    *,
    exported_by: Optional[str] = None,
) -> Dict[str, Any]:
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT t.id, t.name, t.status, t.description, t.created_by, t.updated_by,
                   t.metadata,
                   array_remove(array_agg(ta.alias ORDER BY ta.alias), NULL) AS aliases
            FROM themes t
            LEFT JOIN theme_aliases ta ON ta.theme_id = t.id
            GROUP BY t.id
            ORDER BY t.name
            """
        )
        themes = [normalize_theme_record(dict(row)) for row in cur.fetchall()]

        cur.execute(
            """
            SELECT t.name AS theme, e.entity_type, e.canonical_name, e.ticker,
                   tm.status, tm.reason, tm.created_by, tm.updated_by, tm.metadata
            FROM theme_memberships tm
            JOIN themes t ON t.id = tm.theme_id
            JOIN entities e ON e.id = tm.entity_id
            ORDER BY t.name, e.ticker NULLS LAST, e.canonical_name
            """
        )
        memberships = [normalize_membership_record(dict(row)) for row in cur.fetchall()]

    pack = empty_theme_pack(exported_by=exported_by)
    pack["themes"] = themes
    pack["memberships"] = memberships
    return normalize_theme_pack(pack)


def diff_theme_packs(incoming: Dict[str, Any], current: Dict[str, Any]) -> ThemePackDelta:
    incoming = normalize_theme_pack(incoming)
    current = normalize_theme_pack(current)
    current_themes = {theme_key(item): item for item in current["themes"]}
    current_memberships = {membership_key(item): item for item in current["memberships"]}

    themes_to_add: List[ThemeChange] = []
    themes_to_update: List[ThemeChange] = []
    theme_conflicts: List[ThemeConflict] = []
    themes_skipped: List[ThemeChange] = []
    for theme in incoming["themes"]:
        key = theme_key(theme)
        existing = current_themes.get(key)
        change = classify_change(key, theme, existing, comparable_theme_fields)
        append_change(change, themes_to_add, themes_to_update, theme_conflicts, themes_skipped)

    memberships_to_add: List[ThemeChange] = []
    memberships_to_update: List[ThemeChange] = []
    membership_conflicts: List[ThemeConflict] = []
    memberships_skipped: List[ThemeChange] = []
    for membership in incoming["memberships"]:
        key = membership_key(membership)
        existing = current_memberships.get(key)
        change = classify_change(key, membership, existing, comparable_membership_fields)
        append_change(
            change,
            memberships_to_add,
            memberships_to_update,
            membership_conflicts,
            memberships_skipped,
        )

    return ThemePackDelta(
        themes_to_add=themes_to_add,
        themes_to_update=themes_to_update,
        theme_conflicts=theme_conflicts,
        memberships_to_add=memberships_to_add,
        memberships_to_update=memberships_to_update,
        membership_conflicts=membership_conflicts,
        themes_skipped=themes_skipped,
        memberships_skipped=memberships_skipped,
    )


def comparable_theme_fields(record: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "status": record.get("status"),
        "description": record.get("description"),
        "aliases": record.get("aliases") or [],
        "metadata": record.get("metadata") or {},
    }


def comparable_membership_fields(record: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "status": record.get("status"),
        "reason": record.get("reason"),
        "metadata": record.get("metadata") or {},
    }


def classify_change(
    key: str,
    incoming: Dict[str, Any],
    current: Optional[Dict[str, Any]],
    comparable,
) -> ThemeChange | ThemeConflict | None:
    if current is None:
        return ThemeChange(key=key, incoming=incoming)

    status_action = classify_status_change(current.get("status"), incoming.get("status"))
    if status_action == "conflict":
        return ThemeConflict(
            key=key,
            incoming=incoming,
            current=current,
            reason="canonical_rejected_status_conflict",
        )
    if status_action == "skip":
        return ThemeChange(
            key=key,
            incoming=incoming,
            current=current,
            fields=["status"],
        )

    changed_fields = [
        field
        for field, incoming_value in comparable(incoming).items()
        if comparable(current).get(field) != incoming_value
    ]
    if not changed_fields:
        return None
    return ThemeChange(
        key=key,
        incoming=incoming,
        current=current,
        fields=changed_fields,
    )


def classify_status_change(current_status: Optional[str], incoming_status: Optional[str]) -> str:
    if current_status == incoming_status:
        return "same"
    if current_status in TERMINAL_STATUSES and incoming_status in TERMINAL_STATUSES:
        return "conflict"
    if current_status in TERMINAL_STATUSES and incoming_status == "proposed":
        return "skip"
    if current_status == "parked" and incoming_status == "proposed":
        return "skip"
    return "update"


def append_change(
    change: ThemeChange | ThemeConflict | None,
    additions: List[ThemeChange],
    updates: List[ThemeChange],
    conflicts: List[ThemeConflict],
    skipped: List[ThemeChange],
) -> None:
    if change is None:
        return
    if isinstance(change, ThemeConflict):
        conflicts.append(change)
        return
    if change.current is None:
        additions.append(change)
        return
    if change.fields == ["status"] and classify_status_change(
        change.current.get("status"),
        change.incoming.get("status"),
    ) == "skip":
        skipped.append(change)
        return
    updates.append(change)


def merge_pack(
    current: Dict[str, Any],
    incoming: Dict[str, Any],
    delta: ThemePackDelta,
    *,
    exported_by: Optional[str] = None,
) -> Dict[str, Any]:
    current = normalize_theme_pack(current)
    incoming = normalize_theme_pack(incoming)
    incoming_themes = {theme_key(item): item for item in incoming["themes"]}
    incoming_memberships = {membership_key(item): item for item in incoming["memberships"]}

    merged = deepcopy(current)
    merged["exported_at"] = datetime.now(timezone.utc).isoformat()
    if exported_by is not None:
        merged["exported_by"] = exported_by

    upsert_records(
        merged["themes"],
        [item.key for item in delta.themes_to_add + delta.themes_to_update],
        incoming_themes,
        theme_key,
    )
    upsert_records(
        merged["memberships"],
        [item.key for item in delta.memberships_to_add + delta.memberships_to_update],
        incoming_memberships,
        membership_key,
    )
    return normalize_theme_pack(merged)


def upsert_records(
    records: List[Dict[str, Any]],
    keys: Iterable[str],
    source: Dict[str, Dict[str, Any]],
    key_func,
) -> None:
    wanted = set(keys)
    if not wanted:
        return
    kept = [item for item in records if key_func(item) not in wanted]
    for key in sorted(wanted):
        kept.append(deepcopy(source[key]))
    records[:] = kept


def apply_theme_pack_delta(
    conn: Connection,
    incoming: Dict[str, Any],
    delta: ThemePackDelta,
) -> Dict[str, int]:
    incoming = normalize_theme_pack(incoming)
    incoming_themes = {theme_key(item): item for item in incoming["themes"]}
    incoming_memberships = {membership_key(item): item for item in incoming["memberships"]}
    theme_keys = [item.key for item in delta.themes_to_add + delta.themes_to_update]
    membership_keys = [
        item.key for item in delta.memberships_to_add + delta.memberships_to_update
    ]

    for key in theme_keys:
        upsert_theme_record(conn, incoming_themes[key])
    for key in membership_keys:
        upsert_membership_record(conn, incoming_memberships[key])
    conn.commit()
    return {"themes": len(theme_keys), "memberships": len(membership_keys)}


def upsert_theme_record(conn: Connection, record: Dict[str, Any]) -> int:
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO themes (
              name, status, description, metadata, created_by, updated_by
            )
            VALUES (%s, %s, %s, %s, %s, %s)
            ON CONFLICT (name) DO UPDATE
            SET status = EXCLUDED.status,
                description = coalesce(EXCLUDED.description, themes.description),
                metadata = themes.metadata || EXCLUDED.metadata,
                created_by = coalesce(themes.created_by, EXCLUDED.created_by),
                updated_by = coalesce(EXCLUDED.updated_by, themes.updated_by),
                updated_at = now()
            RETURNING id
            """,
            (
                record["name"],
                record["status"],
                record.get("description"),
                Jsonb(record.get("metadata") or {}),
                record.get("created_by"),
                record.get("updated_by"),
            ),
        )
        theme_id = int(cur.fetchone()["id"])
        for alias in record.get("aliases") or [record["name"]]:
            cur.execute(
                """
                INSERT INTO theme_aliases (theme_id, alias, normalized_alias)
                VALUES (%s, %s, %s)
                ON CONFLICT (theme_id, normalized_alias) DO NOTHING
                """,
                (theme_id, alias, normalize_alias(alias)),
            )
    return theme_id


def upsert_membership_record(conn: Connection, record: Dict[str, Any]) -> int:
    theme_id = ensure_membership_theme(conn, record)
    entity_id = ensure_entity_record(conn, record)
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO theme_memberships (
              theme_id, entity_id, status, reason, metadata, created_by, updated_by
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (theme_id, entity_id) DO UPDATE
            SET status = EXCLUDED.status,
                reason = EXCLUDED.reason,
                metadata = theme_memberships.metadata || EXCLUDED.metadata,
                created_by = coalesce(theme_memberships.created_by, EXCLUDED.created_by),
                updated_by = coalesce(EXCLUDED.updated_by, theme_memberships.updated_by),
                updated_at = now()
            RETURNING id
            """,
            (
                theme_id,
                entity_id,
                record["status"],
                record.get("reason"),
                Jsonb(record.get("metadata") or {}),
                record.get("created_by"),
                record.get("updated_by"),
            ),
        )
        return int(cur.fetchone()["id"])


def ensure_membership_theme(conn: Connection, record: Dict[str, Any]) -> int:
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO themes (name, status, created_by, updated_by)
            VALUES (%s, 'proposed', %s, %s)
            ON CONFLICT (name) DO UPDATE
            SET created_by = coalesce(themes.created_by, EXCLUDED.created_by),
                updated_by = coalesce(themes.updated_by, EXCLUDED.updated_by),
                updated_at = now()
            RETURNING id
            """,
            (record["theme"], record.get("created_by"), record.get("updated_by")),
        )
        theme_id = int(cur.fetchone()["id"])
        cur.execute(
            """
            INSERT INTO theme_aliases (theme_id, alias, normalized_alias)
            VALUES (%s, %s, %s)
            ON CONFLICT (theme_id, normalized_alias) DO NOTHING
            """,
            (theme_id, record["theme"], normalize_alias(record["theme"])),
        )
    return theme_id


def ensure_entity_record(conn: Connection, record: Dict[str, Any]) -> int:
    if record.get("ticker"):
        return ensure_stock_entity(conn, record["ticker"])
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO entities (entity_type, canonical_name, status)
            VALUES (%s, %s, 'auto')
            ON CONFLICT (entity_type, canonical_name) DO UPDATE
            SET updated_at = now()
            RETURNING id
            """,
            (record.get("entity_type") or "concept", record["canonical_name"]),
        )
        return int(cur.fetchone()["id"])


def format_theme_delta(delta: ThemePackDelta, *, title: str) -> str:
    lines = [title]
    append_change_lines(lines, "Themes to add", delta.themes_to_add, describe_theme_change)
    append_change_lines(
        lines,
        "Themes to update",
        delta.themes_to_update,
        describe_theme_change,
    )
    append_conflict_lines(
        lines,
        "Theme conflicts",
        delta.theme_conflicts,
        describe_theme_conflict,
    )
    append_change_lines(
        lines,
        "Memberships to add",
        delta.memberships_to_add,
        describe_membership_change,
    )
    append_change_lines(
        lines,
        "Memberships to update",
        delta.memberships_to_update,
        describe_membership_change,
    )
    append_conflict_lines(
        lines,
        "Membership conflicts",
        delta.membership_conflicts,
        describe_membership_conflict,
    )
    if not delta.has_changes() and not delta.has_conflicts():
        lines.append("No changes.")
    return "\n".join(lines)


def append_change_lines(lines: List[str], label: str, changes: List[ThemeChange], describe) -> None:
    if not changes:
        return
    lines.append("")
    lines.append(f"{label}:")
    for change in changes:
        lines.append(f"- {describe(change)}")


def append_conflict_lines(
    lines: List[str],
    label: str,
    conflicts: List[ThemeConflict],
    describe,
) -> None:
    if not conflicts:
        return
    lines.append("")
    lines.append(f"{label}:")
    for conflict in conflicts:
        lines.append(f"- {describe(conflict)}")


def describe_theme_change(change: ThemeChange) -> str:
    incoming = change.incoming
    if change.current is None:
        return f"{incoming['name']} [{incoming['status']}]"
    fields = ", ".join(change.fields)
    return (
        f"{incoming['name']} [{change.current['status']} -> {incoming['status']}]"
        f" fields={fields}"
    )


def describe_membership_change(change: ThemeChange) -> str:
    incoming = change.incoming
    entity = incoming.get("ticker") or incoming["canonical_name"]
    if change.current is None:
        return f"{entity} -> {incoming['theme']} [{incoming['status']}]"
    fields = ", ".join(change.fields)
    return (
        f"{entity} -> {incoming['theme']} "
        f"[{change.current['status']} -> {incoming['status']}] fields={fields}"
    )


def describe_theme_conflict(conflict: ThemeConflict) -> str:
    return (
        f"{conflict.incoming['name']} "
        f"local/shared={conflict.current['status']} by {conflict.current.get('updated_by') or 'unknown'}; "
        f"incoming={conflict.incoming['status']} by {conflict.incoming.get('updated_by') or 'unknown'}"
    )


def describe_membership_conflict(conflict: ThemeConflict) -> str:
    incoming = conflict.incoming
    current = conflict.current
    entity = incoming.get("ticker") or incoming["canonical_name"]
    return (
        f"{entity} -> {incoming['theme']} "
        f"local/shared={current['status']} by {current.get('updated_by') or 'unknown'}; "
        f"incoming={incoming['status']} by {incoming.get('updated_by') or 'unknown'}"
    )
