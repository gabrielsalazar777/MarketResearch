ALTER TABLE chunk_translations
  DROP CONSTRAINT IF EXISTS chunk_translations_source_language_check;

ALTER TABLE chunk_translations
  ADD CONSTRAINT chunk_translations_source_language_check
  CHECK (source_language IN ('ko', 'ja', 'cjk', 'mixed_ja_ko', 'fr', 'latin', 'unknown'));
