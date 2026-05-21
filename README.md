# Research Memory

Local v1 of the Research Evidence Memory module.

This project ingests research evidence into Postgres with pgvector enabled, preserves raw source payloads, extracts basic ticker entities from the current tweet export shape, and exposes CLI queries for AI-assisted research workflows.

## What Exists In V1

- Docker Compose for Postgres + pgvector.
- SQL migrations.
- Python CLI for migration, tweet cleaning, tweet ingestion, and queries.
- Parser for the current root tweet export shape.
- Parser for local Markdown articles with optional simple frontmatter.
- Parser for local PDFs with text extraction and page-aware chunks.
- Parser for Gmail-downloaded `.eml` newsletters with Bloomberg v1 cleaning.
- Source timestamp derivation for Markdown/PDF files from visible dates, metadata, filenames, or unknown fallback.
- Append-only document quality labels with deterministic v1 scoring and manual overrides.
- Raw payload preservation.
- Normalized searchable text.
- Cashtag ticker entity extraction.
- Source-account, ticker, theme/text, and general search queries.
- Embedding generation for document chunks using OpenAI embeddings.
- Hybrid retrieval that combines full-text search with pgvector semantic search.
- Search/hybrid retrieval downranks low-signal/noise documents, while theme lookup excludes noise by default.

## Quick Start

### One-Click Inbox Flow

Each person gets their own local inbox and local processed/failed folders. These are gitignored.

1. Start Docker Desktop.
2. Drop raw tweet JSON exports into `inbox/tweets/`, Markdown articles into `inbox/articles/`, PDFs into `inbox/pdfs/`, or newsletter `.eml` files into `inbox/newsletters/`.
3. Run the one-click script:
   - macOS: double-click `ingest.command`
   - Windows: double-click `ingest.cmd`

The script starts the database, creates the Python environment if needed, applies migrations, ingests every `.json` file in `inbox/tweets/`, every `.md`/`.markdown` file in `inbox/articles/`, every `.pdf` file in `inbox/pdfs/`, and every `.eml` file in `inbox/newsletters/`, scores document quality, then moves files to:

- `data/processed/tweets/`, `data/processed/articles/`, `data/processed/pdfs/`, or `data/processed/newsletters/` on success;
- `data/failed/tweets/`, `data/failed/articles/`, `data/failed/pdfs/`, or `data/failed/newsletters/` on failure, with an `.error.txt` file.

If `OPENAI_KEY` or `OPENAI_API_KEY` is available, the script also embeds missing chunks after ingestion and quality scoring. If no key is available, ingestion and quality scoring still succeed and the script prints that embeddings were skipped. Each run writes a local log under `data/logs/`.

### Manual CLI Flow

From this directory:

```bash
docker compose up -d
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -e ".[dev]"
research-memory migrate
research-memory ingest-tweets ../twitter-ListTimeline-1779110760541.json
research-memory ingest-markdown ../insane_analyst_x_interview.md
research-memory ingest-pdf "../optical networking.pdf"
research-memory ingest-newsletter "inbox/newsletters/Era of the colossal IPO.eml"
research-memory score-quality --limit 1000
research-memory embed-chunks --limit 500
research-memory ingest-inbox
research-memory source ParadisLabs --limit 5
research-memory ticker CRWV --limit 5
research-memory search "debt profile" --limit 5
research-memory hybrid-search "AI optical networking bottlenecks" --limit 5
research-memory source ParadisLabs --since 2026-05-18 --limit 10
```

If Docker Desktop hangs while pulling the public pgvector image because of the credential helper, use a temporary Docker config for the pull/start:

```bash
mkdir -p /tmp/marketresearch-docker-config
printf '{"auths":{}}\n' > /tmp/marketresearch-docker-config/config.json
DOCKER_CONFIG=/tmp/marketresearch-docker-config docker pull pgvector/pgvector:pg16-trixie
DOCKER_CONFIG=/tmp/marketresearch-docker-config docker-compose up -d
```

If `psql` is not installed locally, use the container:

```bash
docker compose exec db psql -U research_memory -d research_memory
```

