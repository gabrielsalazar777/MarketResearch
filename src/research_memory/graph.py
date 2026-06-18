"""Graph-first relationship storage and Apache AGE projection."""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass
from typing import Any, Callable, Iterable, Optional, Sequence

from psycopg import sql
from psycopg import Connection
from psycopg.rows import DictRow
from psycopg.types.json import Jsonb

from .entities import normalize_alias, normalize_ticker

GRAPH_NAME = "research_memory"
GRAPH_SYNC_NODE_BATCH_SIZE = 250
GRAPH_SYNC_EDGE_BATCH_SIZE = 10
NODE_TYPES = {"source", "document", "chunk", "entity", "theme"}
EDGE_STATUSES = {"active", "proposed", "canonical", "rejected"}
EDGE_CREATORS = {"system", "auto", "human", "llm"}
RELATIONSHIP_RE = re.compile(r"[^A-Z0-9_]+")


@dataclass(frozen=True)
class NodeRef:
    node_type: str
    node_id: int
    node_key: str
    label: str
    name: str
    metadata: dict[str, Any]


@dataclass(frozen=True)
class GraphSyncResult:
    graph_name: str
    nodes_created: int
    edges_created: int
    source: str = "relational_projection"


def node_key(node_type: str, node_id: int) -> str:
    normalized = node_type.strip().lower()
    if normalized not in NODE_TYPES:
        raise ValueError(f"Unsupported graph node type: {node_type}")
    return f"{normalized}:{int(node_id)}"


def relationship_label(value: str) -> str:
    normalized = RELATIONSHIP_RE.sub("_", value.strip().upper()).strip("_")
    if not normalized:
        raise ValueError("Relationship type cannot be empty.")
    if normalized[0].isdigit():
        normalized = f"R_{normalized}"
    return normalized


def validate_status(status: str) -> str:
    normalized = status.strip().lower()
    if normalized not in EDGE_STATUSES:
        allowed = ", ".join(sorted(EDGE_STATUSES))
        raise ValueError(f"Edge status must be one of: {allowed}")
    return normalized


def validate_creator_kind(creator_kind: str) -> str:
    normalized = creator_kind.strip().lower()
    if normalized not in EDGE_CREATORS:
        allowed = ", ".join(sorted(EDGE_CREATORS))
        raise ValueError(f"Edge creator kind must be one of: {allowed}")
    return normalized


def resolve_node(conn: Connection, node_type: str, identifier: str) -> NodeRef:
    normalized = node_type.strip().lower()
    if normalized == "source":
        return resolve_source(conn, identifier)
    if normalized == "document":
        return resolve_document(conn, identifier)
    if normalized == "chunk":
        return resolve_chunk(conn, identifier)
    if normalized == "entity":
        return resolve_entity(conn, identifier)
    if normalized == "theme":
        return resolve_theme(conn, identifier)
    raise ValueError(f"Unsupported graph node type: {node_type}")


def resolve_source(conn: Connection, identifier: str) -> NodeRef:
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT id, source_key, name, handle, source_type, metadata
            FROM sources
            WHERE id::text = %s
               OR lower(source_key) = lower(%s)
               OR lower(coalesce(handle, '')) = lower(%s)
               OR lower(name) = lower(%s)
            ORDER BY id
            LIMIT 1
            """,
            (identifier, identifier, identifier.lstrip("@"), identifier),
        )
        row = cur.fetchone()
    if not row:
        raise ValueError(f"Source not found: {identifier}")
    return NodeRef(
        node_type="source",
        node_id=int(row["id"]),
        node_key=node_key("source", int(row["id"])),
        label="Source",
        name=row["name"],
        metadata={"source_key": row["source_key"], "handle": row["handle"], "source_type": row["source_type"]},
    )


def resolve_document(conn: Connection, identifier: str) -> NodeRef:
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT id, document_type, source_document_id, title, author_handle, posted_at
            FROM documents
            WHERE id::text = %s OR source_document_id = %s
            ORDER BY id
            LIMIT 1
            """,
            (identifier, identifier),
        )
        row = cur.fetchone()
    if not row:
        raise ValueError(f"Document not found: {identifier}")
    return document_ref(row)


