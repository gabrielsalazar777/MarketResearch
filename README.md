# MarketResearch

MarketResearch is a local-first research memory system for collecting market evidence, normalizing it, and making it searchable through a Python CLI backed by Postgres, pgvector, and Apache AGE.

This public repository is the portfolio-safe application layer. It intentionally does not include raw inbox files, processed evidence, secrets, local databases, or private agent notes.

## What It Demonstrates

- End-to-end ingestion for tweets, Markdown research notes, PDF reports, and newsletter emails.
- A normalized Postgres schema with migrations, document chunks, quality scores, source metadata, language buckets, embeddings, and graph edges.
- Hybrid retrieval across full-text search and vector embeddings.
- Optional OpenAI-powered translation and embedding steps without requiring API keys for local unit tests.
- A command-line workflow that can ingest evidence, score quality, translate non-English chunks, sync graph projections, and query by ticker, source, theme, or free text.
- Test coverage for parsing, cleaning, inbox routing, CLI behavior, Gmail sync helpers, graph batching, theme exchange, translation, and storage logic.

## Repository Map

| Path | Purpose |
| --- | --- |
| `src/research_memory/` | Python package for ingestion, parsing, storage, search, quality scoring, embeddings, translations, graph operations, and CLI commands. |
| `migrations/` | Database migrations for the research memory schema, pgvector indexes, quality views, graph metadata, and translation language buckets. |
| `docker/` and `docker-compose.yml` | Local Postgres image with pgvector and Apache AGE support. |
| `scripts/` | One-click command wrappers and utility scripts for ingestion, timing, verification, and theme import/export. |
| `tests/` | Pytest suite covering the main ingestion and query workflows. |

## Quick Start

Install the package and run the test suite:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e ".[dev]"
python -m pytest
```

Start the local database and apply migrations:

```bash
docker compose up -d --build
research-memory migrate
research-memory db-health
```

Inspect the CLI:

```bash
research-memory --help
research-memory search --help
research-memory hybrid-search --help
research-memory ticker --help
research-memory theme --help
```

## Local Data Flow

Runtime data is created locally and ignored by git:

```text
inbox/      # files waiting to be ingested
data/       # processed evidence, logs, failures, and generated artifacts
secrets/    # local OAuth or API credentials
.env*       # local configuration
```

For a full local ingestion run, place files into the generated `inbox/` folders, then run one of the wrappers in `scripts/`:

```bash
open scripts/ingest.command
```

On Windows, use the matching `.cmd` wrappers in the same directory.

## Selected CLI Commands

```bash
research-memory ingest-inbox
research-memory detect-languages
research-memory score-quality
research-memory translate-missing
research-memory embed-chunks
research-memory graph-sync
research-memory search "liquid cooling"
research-memory hybrid-search "edge AI infrastructure"
research-memory ticker NVDA
research-memory create-theme "AI Infrastructure"
research-memory theme "AI Infrastructure"
```

Commands that call external APIs are optional and only run when credentials are provided in the local environment.

## Privacy Boundary

This repository is designed to show the engineering work without publishing a private research corpus. The public history excludes local run logs, raw documents, processed documents, OAuth secrets, private environment templates, and internal agent notes.
