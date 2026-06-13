# Research Memory

Local research evidence memory for MarketResearch.

It ingests tweets, Markdown articles, exported X Articles, PDFs, and Gmail-downloaded newsletter emails into a local Postgres database with pgvector and Apache AGE so Gabe and AI agents can search prior evidence, ask about tickers/themes, traverse graph relationships, and keep research context across days.

This is **not** a trading bot, alert engine, or execution system. It stores and retrieves research evidence.

## Fast Start For Gabe Or Gabe

Each person runs their own local copy. Inbox files, logs, `.env`, virtualenvs, secrets, and the local database are intentionally gitignored. Sanitized processed evidence can be shared deliberately.

### What You Need Installed

- Git.
- Docker Desktop, running before ingestion.
- Python 3.10 or newer. Python 3.12 is preferred.
- Optional: an OpenAI API key if you want embeddings and hybrid semantic search.

### Clone

macOS:

```bash
git clone https://github.com/gabrielsalazar777/marketresearch.git
```

Windows PowerShell:

```powershell
git clone https://github.com/gabrielsalazar777/marketresearch.git
```

### Add Files To The Inbox

Put source files here:

- Tweets: `inbox/tweets/`
- Markdown articles and exported X Article JSON files: `inbox/articles/`
- PDFs: `inbox/pdfs/`
- Gmail-downloaded newsletter emails: `inbox/newsletters/`

Supported file types:

- Tweet exports: `.json`
- Markdown: `.md`, `.markdown`
- Exported X Articles: `.json`
- PDFs: `.pdf`
- Newsletters: `.eml`

### Run One-Click Ingestion

macOS:

```bash
open ingest.command
```

Or double-click `ingest.command`.

Windows:

```powershell
.\ingest.cmd
```

Or double-click `ingest.cmd`.

The script will:

- start local Postgres + pgvector + Apache AGE through Docker;
- build the custom DB image only on first setup, or when `RESEARCH_MEMORY_REBUILD_DB=1` is set;
- force the local Docker database at `localhost:54329` unless `RESEARCH_MEMORY_ALLOW_CUSTOM_DB=1` is set;
- create the Python virtual environment if needed;
- install the local package;
- apply database migrations;
- ingest every supported file in the inbox;
- convert processed newsletter emails into clean structured Markdown after successful ingestion;
- move successful processed artifacts to `data/processed/`;
- move failed files to `data/failed/` with an error note;
- print `START` / `DONE` timing lines for each major phase so slow runs can be diagnosed;
- score document quality;
- detect non-English chunks from the current ingestion run and cache English translations when `OPENAI_KEY` or `OPENAI_API_KEY` is configured;
- sync the graph projection;
- embed missing chunks if `OPENAI_KEY` or `OPENAI_API_KEY` is configured.

### Optional OpenAI Key

Create `.env` and add one line:

```text
OPENAI_KEY=sk-...
```

The `.env` file is local and gitignored. Without this key, ingestion and quality scoring still work; only translations, embeddings, and hybrid semantic search are skipped.

### Translation Behavior

Original source text remains canonical. English translations are cached as derived chunk records and can be embedded for English search over non-English evidence.

The one-click ingestion and shared-sync flows translate eligible non-English chunks from the current run automatically when an OpenAI key exists. They do not backfill older corpus rows unless you run the CLI manually without a run cutoff.

- tweets use the short-form market-tweet translation prompt;
- articles, exported X Articles, PDFs, and newsletters use context-aware chunk translation with document metadata plus the previous and next chunk supplied as context;
- French, Korean, Japanese, CJK-only, and mixed Japanese/Korean buckets are eligible by default;
- non-English buckets require at least five language-specific word/signals in the same language before a chunk is eligible;
- English/ordinary Latin text is not translated by default.

Manual examples:

```bash
research-memory detect-languages --force
research-memory translate-missing --limit 500
research-memory translate-missing --ingested-since 2026-06-13T15:38:00+00:00 --limit 500
research-memory translate-missing --document-type tweet --limit 500
research-memory translate-missing --document-type x_article --language fr --limit 50
research-memory embed-translations --limit 500
```