def resolve_chunk(conn: Connection, identifier: str) -> NodeRef:
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT c.id, c.document_id, c.chunk_index, d.title, d.document_type
            FROM document_chunks c
            JOIN documents d ON d.id = c.document_id
            WHERE c.id::text = %s
            LIMIT 1
            """,
            (identifier,),
        )
        row = cur.fetchone()
    if not row:
        raise ValueError(f"Chunk not found: {identifier}")
    return chunk_ref(row)


def resolve_entity(conn: Connection, identifier: str) -> NodeRef:
    normalized_alias = normalize_alias(identifier)
    ticker = normalize_ticker(identifier)
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT DISTINCT e.id, e.entity_type, e.canonical_name, e.ticker, e.status
            FROM entities e
            LEFT JOIN entity_aliases ea ON ea.entity_id = e.id
            WHERE e.id::text = %s
               OR lower(coalesce(e.ticker, '')) = lower(%s)
               OR lower(e.canonical_name) = lower(%s)
               OR ea.normalized_alias = %s
            ORDER BY e.id
            LIMIT 1
            """,
            (identifier, ticker, identifier, normalized_alias),
        )
        row = cur.fetchone()
    if not row:
        raise ValueError(f"Entity not found: {identifier}")
    return entity_ref(row)


def resolve_theme(conn: Connection, identifier: str) -> NodeRef:
    normalized_alias = normalize_alias(identifier)
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT DISTINCT t.id, t.name, t.status, t.description
            FROM themes t
            LEFT JOIN theme_aliases ta ON ta.theme_id = t.id
            WHERE t.id::text = %s
               OR lower(t.name) = lower(%s)
               OR ta.normalized_alias = %s
            ORDER BY t.id
            LIMIT 1
            """,
            (identifier, identifier, normalized_alias),
        )
        row = cur.fetchone()
    if not row:
        raise ValueError(f"Theme not found: {identifier}")
    return theme_ref(row)


def document_ref(row: DictRow) -> NodeRef:
    doc_id = int(row["id"])
    return NodeRef(
        node_type="document",
        node_id=doc_id,
        node_key=node_key("document", doc_id),
        label="Document",
        name=row["title"] or row["source_document_id"],
        metadata={
            "document_type": row["document_type"],
            "source_document_id": row["source_document_id"],
            "author_handle": row.get("author_handle"),
            "posted_at": row["posted_at"].isoformat() if row.get("posted_at") else None,
        },
    )


def chunk_ref(row: DictRow) -> NodeRef:
    chunk_id = int(row["id"])
    return NodeRef(
        node_type="chunk",
        node_id=chunk_id,
        node_key=node_key("chunk", chunk_id),
        label="Chunk",
        name=f"Chunk {row['chunk_index']} of document {row['document_id']}",
        metadata={
            "document_id": int(row["document_id"]),
            "chunk_index": int(row["chunk_index"]),
            "document_type": row.get("document_type"),
            "document_title": row.get("title"),
        },
    )


def entity_ref(row: DictRow) -> NodeRef:
    entity_id = int(row["id"])
    return NodeRef(
        node_type="entity",
        node_id=entity_id,
        node_key=node_key("entity", entity_id),
        label="Entity",
        name=row["canonical_name"],
        metadata={"entity_type": row["entity_type"], "ticker": row["ticker"], "status": row["status"]},
    )


def theme_ref(row: DictRow) -> NodeRef:
    theme_id = int(row["id"])
    return NodeRef(
        node_type="theme",
        node_id=theme_id,
        node_key=node_key("theme", theme_id),
        label="Theme",
        name=row["name"],
        metadata={"status": row["status"], "description": row["description"]},
    )


def add_research_edge(
    conn: Connection,
    *,
    from_ref: NodeRef,
    relationship_type: str,
    to_ref: NodeRef,
    status: str = "proposed",
    confidence: float = 1.0,
    evidence_document_id: Optional[int] = None,
    evidence_chunk_id: Optional[int] = None,
    creator_kind: str = "human",
    extractor_version: str = "manual_v1",
    reason: Optional[str] = None,
    created_by: Optional[str] = None,
    metadata: Optional[dict[str, Any]] = None,
) -> int:
    if not 0 <= confidence <= 1:
        raise ValueError("Edge confidence must be between 0 and 1.")
    reasons = [{"reason": reason}] if reason else []
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO research_edges (
              from_node_type, from_node_id, from_node_key,
              relationship_type,
              to_node_type, to_node_id, to_node_key,
              status, confidence, evidence_document_id, evidence_chunk_id,
              creator_kind, extractor_version, reasons, metadata, created_by
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (
              from_node_key, relationship_type, to_node_key,
              evidence_document_id, evidence_chunk_id, creator_kind, extractor_version
            )
            DO UPDATE SET
              status = EXCLUDED.status,
              confidence = EXCLUDED.confidence,
              reasons = EXCLUDED.reasons,
              metadata = EXCLUDED.metadata,
              updated_at = now()
            RETURNING id
            """,
            (
                from_ref.node_type,
                from_ref.node_id,
                from_ref.node_key,
                relationship_label(relationship_type),
                to_ref.node_type,
                to_ref.node_id,
                to_ref.node_key,
                validate_status(status),
                confidence,
                evidence_document_id,
                evidence_chunk_id,
                validate_creator_kind(creator_kind),
                extractor_version,
                Jsonb(reasons),
                Jsonb(metadata or {}),
                created_by,
            ),
        )
        row = cur.fetchone()
    conn.commit()
    return int(row["id"])


