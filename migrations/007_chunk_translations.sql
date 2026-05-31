CREATE TABLE IF NOT EXISTS chunk_translations (
  id BIGSERIAL PRIMARY KEY,
  chunk_id BIGINT NOT NULL REFERENCES document_chunks(id) ON DELETE CASCADE,
  source_text_hash TEXT NOT NULL,
  source_language TEXT NOT NULL,
  target_language TEXT NOT NULL DEFAULT 'en',
  translated_text TEXT NOT NULL,
  provider TEXT NOT NULL,
  model TEXT NOT NULL,
  prompt_version TEXT NOT NULL,
  confidence NUMERIC(5,4),
  metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  CHECK (source_language IN ('ko', 'ja', 'cjk', 'mixed_ja_ko', 'latin', 'unknown')),
  CHECK (target_language <> ''),
  CHECK (provider <> ''),
  CHECK (model <> ''),
  CHECK (prompt_version <> ''),
  CHECK (confidence IS NULL OR (confidence >= 0 AND confidence <= 1)),
  UNIQUE (chunk_id, source_text_hash, target_language, provider, model, prompt_version)
);

CREATE INDEX IF NOT EXISTS idx_chunk_translations_chunk
  ON chunk_translations(chunk_id);

CREATE INDEX IF NOT EXISTS idx_chunk_translations_lookup
  ON chunk_translations(target_language, source_language, provider, model, prompt_version);

CREATE INDEX IF NOT EXISTS idx_chunk_translations_fts
  ON chunk_translations USING GIN (to_tsvector('english', coalesce(translated_text, '')));

CREATE TABLE IF NOT EXISTS chunk_translation_embeddings (
  id BIGSERIAL PRIMARY KEY,
  translation_id BIGINT NOT NULL REFERENCES chunk_translations(id) ON DELETE CASCADE,
  embedding vector(1536) NOT NULL,
  embedding_model TEXT NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (translation_id, embedding_model)
);

CREATE INDEX IF NOT EXISTS idx_chunk_translation_embeddings_model
  ON chunk_translation_embeddings(embedding_model);

CREATE INDEX IF NOT EXISTS idx_chunk_translation_embeddings_hnsw
  ON chunk_translation_embeddings USING hnsw (embedding vector_cosine_ops);
