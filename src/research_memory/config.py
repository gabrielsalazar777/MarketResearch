"""Runtime configuration."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Iterable, Optional

DEFAULT_DATABASE_URL = (
    "postgresql://research_memory:research_memory@localhost:54329/research_memory"
)
DEFAULT_EMBEDDING_MODEL = "text-embedding-3-small"
DEFAULT_EMBEDDING_DIMENSIONS = 1536
DEFAULT_EMBEDDING_BATCH_SIZE = 64
DEFAULT_TRANSLATION_MODEL = "gpt-5-mini"
DEFAULT_TRANSLATION_BATCH_SIZE = 20


def dotenv_candidates() -> Iterable[Path]:
    package_path = Path(__file__).resolve()
    project_dir = package_path.parents[2]
    repo_dir = package_path.parents[3]
    cwd = Path.cwd()
    seen = set()
    for path in (
        cwd / ".env",
        cwd.parent / ".env",
        project_dir / ".env",
        repo_dir / ".env",
    ):
        if path in seen:
            continue
        seen.add(path)
        yield path


def load_dotenv_file(path: Path) -> None:
    if not path.exists() or not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, value = stripped.split("=", 1)
        key = key.strip()
        value = value.strip().strip("\"'")
        if key and key not in os.environ:
            os.environ[key] = value


def load_local_env() -> None:
    for path in dotenv_candidates():
        load_dotenv_file(path)


def env_value(*names: str) -> Optional[str]:
    load_local_env()
    for name in names:
        value = os.environ.get(name)
        if value:
            return value
    return None


def database_url() -> str:
    """Return the configured database URL."""
    return (
        env_value("RESEARCH_MEMORY_DATABASE_URL", "DATABASE_URL")
        or DEFAULT_DATABASE_URL
    )


def openai_api_key() -> str:
    """Return an OpenAI API key from local env without exposing its value."""
    value = env_value("OPENAI_API_KEY", "OPENAI_KEY")
    if not value:
        raise RuntimeError("Missing OPENAI_API_KEY or OPENAI_KEY in environment/.env.")
    return value


def embedding_model() -> str:
    return env_value("RESEARCH_MEMORY_EMBEDDING_MODEL") or DEFAULT_EMBEDDING_MODEL


def embedding_dimensions() -> int:
    value = env_value("RESEARCH_MEMORY_EMBEDDING_DIMENSIONS")
    return int(value) if value else DEFAULT_EMBEDDING_DIMENSIONS


def embedding_batch_size() -> int:
    value = env_value("RESEARCH_MEMORY_EMBEDDING_BATCH_SIZE")
    return int(value) if value else DEFAULT_EMBEDDING_BATCH_SIZE


def translation_model() -> str:
    return env_value("RESEARCH_MEMORY_TRANSLATION_MODEL") or DEFAULT_TRANSLATION_MODEL


def translation_batch_size() -> int:
    value = env_value("RESEARCH_MEMORY_TRANSLATION_BATCH_SIZE")
    return int(value) if value else DEFAULT_TRANSLATION_BATCH_SIZE