def mark_research_edge(conn: Connection, edge_id: int, *, status: str) -> int:
    with conn.cursor() as cur:
        cur.execute(
            """
            UPDATE research_edges
            SET status = %s, updated_at = now()
            WHERE id = %s
            RETURNING id
            """,
            (validate_status(status), edge_id),
        )
        row = cur.fetchone()
    if not row:
        raise ValueError(f"Research edge not found: {edge_id}")
    conn.commit()
    return int(row["id"])


def add_theme_ticker_membership(
    conn: Connection,
    *,
    theme_name: str,
    ticker: str,
    status: str = "proposed",
    reason: Optional[str] = None,
    actor: Optional[str] = None,
) -> dict[str, Any]:
    if status not in {"proposed", "canonical", "rejected"}:
        raise ValueError("Theme membership status must be proposed, canonical, or rejected.")
    theme_id = ensure_theme(conn, theme_name)
    entity_id = ensure_stock_entity(conn, ticker)
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO theme_memberships (
              theme_id, entity_id, status, reason, created_by, updated_by
            )
            VALUES (%s, %s, %s, %s, %s, %s)
            ON CONFLICT (theme_id, entity_id) DO UPDATE
            SET status = EXCLUDED.status,
                reason = EXCLUDED.reason,
                created_by = coalesce(theme_memberships.created_by, EXCLUDED.created_by),
                updated_by = coalesce(EXCLUDED.updated_by, theme_memberships.updated_by),
                updated_at = now()
            RETURNING id
            """,
            (theme_id, entity_id, status, reason, actor, actor),
        )
        membership_id = int(cur.fetchone()["id"])
    conn.commit()
    return {"membership_id": membership_id, "theme_id": theme_id, "entity_id": entity_id}


def ensure_theme(conn: Connection, theme_name: str) -> int:
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO themes (name, status)
            VALUES (%s, 'proposed')
            ON CONFLICT (name) DO UPDATE
            SET updated_at = now()
            RETURNING id
            """,
            (theme_name,),
        )
        theme_id = int(cur.fetchone()["id"])
        cur.execute(
            """
            INSERT INTO theme_aliases (theme_id, alias, normalized_alias)
            VALUES (%s, %s, %s)
            ON CONFLICT (theme_id, normalized_alias) DO NOTHING
            """,
            (theme_id, theme_name, normalize_alias(theme_name)),
        )
    return theme_id