If an existing local database volume warns about a collation version mismatch after a Docker image change, refresh it with:

```bash
docker compose exec db psql -U research_memory -d research_memory -c "REINDEX DATABASE research_memory;"
docker compose exec db psql -U research_memory -d research_memory -c "ALTER DATABASE research_memory REFRESH COLLATION VERSION;"
```

## Configuration

The CLI reads `RESEARCH_MEMORY_DATABASE_URL` first, then `DATABASE_URL`.

Default:

```text
postgresql://research_memory:research_memory@localhost:54329/research_memory
```

Copy `.env.example` to `.env` if you want a local override.

Embedding configuration:

```text
OPENAI_KEY=sk-...
RESEARCH_MEMORY_EMBEDDING_MODEL=text-embedding-3-small
RESEARCH_MEMORY_EMBEDDING_DIMENSIONS=1536
RESEARCH_MEMORY_EMBEDDING_BATCH_SIZE=64
RESEARCH_MEMORY_QUALITY_LIMIT=1000
RESEARCH_MEMORY_EMBED_LIMIT=500
```

The CLI also accepts `OPENAI_API_KEY`. The default embedding model is `text-embedding-3-small` at 1536 dimensions because the current pgvector column is `vector(1536)`.

## CLI

```bash
research-memory migrate
research-memory db-health
research-memory init-dirs
research-memory ingest-inbox
research-memory clean-tweets ../twitter-ListTimeline-1779110760541.json --output data/cleaned.json
research-memory ingest-tweets ../twitter-ListTimeline-1779110760541.json
research-memory ingest-markdown ../insane_analyst_x_interview.md
research-memory ingest-pdf "../optical networking.pdf"
research-memory ingest-newsletter "inbox/newsletters/Era of the colossal IPO.eml"
research-memory score-quality --limit 1000
research-memory score-quality --limit 1000 --rescore
research-memory mark-quality 123 normal --reason "Human reviewed; useful context."
research-memory embed-chunks --limit 500
research-memory search "AI buildout"
research-memory hybrid-search "AI optical networking bottlenecks"
research-memory source ParadisLabs
research-memory ticker NBIS
research-memory ticker AMD --since 2026-05-18
research-memory theme "AI Buildout Energy"
research-memory theme "AI Buildout Energy" --include-noise
research-memory create-theme "AI Buildout - Energy" --alias "data center power" --status proposed
research-memory list-themes
```

## Notes

- The current root tweet export shape is the v1 tweet contract.
- Markdown articles can be loose raw Markdown. Optional frontmatter is supported for `title`, `source`, `author`, `author_handle`, `url`, and `published_at`.
- PDFs are text-first in v1. The parser preserves PDF metadata, extracts page text with `pypdf`, and stores page numbers on chunk metadata. Scanned/image-only PDFs will need OCR later.
- Newsletter emails are `.eml` files from Gmail download. V1 prefers `text/plain`, preserves headers/plain/HTML in `raw_payload`, removes Bloomberg tracking/footer/subscription/opinion/game furniture from searchable text, and dedupes by `Message-ID`.
- Markdown/PDF timestamps prefer visible source/header dates, then source metadata/frontmatter, then filename dates, then `unknown`.
- Official X API ingestion should be added as a second parser adapter later.
- Document quality is advisory and append-only. Raw documents are never deleted or rewritten by quality scoring.
- The v1 auto scorer is intentionally conservative: it only labels `noise`, `low_signal`, or `normal`. Human `mark-quality` overrides win over auto labels.
- Normal search and hybrid search include noisy documents by default but downrank them. Theme lookup excludes noise by default; use `--include-noise` to audit those matches.
- Embeddings are generated explicitly with `research-memory embed-chunks`; the one-click inbox scripts call that command automatically only when an OpenAI key is available.
- Hybrid search requires embedded chunks and an OpenAI key for query embedding.
- Generated data and local database files are intentionally gitignored.
- The database container is bound to `127.0.0.1` for local development. Docker Scout still reports upstream OS/package CVEs for the pgvector image; re-scan before any shared or production deployment.