### Optional Gmail Newsletter Sync

Gmail sync is local and read-only. It downloads matching messages as raw `.eml` files into `inbox/newsletters/`, then the normal inbox flow ingests, cleans, scores, and embeds them.

Put the downloaded Google OAuth Desktop app JSON here:

```text
secrets/gmail-oauth-client.json
```

The first sync opens a Google consent screen and stores a local token at `secrets/gmail-token.json`. Gmail sync state is stored at `data/gmail/newsletter-sync-state.json` so already downloaded emails are skipped on later runs.

Default Bloomberg sync:

```bash
research-memory sync-gmail-newsletters
```

Custom sync:

```bash
research-memory sync-gmail-newsletters --query "from:noreply@news.bloomberg.com newer_than:2d" --max-results 25
```

Run Gmail sync plus normal ingestion with the opt-in one-click scripts:

macOS:

```bash
open ingest-with-gmail.command
```

Windows:

```powershell
.\ingest-with-gmail.cmd
```

Use `ingest.command` or `ingest.cmd` when you only want to ingest files already in the inbox. The Gmail one-click scripts ask how many days back to query and default to 2 days when you press Return. Override defaults with `RESEARCH_MEMORY_GMAIL_DAYS`, `RESEARCH_MEMORY_GMAIL_QUERY`, and `RESEARCH_MEMORY_GMAIL_MAX_RESULTS`.

The optional `ingest-with-gmail-and-push.command` and `ingest-with-gmail-and-push.cmd` scripts also commit and push shareable processed evidence. They include successful artifacts from the current ingest log plus any untracked, non-ignored files already under `data/processed/`, so a previously interrupted run can still share its processed tweets, articles, PDFs, or newsletters on the next push run.

### Shared Evidence Sync

Gabe can share sanitized processed evidence through git without sharing one cloud database. Each person keeps their own local Postgres database.

To pull `main` and ingest shared processed evidence into the local DB:

macOS:

```bash
open sync-shared-evidence.command
```

Windows:

```powershell
.\sync-shared-evidence.cmd
```

The sync command:

- pulls `origin/main` with fast-forward only;
- prints per-phase timing lines for git pull/ingest, language detection, quality scoring, graph sync, embeddings, and verification;
- on first run, considers all tracked files in `data/processed/`;
- on later runs, considers only processed evidence files introduced by the pull;
- skips files already synced by the same path and SHA-256 content;
- also skips duplicate content already seen under a different processed path;
- ingests supported processed tweets, articles, PDFs, and structured newsletter Markdown;
- quality-scores newly unscored documents;
- translates missing non-English chunks when `OPENAI_KEY` or `OPENAI_API_KEY` exists;
- embeds missing chunks when `OPENAI_KEY` or `OPENAI_API_KEY` exists.

Local sync state is stored in `data/shared-sync-state.json` and is intentionally not committed.

### Shared Theme Sync

Gabe can also share approved/proposed research themes through `shared/themes/theme-pack.json`.

To pull the latest shared theme pack from git, preview the exact DB delta, approve import, and refresh the graph projection:

macOS:

```bash
open theme-import.command
```

Windows:

```powershell
.\theme-import.cmd
```

To preview local theme changes, approve export into the shared pack, then optionally commit and push that pack:

macOS:

```bash
open theme-export.command
```

Windows:

```powershell
.\theme-export.cmd
```

Theme import/export is review-first. The CLI prints added/updated themes, memberships, and conflicts before applying anything. Export commits only `shared/themes/theme-pack.json`, and only after the final push prompt is approved.

## Quick Queries

Run these from `` after ingestion.

macOS:

```bash
cd research-memory
```

Windows PowerShell:

```powershell
cd research-memory
```

Search text:

```bash
research-memory search "AI optical networking" --limit 5
```

Hybrid semantic search, requires embeddings:

```bash
research-memory hybrid-search "AI data center power bottlenecks" --limit 5
```

Find a ticker:

```bash
research-memory ticker AMD --limit 10
```

Review a source account:

```bash
research-memory source ParadisLabs --limit 10
```

Search a theme:

```bash
research-memory theme "AI buildout energy" --limit 10
```