def ensure_stock_entity(conn: Connection, ticker: str) -> int:
    normalized = normalize_ticker(ticker)
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO entities (entity_type, canonical_name, ticker, status)
            VALUES ('stock', %s, %s, 'auto')
            ON CONFLICT (entity_type, canonical_name) DO UPDATE
            SET ticker = coalesce(entities.ticker, EXCLUDED.ticker),
                updated_at = now()
            RETURNING id
            """,
            (normalized, normalized),
        )
        entity_id = int(cur.fetchone()["id"])
        cur.execute(
            """
            INSERT INTO entity_aliases (entity_id, alias, normalized_alias, alias_type)
            VALUES (%s, %s, %s, 'ticker')
            ON CONFLICT (entity_id, normalized_alias) DO NOTHING
            """,
            (entity_id, f"${normalized}", normalize_alias(f"${normalized}")),
        )
    return entity_id


def theme_members(conn: Connection, theme_identifier: str) -> list[dict[str, Any]]:
    theme = resolve_theme(conn, theme_identifier)
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT tm.id AS membership_id, tm.status, tm.reason,
                   tm.created_by, tm.updated_by, tm.metadata,
                   e.id AS entity_id, e.canonical_name, e.ticker, e.entity_type
            FROM theme_memberships tm
            JOIN entities e ON e.id = tm.entity_id
            WHERE tm.theme_id = %s
            ORDER BY e.ticker NULLS LAST, e.canonical_name
            """,
            (theme.node_id,),
        )
        rows = cur.fetchall()
    return [dict(row) for row in rows]


def all_graph_nodes(conn: Connection) -> list[NodeRef]:
    nodes: list[NodeRef] = []
    with conn.cursor() as cur:
        cur.execute("SELECT id, source_key, name, handle, source_type, metadata FROM sources")
        for row in cur.fetchall():
            nodes.append(resolve_source(conn, str(row["id"])))
        cur.execute(
            "SELECT id, document_type, source_document_id, title, author_handle, posted_at FROM documents"
        )
        nodes.extend(document_ref(row) for row in cur.fetchall())
        cur.execute(
            """
            SELECT c.id, c.document_id, c.chunk_index, d.title, d.document_type
            FROM document_chunks c
            JOIN documents d ON d.id = c.document_id
            """
        )
        nodes.extend(chunk_ref(row) for row in cur.fetchall())
        cur.execute("SELECT id, entity_type, canonical_name, ticker, status FROM entities")
        nodes.extend(entity_ref(row) for row in cur.fetchall())
        cur.execute("SELECT id, name, status, description FROM themes")
        nodes.extend(theme_ref(row) for row in cur.fetchall())
    return nodes


def all_graph_edges(conn: Connection) -> list[dict[str, Any]]:
    edges: list[dict[str, Any]] = []
    edges.extend(source_document_edges(conn))
    edges.extend(document_chunk_edges(conn))
    edges.extend(entity_mention_edges(conn))
    edges.extend(theme_membership_edges(conn))
    edges.extend(theme_mention_edges(conn))
    edges.extend(research_edge_rows(conn))
    return edges


