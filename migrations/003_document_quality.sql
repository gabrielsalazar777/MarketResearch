CREATE TABLE IF NOT EXISTS document_quality_events (
  id BIGSERIAL PRIMARY KEY,
  document_id BIGINT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
  quality_label TEXT NOT NULL,
  quality_score NUMERIC(8,3) NOT NULL DEFAULT 0,
  scorer_kind TEXT NOT NULL,
  scorer_version TEXT NOT NULL,
  reasons JSONB NOT NULL DEFAULT '[]'::jsonb,
  metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
  created_by TEXT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  CHECK (quality_label IN ('noise', 'low_signal', 'normal', 'high_signal', 'must_review')),
  CHECK (scorer_kind IN ('auto', 'llm', 'human'))
);

CREATE INDEX IF NOT EXISTS idx_document_quality_events_document
  ON document_quality_events(document_id, created_at DESC, id DESC);

CREATE INDEX IF NOT EXISTS idx_document_quality_events_label
  ON document_quality_events(quality_label);

CREATE INDEX IF NOT EXISTS idx_document_quality_events_scorer
  ON document_quality_events(scorer_kind, scorer_version);