Audit noise-labeled theme matches:

```bash
research-memory theme "AI buildout energy" --include-noise --limit 10
```

## Common Manual Commands

Apply migrations:

```bash
research-memory migrate
```

Check DB connection:

```bash
research-memory db-health
```

Create inbox/data directories:

```bash
research-memory init-dirs
```

Ingest everything in the inbox:

```bash
research-memory ingest-inbox
```

Download matching Gmail newsletters into `inbox/newsletters/`:

```bash
research-memory sync-gmail-newsletters
```

Pull shared processed evidence from GitHub and ingest it locally:

```bash
research-memory sync-shared-evidence
```

Rebuild the Apache AGE graph projection from relational truth:

```bash
research-memory graph-sync
```

Inspect an entity/theme/document neighborhood:

```bash
research-memory graph-neighborhood entity AMD --depth 2
```

Add a ticker to a theme:

```bash
research-memory theme-add-ticker "AI buildout" AMD --status proposed --reason "Manual research grouping."
```

List theme members:

```bash
research-memory theme-members "AI buildout"
```

Score document quality:

```bash
research-memory score-quality --limit 1000
```

Embed missing chunks:

```bash
research-memory embed-chunks --limit 500
```

Manually override quality:

```bash
research-memory mark-quality 123 normal --reason "Human reviewed; useful context."
```

## Manual Setup Without One-Click

Use this only when debugging or when an agent needs a precise setup path.

macOS:

```bash
cd research-memory && docker compose up -d --build && python3 -m venv .venv && . .venv/bin/activate && python -m pip install -e . && research-memory migrate
```

Windows PowerShell:

```powershell
cd research-memory; docker compose up -d --build; py -3.12 -m venv .venv; .\.venv\Scripts\Activate.ps1; python -m pip install -e .; research-memory migrate
```

If PowerShell blocks venv activation, run:

```powershell
Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
```

## What Exists

- Local Postgres + pgvector + Apache AGE through Docker Compose.
- SQL migrations.
- Python CLI named `research-memory`.
- Inbox ingestion for tweets, Markdown articles, exported X Articles, PDFs, and `.eml` newsletters.
- Parser for the current tweet export JSON shape.
- Parser for loose Markdown articles with optional simple frontmatter.
- Parser for exported X Article JSON files that writes cleaned processed Markdown and ingests them as `x_article` documents.
- Parser for text-first PDFs with page-aware chunks.
- Parser for Gmail-downloaded `.eml` newsletters and processed newsletter Markdown.
- Read-only Gmail newsletter sync into `inbox/newsletters/`.
- Bloomberg newsletter cleaner that removes footer/subscription/tracking/opinion/game clutter before newsletter Markdown is shared or chunked.
- Raw payload preservation for tweets/articles/PDFs; newsletters preserve cleaned structured artifacts and safe metadata instead of MIME/HTML.
- Normalized searchable text.
- Timestamp derivation for Markdown/PDF files.
- Source-account, ticker, theme, text, and hybrid search queries.
- Hierarchical parent/child retrieval with matched chunk metadata, sibling chunk context, and optional full-document context.
- Rebuildable Apache AGE graph projection for source, document, chunk, entity, and theme traversal.
- Explicit `research_edges` for human/auto/LLM-ready graph relationships with evidence provenance.
- Append-only quality scoring with manual overrides.
- Optional OpenAI embeddings using `text-embedding-3-small`.

## Single-Stock Workflow

MarketResearch single-stock research and theme synthesis live in `MarketResearch/Shared/`, split into two folders:

- `Shared/drafts/<TICKER>.md` — one file per single-stock deep dive. Flat folder, ticker-named. Each draft has cleared the Backroom-to-Shared promotion gate and is visible to Aster. The draft's frontmatter records the theme assignment; the body does not embed wikilinks to the theme hub (per the Folder Hub Tree convention — parent-only edges, no sibling cross-links).
- `Shared/finals/<Theme>/<Theme>.md` — one file per theme hub, plus (optionally) any promoted picks under that theme inside the same folder. The theme hub is the entry point: it lists the relevant single-stock DDs from `drafts/` via its Sub-Pages section and carries the cross-stock framing, comparative tables, and open questions for the theme.