def edge_payload(
    *,
    from_key: str,
    relationship_type: str,
    to_key: str,
    status: str = "active",
    confidence: float = 1.0,
    factual: bool = True,
    metadata: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    return {
        "from_node_key": from_key,
        "relationship_type": relationship_label(relationship_type),
        "to_node_key": to_key,
        "status": status,
        "confidence": float(confidence),
        "factual": factual,
        "metadata": metadata or {},
    }


def source_document_edges(conn: Connection) -> list[dict[str, Any]]:
    with conn.cursor() as cur:
        cur.execute("SELECT id, source_id FROM documents")
        return [
            edge_payload(
                from_key=node_key("document", int(row["id"])),
                relationship_type="FROM_SOURCE",
                to_key=node_key("source", int(row["source_id"])),
            )
            for row in cur.fetchall()
        ]


def document_chunk_edges(conn: Connection) -> list[dict[str, Any]]:
    with conn.cursor() as cur:
        cur.execute("SELECT id, document_id, chunk_index FROM document_chunks")
        return [
            edge_payload(
                from_key=node_key("document", int(row["document_id"])),
                relationship_type="HAS_CHUNK",
                to_key=node_key("chunk", int(row["id"])),
                metadata={"chunk_index": int(row["chunk_index"])},
            )
            for row in cur.fetchall()
        ]


def entity_mention_edges(conn: Connection) -> list[dict[str, Any]]:
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT document_id, chunk_id, entity_id, mention_text, reason, confidence
            FROM entity_mentions
            """
        )
        rows = cur.fetchall()
    return [
        edge_payload(
            from_key=node_key("chunk" if row["chunk_id"] else "document", int(row["chunk_id"] or row["document_id"])),
            relationship_type="MENTIONS_ENTITY",
            to_key=node_key("entity", int(row["entity_id"])),
            confidence=float(row["confidence"] or 1.0),
            metadata={"mention_text": row["mention_text"], "reason": row["reason"]},
        )
        for row in rows
    ]


def theme_membership_edges(conn: Connection) -> list[dict[str, Any]]:
    with conn.cursor() as cur:
        cur.execute("SELECT theme_id, entity_id, status, reason FROM theme_memberships")
        rows = cur.fetchall()
    return [
        edge_payload(
            from_key=node_key("entity", int(row["entity_id"])),
            relationship_type="BELONGS_TO_THEME",
            to_key=node_key("theme", int(row["theme_id"])),
            status=row["status"],
            factual=row["status"] == "canonical",
            metadata={"reason": row["reason"]},
        )
        for row in rows
    ]


def theme_mention_edges(conn: Connection) -> list[dict[str, Any]]:
    aliases = theme_aliases(conn)
    if not aliases:
        return []
    edges: list[dict[str, Any]] = []
    seen = set()
    with conn.cursor() as cur:
        cur.execute("SELECT id, text FROM document_chunks")
        chunks = cur.fetchall()
    for chunk in chunks:
        lower_text = (chunk["text"] or "").lower()
        for alias in aliases:
            if alias["normalized_alias"] not in lower_text:
                continue
            key = (int(chunk["id"]), int(alias["theme_id"]), alias["normalized_alias"])
            if key in seen:
                continue
            seen.add(key)
            edges.append(
                edge_payload(
                    from_key=node_key("chunk", int(chunk["id"])),
                    relationship_type="MENTIONS_THEME",
                    to_key=node_key("theme", int(alias["theme_id"])),
                    metadata={"matched_alias": alias["alias"]},
                )
            )
    return edges


def theme_aliases(conn: Connection) -> list[dict[str, Any]]:
    with conn.cursor() as cur:
        cur.execute("SELECT theme_id, alias, normalized_alias FROM theme_aliases")
        return [dict(row) for row in cur.fetchall()]


def research_edge_rows(conn: Connection) -> list[dict[str, Any]]:
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT id, from_node_key, relationship_type, to_node_key, status,
                   confidence, creator_kind, evidence_document_id, evidence_chunk_id,
                   extractor_version, reasons, metadata
            FROM research_edges
            WHERE status <> 'rejected'
            """
        )
        rows = cur.fetchall()
    edges = []
    for row in rows:
        metadata = dict(row["metadata"] or {})
        metadata.update(
            {
                "research_edge_id": int(row["id"]),
                "creator_kind": row["creator_kind"],
                "extractor_version": row["extractor_version"],
                "evidence_document_id": row["evidence_document_id"],
                "evidence_chunk_id": row["evidence_chunk_id"],
                "reasons": row["reasons"] or [],
            }
        )
        edges.append(
            edge_payload(
                from_key=row["from_node_key"],
                relationship_type=row["relationship_type"],
                to_key=row["to_node_key"],
                status=row["status"],
                confidence=float(row["confidence"] or 1.0),
                factual=row["status"] in {"active", "canonical"},
                metadata=metadata,
            )
        )
    return edges


