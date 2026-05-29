import importlib.util
import json
from pathlib import Path

import pytest


def load_module():
    script_path = (
        Path(__file__).resolve().parents[1] / "scripts" / "commit_processed_from_log.py"
    )
    spec = importlib.util.spec_from_file_location("commit_processed_from_log", script_path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def write_log(path: Path, results: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"results": results}), encoding="utf-8")


def test_processed_paths_from_log_returns_only_successful_processed_artifacts(tmp_path: Path):
    module = load_module()
    repo_dir = tmp_path
    base_dir = repo_dir / "research-memory"
    processed = base_dir / "data" / "processed" / "tweets" / "sample.json"
    processed.parent.mkdir(parents=True)
    processed.write_text("[]", encoding="utf-8")
    log_path = base_dir / "data" / "logs" / "ingest.json"
    write_log(
        log_path,
        [
            {
                "status": "processed:tweet",
                "destination_path": "data/processed/tweets/sample.json",
            },
            {
                "status": "failed:tweet",
                "destination_path": "data/failed/tweets/bad.json",
            },
        ],
    )

    paths = module.processed_paths_from_log(log_path, base_dir, repo_dir)

    assert paths == [Path("data/processed/tweets/sample.json")]


def test_processed_paths_from_log_rejects_non_processed_destination(tmp_path: Path):
    module = load_module()
    repo_dir = tmp_path
    base_dir = repo_dir / "research-memory"
    outside = base_dir / "README.md"
    outside.parent.mkdir(parents=True)
    outside.write_text("hello", encoding="utf-8")
    log_path = base_dir / "data" / "logs" / "ingest.json"
    write_log(
        log_path,
        [
            {
                "status": "processed:article_markdown",
                "destination_path": "README.md",
            }
        ],
    )

    with pytest.raises(ValueError, match="non-processed path"):
        module.processed_paths_from_log(log_path, base_dir, repo_dir)


def test_default_commit_message_includes_file_count():
    module = load_module()

    message = module.default_commit_message([Path("a"), Path("b")])

    assert "Share processed evidence" in message
    assert "(2 files)" in message
