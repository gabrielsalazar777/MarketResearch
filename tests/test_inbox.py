from pathlib import Path

from research_memory.inbox import ensure_inbox_dirs, unique_destination


def test_ensure_inbox_dirs_creates_local_staging_tree(tmp_path: Path):
    ensure_inbox_dirs(tmp_path)

    assert (tmp_path / "inbox" / "tweets").is_dir()
    assert (tmp_path / "inbox" / "articles").is_dir()
    assert (tmp_path / "inbox" / "pdfs").is_dir()
    assert (tmp_path / "inbox" / "newsletters").is_dir()
    assert (tmp_path / "data" / "processed" / "tweets").is_dir()
    assert (tmp_path / "data" / "processed" / "articles").is_dir()
    assert (tmp_path / "data" / "processed" / "pdfs").is_dir()
    assert (tmp_path / "data" / "processed" / "newsletters").is_dir()
    assert (tmp_path / "data" / "failed" / "tweets").is_dir()
    assert (tmp_path / "data" / "failed" / "articles").is_dir()
    assert (tmp_path / "data" / "failed" / "pdfs").is_dir()
    assert (tmp_path / "data" / "failed" / "newsletters").is_dir()
    assert (tmp_path / "data" / "logs").is_dir()


def test_unique_destination_avoids_overwrite(tmp_path: Path):
    source = tmp_path / "tweet-export.json"
    source.write_text("[]", encoding="utf-8")
    destination_dir = tmp_path / "processed"
    destination_dir.mkdir()
    first = destination_dir / "20260518-120000-tweet-export.json"
    first.write_text("[]", encoding="utf-8")

    destination = unique_destination(destination_dir, source, "20260518-120000")

    assert destination == destination_dir / "20260518-120000-tweet-export-2.json"