def graph_neighborhood(
    conn: Connection,
    *,
    node_type: str,
    identifier: str,
    depth: int = 2,
) -> dict[str, Any]:
    start = resolve_node(conn, node_type, identifier)
    edges = all_graph_edges(conn)
    visited = {start.node_key}
    frontier = {start.node_key}
    kept_edges: list[dict[str, Any]] = []
    for _ in range(max(0, depth)):
        next_frontier = set()
        for edge in edges:
            from_key = edge["from_node_key"]
            to_key = edge["to_node_key"]
            touches_frontier = from_key in frontier or to_key in frontier
            if not touches_frontier:
                continue
            kept_edges.append(edge)
            for key in (from_key, to_key):
                if key not in visited:
                    visited.add(key)
                    next_frontier.add(key)
        frontier = next_frontier
        if not frontier:
            break
    nodes = [asdict(ref) for ref in node_refs_for_keys(conn, visited)]
    return {"start": asdict(start), "nodes": nodes, "edges": dedupe_edges(kept_edges)}


def dedupe_edges(edges: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    seen = set()
    unique = []
    for edge in edges:
        key = (edge["from_node_key"], edge["relationship_type"], edge["to_node_key"], json.dumps(edge["metadata"], sort_keys=True, default=str))
        if key in seen:
            continue
        seen.add(key)
        unique.append(edge)
    return unique


def node_refs_for_keys(conn: Connection, keys: Iterable[str]) -> list[NodeRef]:
    refs: list[NodeRef] = []
    for key in sorted(keys):
        node_type, _, raw_id = key.partition(":")
        if not raw_id:
            continue
        try:
            refs.append(resolve_node(conn, node_type, raw_id))
        except ValueError:
            continue
    return refs


def ensure_age_session(conn: Connection) -> None:
    with conn.cursor() as cur:
        try:
            cur.execute("CREATE EXTENSION IF NOT EXISTS age")
            cur.execute("LOAD 'age'")
            cur.execute("SET search_path = ag_catalog, public")
        except Exception as exc:
            raise RuntimeError(
                "Apache AGE is unavailable. Rebuild the DB container with "
                "`docker compose up -d --build` from the repository root."
            ) from exc


def sync_age_graph(
    conn: Connection,
    *,
    graph_name: str = GRAPH_NAME,
    node_batch_size: int = GRAPH_SYNC_NODE_BATCH_SIZE,
    edge_batch_size: int = GRAPH_SYNC_EDGE_BATCH_SIZE,
    progress: Optional[Callable[[str], None]] = None,
) -> GraphSyncResult:
    if node_batch_size <= 0:
        raise ValueError("node_batch_size must be positive.")
    if edge_batch_size <= 0:
        raise ValueError("edge_batch_size must be positive.")
    ensure_age_session(conn)
    if progress:
        progress(f"Graph sync: rebuilding AGE graph {graph_name}.")
    drop_age_graph(conn, graph_name)
    create_age_graph(conn, graph_name)
    nodes = all_graph_nodes(conn)
    edges = all_graph_edges(conn)
    if progress:
        progress(f"Graph sync: projecting {len(nodes)} node(s) and {len(edges)} edge(s).")
    create_age_nodes(conn, graph_name, nodes, batch_size=node_batch_size, progress=progress)
    create_age_edges(conn, graph_name, edges, batch_size=edge_batch_size, progress=progress)
    conn.commit()
    return GraphSyncResult(graph_name=graph_name, nodes_created=len(nodes), edges_created=len(edges))


def drop_age_graph(conn: Connection, graph_name: str) -> None:
    with conn.cursor() as cur:
        cur.execute("SELECT 1 FROM ag_catalog.ag_graph WHERE name = %s", (graph_name,))
        if cur.fetchone():
            cur.execute("SELECT ag_catalog.drop_graph(%s, true)", (graph_name,))


def create_age_graph(conn: Connection, graph_name: str) -> None:
    with conn.cursor() as cur:
        cur.execute("SELECT ag_catalog.create_graph(%s)", (graph_name,))


def create_age_node(conn: Connection, graph_name: str, node: NodeRef) -> None:
    properties = {
        "key": node.node_key,
        "node_type": node.node_type,
        "db_id": node.node_id,
        "name": node.name,
        **node.metadata,
    }
    cypher = f"CREATE (:{node.label} {ag_props(properties)})"
    execute_cypher(conn, graph_name, cypher)


def create_age_nodes(
    conn: Connection,
    graph_name: str,
    nodes: Sequence[NodeRef],
    *,
    batch_size: int = GRAPH_SYNC_NODE_BATCH_SIZE,
    progress: Optional[Callable[[str], None]] = None,
) -> None:
    total = len(nodes)
    for offset, batch in enumerate_batches(nodes, batch_size):
        patterns = []
        for node in batch:
            properties = {
                "key": node.node_key,
                "node_type": node.node_type,
                "db_id": node.node_id,
                "name": node.name,
                **node.metadata,
            }
            patterns.append(f"(:{node.label} {ag_props(properties)})")
        if patterns:
            execute_cypher(conn, graph_name, "CREATE " + ", ".join(patterns))
        completed = min(offset + len(batch), total)
        if progress and should_report_progress(completed, total, step=1000):
            progress(f"Graph sync nodes: {completed}/{total}.")


def create_age_edge(conn: Connection, graph_name: str, edge: dict[str, Any]) -> None:
    properties = {
        "status": edge["status"],
        "confidence": edge["confidence"],
        "factual": edge["factual"],
        **edge["metadata"],
    }
    cypher = (
        f"MATCH (a {{key: {ag_value(edge['from_node_key'])}}}), "
        f"(b {{key: {ag_value(edge['to_node_key'])}}}) "
        f"CREATE (a)-[:{relationship_label(edge['relationship_type'])} {ag_props(properties)}]->(b)"
    )
    execute_cypher(conn, graph_name, cypher)


def create_age_edges(
    conn: Connection,
    graph_name: str,
    edges: Sequence[dict[str, Any]],
    *,
    batch_size: int = GRAPH_SYNC_EDGE_BATCH_SIZE,
    progress: Optional[Callable[[str], None]] = None,
) -> None:
    total = len(edges)
    node_ids = age_node_key_map(conn, graph_name)
    for offset, batch in enumerate_batches(edges, batch_size):
        for label, label_edges in edges_by_label(batch).items():
            rows = edge_insert_rows(label_edges, node_ids)
            if not rows:
                continue
            insert_age_edge_batch(conn, graph_name, label, rows)
        completed = min(offset + len(batch), total)
        if progress and should_report_progress(completed, total, step=1000):
            progress(f"Graph sync edges: {completed}/{total}.")


def edges_by_label(edges: Sequence[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    grouped: dict[str, list[dict[str, Any]]] = {}
    for edge in edges:
        grouped.setdefault(relationship_label(edge["relationship_type"]), []).append(edge)
    return grouped


def age_edge_properties(edge: dict[str, Any]) -> dict[str, Any]:
    return {
        "status": edge["status"],
        "confidence": edge["confidence"],
        "factual": edge["factual"],
        **edge["metadata"],
    }


def edge_insert_rows(
    edges: Sequence[dict[str, Any]],
    node_ids: dict[str, str],
) -> list[tuple[str, str, str]]:
    rows: list[tuple[str, str, str]] = []
    for edge in edges:
        from_id = node_ids.get(edge["from_node_key"])
        to_id = node_ids.get(edge["to_node_key"])
        if not from_id or not to_id:
            continue
        properties = json.dumps(
            sanitize_ag_properties(age_edge_properties(edge)),
            ensure_ascii=True,
            default=str,
        )
        rows.append((from_id, to_id, properties))
    return rows


def age_node_key_map(conn: Connection, graph_name: str) -> dict[str, str]:
    table = sql.SQL("{}.{}").format(
        sql.Identifier(graph_name),
        sql.Identifier("_ag_label_vertex"),
    )
    mapping: dict[str, str] = {}
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL("SELECT id::text AS id, properties::text AS properties FROM {}").format(
                table
            )
        )
        for row in cur.fetchall():
            try:
                properties = json.loads(row["properties"])
            except json.JSONDecodeError:
                continue
            key = properties.get("key")
            if key:
                mapping[str(key)] = str(row["id"])
    return mapping


def insert_age_edge_batch(
    conn: Connection,
    graph_name: str,
    label: str,
    rows: Sequence[tuple[str, str, str]],
) -> None:
    label_row = ensure_age_edge_label(conn, graph_name, label)
    table = sql.SQL("{}.{}").format(sql.Identifier(graph_name), sql.Identifier(label))
    placeholders = ", ".join(
        ["(%s::ag_catalog.graphid, %s::ag_catalog.graphid, %s::ag_catalog.agtype)"]
        * len(rows)
    )
    params: list[Any] = []
    for from_id, to_id, properties in rows:
        params.extend([from_id, to_id, properties])
    params.extend([label_row["id"], quoted_regclass(graph_name, label_row["seq_name"])])
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                f"""
                WITH payload(start_id, end_id, properties) AS (
                    VALUES {placeholders}
                )
                INSERT INTO {{}} (id, start_id, end_id, properties)
                SELECT ag_catalog._graphid(%s, nextval(%s::regclass)),
                       start_id,
                       end_id,
                       properties
                FROM payload
                """
            ).format(table),
            params,
        )


