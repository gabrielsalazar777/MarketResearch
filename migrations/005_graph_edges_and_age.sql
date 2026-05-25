CREATE EXTENSION IF NOT EXISTS age;

CREATE TABLE IF NOT EXISTS research_edges (
  id BIGSERIAL PRIMARY KEY,
  from_node_type TEXT NOT NULL,
  from_node_id BIGINT NOT NULL,
  from_node_key TEXT NOT NULL,
  relationship_type TEXT NOT NULL,
  to_node_type TEXT NOT NULL,
  to_node_id BIGINT NOT NULL,
  to_node_key TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'proposed',
  confidence NUMERIC(5,4) NOT NULL DEFAULT 1.0,
  evidence_document_id BIGINT REFERENCES documents(id) ON DELETE SET NULL,
  evidence_chunk_id BIGINT REFERENCES document_chunks(id) ON DELETE SET NULL,
  creator_kind TEXT NOT NULL DEFAULT 'human',
  extractor_version TEXT NOT NULL DEFAULT 'manual_v1',
  reasons JSONB NOT NULL DEFAULT '[]'::jsonb,
  metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
  created_by TEXT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  CHECK (from_node_type IN ('source', 'document', 'chunk', 'entity', 'theme')),
  CHECK (to_node_type IN ('source', 'document', 'chunk', 'entity', 'theme')),
  CHECK (status IN ('active', 'proposed', 'canonical', 'rejected')),
  CHECK (creator_kind IN ('system', 'auto', 'human', 'llm')),
  CHECK (confidence >= 0 AND confidence <= 1)
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_research_edges_unique
  ON research_edges(
    from_node_key,
    relationship_type,
    to_node_key,
    evidence_document_id,
    evidence_chunk_id,
    creator_kind,
    extractor_version
  ) NULLS NOT DISTINCT;

CREATE INDEX IF NOT EXISTS idx_research_edges_from
  ON research_edges(from_node_type, from_node_id);

CREATE INDEX IF NOT EXISTS idx_research_edges_to
  ON research_edges(to_node_type, to_node_id);

CREATE INDEX IF NOT EXISTS idx_research_edges_relationship
  ON research_edges(relationship_type, status);

CREATE INDEX IF NOT EXISTS idx_research_edges_evidence_document
  ON research_edges(evidence_document_id);
