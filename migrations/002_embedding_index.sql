CREATE INDEX IF NOT EXISTS idx_chunks_embedding_model
  ON document_chunks(embedding_model)
  WHERE embedding IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_chunks_embedding_hnsw
  ON document_chunks USING hnsw (embedding vector_cosine_ops)
  WHERE embedding IS NOT NULL;