def ensure_age_edge_label(conn: Connection, graph_name: str, label: str) -> dict[str, Any]:
    row = age_edge_label(conn, graph_name, label)
    if row:
        return row
    with conn.cursor() as cur:
        cur.execute("SELECT ag_catalog.create_elabel(%s, %s)", (graph_name, label))
    row = age_edge_label(conn, graph_name, label)
    if not row:
        raise RuntimeError(f"AGE edge label was not created: {label}")
    return row


def age_edge_label(conn: Connection, graph_name: str, label: str) -> Optional[dict[str, Any]]:
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT id, seq_name
            FROM ag_catalog.ag_label
            WHERE graph = (SELECT graphid FROM ag_catalog.ag_graph WHERE name = %s)
              AND name = %s
              AND kind = 'e'
            """,
            (graph_name, label),
        )
        row = cur.fetchone()
        return dict(row) if row else None


def quoted_regclass(schema_name: str, sequence_name: str) -> str:
    escaped_schema = schema_name.replace('"', '""')
    escaped_sequence = sequence_name.replace('"', '""')
    return f'"{escaped_schema}"."{escaped_sequence}"'


def enumerate_batches(items: Sequence[Any], batch_size: int) -> Iterable[tuple[int, Sequence[Any]]]:
    if batch_size <= 0:
        raise ValueError("batch_size must be positive.")
    for offset in range(0, len(items), batch_size):
        yield offset, items[offset : offset + batch_size]


def should_report_progress(completed: int, total: int, *, step: int) -> bool:
    return completed >= total or completed % step == 0


def execute_cypher(conn: Connection, graph_name: str, cypher: str) -> None:
    tag = "rm_cypher"
    while f"${tag}$" in cypher:
        tag = f"{tag}_x"
    quote = f"${tag}$"
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL("SELECT * FROM ag_catalog.cypher({}, {}{}{}) AS (result agtype)").format(
                sql.Literal(graph_name),
                sql.SQL(quote),
                sql.SQL(cypher),
                sql.SQL(quote),
            )
        )


def ag_props(values: dict[str, Any]) -> str:
    items = []
    for key, value in sanitize_ag_properties(values).items():
        items.append(f"{key}: {ag_value(value)}")
    return "{" + ", ".join(items) + "}"


def sanitize_ag_properties(values: dict[str, Any]) -> dict[str, Any]:
    sanitized: dict[str, Any] = {}
    for key, value in values.items():
        if value is None:
            continue
        safe_key = safe_ag_property_key(key)
        if safe_key:
            sanitized[safe_key] = value
    return sanitized


def safe_ag_property_key(key: str) -> str:
    safe_key = re.sub(r"[^A-Za-z0-9_]", "_", key).strip("_")
    if not safe_key:
        return ""
    if safe_key[0].isdigit() or safe_key in {"from_key", "to_key"}:
        safe_key = f"p_{safe_key}"
    return safe_key


def ag_value(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, list):
        return "[" + ", ".join(ag_value(item) for item in value[:20]) + "]"
    if isinstance(value, dict):
        return ag_props(value)
    return json.dumps(str(value), ensure_ascii=True)