Each promotion is its own approval gate. A single-stock DD can be promoted to `drafts/` without its theme hub being promoted (and vice versa). Both stages need an explicit Gabe-or-Gabe "promote" call per the MarketResearch Project Rules. The `Backroom/` originals stay put as working scratchpads — promotion is a copy with transformations (frontmatter rewrite, callout swap, wikilink repointing), not a delete.

## Data Model, In Plain English

`documents` are the original evidence objects: one tweet, one article, one PDF, or one newsletter email.

`document_chunks` are searchable slices of each document. Tweets are one chunk today. Long newsletters, articles, and PDFs become multiple chunks.

`sources` identify where evidence came from, such as an X account, article source, PDF file, or newsletter sender.

`entities`, `entity_aliases`, and `entity_mentions` support ticker/entity lookup. Current v1 extraction is basic and should expand in the entity/alias phase.

`themes`, `theme_aliases`, and `theme_memberships` support proposed/canonical research themes. Gabe must approve canonical themes.

`research_edges` stores explicit graph relationships that do not naturally fit existing mention or theme-membership tables. Mechanical evidence facts can be active immediately; inferred research relationships should stay proposed until Gabe promotes them.

Apache AGE stores a rebuildable graph projection named `research_memory`. It is not the source of truth; rerun `research-memory graph-sync` whenever the projection needs to be refreshed.

`document_quality_events` is append-only. It stores auto, LLM, or human quality labels without deleting raw evidence.

`document_current_quality` is a view that chooses the current winning quality label. Human overrides win over LLM labels, LLM labels win over auto labels, and newer rows win within the same scorer kind.

## Quality Behavior

Raw evidence is preserved even when it is noisy.

The deterministic v1 scorer can label documents:

- `noise`
- `low_signal`
- `normal`
- `high_signal`
- `must_review`

The auto scorer currently assigns only `noise`, `low_signal`, or `normal`.

Normal search and hybrid search include noisy documents by default, but downrank `noise` and `low_signal` so better evidence tends to appear first.

Theme lookup excludes `noise` by default. Use `--include-noise` for audits.

## Source Notes

Tweets:

- The current root tweet export shape is the v1 tweet contract.
- Future official X API support should be added as a separate parser adapter.
- Duplicate tweets are deduped by document identity.

Markdown:

- Loose raw Markdown is accepted.
- Optional frontmatter fields: `title`, `source`, `author`, `author_handle`, `url`, `published_at`.
- If no date is visible or provided, timestamp confidence is stored as unknown.

PDF:

- PDFs are text-first in v1.
- PDF metadata and page numbers are preserved where available.
- Scanned/image-only PDFs need OCR later.

Newsletter emails:

- V1 supports `.eml` files downloaded from Gmail.
- Read-only Gmail sync can download matching emails into `inbox/newsletters/`.
- Inbox `.eml` files are cleaned into structured processed Markdown before DB ingestion.
- Processed newsletter Markdown is the shareable artifact and re-ingestion contract.
- Searchable text is cleaned before chunking, with opinion/footer/subscription/tracking clutter removed.
- Duplicate emails are deduped by `Message-ID` when present.
- Gmail sync state skips already downloaded Gmail message IDs before ingestion.
- Personal mail headers, email addresses, URL tracking, MIME base64, and HTML furniture are excluded from processed newsletter Markdown.

## Local Files And Git

These paths are local runtime state and should not be committed:

- `.env`
- `.venv/`
- `secrets/`
- `inbox/`
- `data/gmail/`
- `data/shared-sync-state.json`
- `data/failed/`
- `data/logs/`
- local Docker volume data

Each clone has its own local DB. Gabe do **not** automatically share ingested data just because they share the repo.

Older processed newsletter `.eml` files can still be audited or sanitized manually, but new inbox ingestion writes structured `.md` newsletter artifacts instead:

```bash
python3 scripts/sanitize_processed_emails.py
```

The sanitizer removes personal mail headers, redacts email addresses, and strips URL query/fragment tracking while keeping the email ingestable.

