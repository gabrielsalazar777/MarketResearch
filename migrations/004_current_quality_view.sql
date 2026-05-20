CREATE OR REPLACE VIEW document_current_quality AS
SELECT
  id,
  document_id,
  quality_label,
  quality_score,
  scorer_kind,
  scorer_version,
  reasons,
  metadata,
  created_by,
  created_at
FROM (
  SELECT
    q.*,
    row_number() OVER (
      PARTITION BY q.document_id
      ORDER BY
        CASE q.scorer_kind
          WHEN 'human' THEN 3
          WHEN 'llm' THEN 2
          WHEN 'auto' THEN 1
          ELSE 0
        END DESC,
        q.created_at DESC,
        q.id DESC
    ) AS quality_rank
  FROM document_quality_events q
) ranked
WHERE quality_rank = 1;
