ALTER TABLE themes
  DROP CONSTRAINT IF EXISTS themes_status_check;

ALTER TABLE themes
  ADD CONSTRAINT themes_status_check
  CHECK (status IN ('proposed', 'canonical', 'rejected', 'parked'));

ALTER TABLE themes
  ADD COLUMN IF NOT EXISTS created_by TEXT,
  ADD COLUMN IF NOT EXISTS updated_by TEXT;

ALTER TABLE theme_memberships
  ADD COLUMN IF NOT EXISTS created_by TEXT,
  ADD COLUMN IF NOT EXISTS updated_by TEXT,
  ADD COLUMN IF NOT EXISTS metadata JSONB NOT NULL DEFAULT '{}'::jsonb;