## Configuration

The CLI reads the database URL from:

1. `RESEARCH_MEMORY_DATABASE_URL`
2. `DATABASE_URL`
3. default local Docker URL

Default database URL:

```text
postgresql://research_memory:research_memory@localhost:54329/research_memory
```

Embedding config:

```text
OPENAI_KEY=sk-...
RESEARCH_MEMORY_EMBEDDING_MODEL=text-embedding-3-small
RESEARCH_MEMORY_EMBEDDING_DIMENSIONS=1536
RESEARCH_MEMORY_EMBEDDING_BATCH_SIZE=64
RESEARCH_MEMORY_QUALITY_LIMIT=1000
RESEARCH_MEMORY_EMBED_LIMIT=500
RESEARCH_MEMORY_GMAIL_DAYS=2
RESEARCH_MEMORY_GMAIL_QUERY=from:noreply@news.bloomberg.com newer_than:2d
RESEARCH_MEMORY_GMAIL_MAX_RESULTS=25
```

`OPENAI_API_KEY` is also accepted.

## Troubleshooting

If Docker is not running, start Docker Desktop and rerun the one-click script.

If Python is missing, install Python 3.12 and rerun the one-click script.

If the database is unreachable, from `` run:

```bash
docker compose up -d
```

If the custom database image is missing or intentionally needs to be rebuilt after a DB-image change, run:

```bash
RESEARCH_MEMORY_REBUILD_DB=1 ./ingest.command
```

If `psql` is not installed locally, use the container:

```bash
docker compose exec db psql -U research_memory -d research_memory
```

If an existing local database volume warns about collation after a Docker image change:

```bash
docker compose exec db psql -U research_memory -d research_memory -c "REINDEX DATABASE research_memory;"
```

Then:

```bash
docker compose exec db psql -U research_memory -d research_memory -c "ALTER DATABASE research_memory REFRESH COLLATION VERSION;"
```

If Docker Desktop hangs while pulling/building the database image because of credential helper issues, macOS agents can use:

```bash
mkdir -p /tmp/marketresearch-docker-config && printf '{"auths":{}}\n' > /tmp/marketresearch-docker-config/config.json && DOCKER_CONFIG=/tmp/marketresearch-docker-config docker compose up -d
```

## Agent Orientation

Start here before changing code:

- Package code: `src/research_memory/`
- Tests: `tests/`
- SQL migrations: `migrations/`
- One-click macOS inbox-only script: `ingest.command`
- One-click Windows inbox-only script: `ingest.cmd`
- One-click macOS Gmail+inbox script: `ingest-with-gmail.command`
- One-click Windows Gmail+inbox script: `ingest-with-gmail.cmd`
- One-click macOS shared-evidence sync script: `sync-shared-evidence.command`
- One-click Windows shared-evidence sync script: `sync-shared-evidence.cmd`
- One-click macOS shared-theme import script: `theme-import.command`
- One-click Windows shared-theme import script: `theme-import.cmd`
- One-click macOS shared-theme export script: `theme-export.command`
- One-click Windows shared-theme export script: `theme-export.cmd`
- Docker service: `docker-compose.yml`
- Custom DB image build: `docker/Dockerfile.db`
- Planning docs: `agents/`

Important implementation boundaries:

- Keep source-specific parsing isolated in parser/ingestion code so future X API and Gmail API adapters can be added without reshaping the DB.
- Preserve raw payloads where safe; newsletter emails are converted to cleaned Markdown artifacts for sharing and re-ingestion.
- `scripts/sanitize_processed_emails.py` remains a backstop for older processed `.eml` files or manual audits.
- Do not infer Gabe's live research opinions into saved theses automatically.
- Canonical themes require Gabe approval.
- Quality labels are retrieval policy, not deletion policy.
- Keep local data, secrets, and runtime folders gitignored.

After code changes, update `agents/summary.md` and the top of `agents/changelog.md`, then run the relevant tests.

Useful validation commands:

```bash
python -m pytest
```

```bash
python -m pip install -e ".[dev]"
```

```bash
python -m pip_audit
```

```bash
git diff --check
```
