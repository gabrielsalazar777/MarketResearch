from pathlib import Path

import research_memory.shared_sync as shared_sync
from research_memory.store import IngestionResult


class FakeConnection:
    def __init__(self):
        self.commits = 0
        self.rollbacks = 0

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1


class FakeGitRunner:
    def __init__(self, tracked_paths=None, changed_paths=None):
        self.head = "before-ref"
        self.tracked_paths = tracked_paths or []
        self.changed_paths = changed_paths or []
        self.pulled = False

    def __call__(self, _repo_dir: Path, args: list[str]) -> str:
        if args == ["rev-parse", "HEAD"]:
            return self.head
        if args == ["rev-parse", "--abbrev-ref", "HEAD"]:
            return "main"
        if args[:2] == ["pull", "--ff-only"]:
            self.pulled = True
            self.head = "after-ref"
            return "Fast-forward"
        if args[:3] == ["diff", "--name-only", "--diff-filter=AMR"]:
            return "\n".join(self.changed_paths)
        if args[:1] == ["ls-files"]:
            return "\n".join(self.tracked_paths)
        raise AssertionError(f"Unexpected git args: {args}")


def test_processed_file_kind_accepts_supported_processed_paths():
    assert (
        shared_sync.processed_file_kind(
            Path("data/processed/tweets/sample.json")
        )
        == "tweet"
    )
    assert (
        shared_sync.processed_file_kind(
            Path("data/processed/newsletters/sample.eml")
        )
        == "newsletter_email"
    )
    assert (
        shared_sync.processed_file_kind(
            Path("data/processed/newsletters/sample.md")
        )
        == "newsletter_markdown"
    )
    assert (
        shared_sync.processed_file_kind(
            Path("data/processed/articles/sample.markdown")
        )
        == "article_markdown"
    )
    assert shared_sync.processed_file_kind(Path("inbox/tweets/x.json")) is None


def test_processed_file_kind_detects_marked_x_article_markdown(tmp_path: Path):
    relative_path = Path("data/processed/articles/x-article.md")
    absolute_path = tmp_path / relative_path
    absolute_path.parent.mkdir(parents=True)
    absolute_path.write_text(
        '---\nresearch_memory_type: "x_article_export"\n---\n\n# Article\n\n## Article Body\n\nBody',
        encoding="utf-8",
    )

    assert shared_sync.processed_file_kind(relative_path, absolute_path) == "x_article"


def test_should_ingest_file_skips_same_path_or_same_content(tmp_path: Path):
    repo_dir = tmp_path
    relative_path = Path("data/processed/tweets/sample.json")
    absolute_path = repo_dir / relative_path
    absolute_path.parent.mkdir(parents=True)
    absolute_path.write_text("[]", encoding="utf-8")
    digest = shared_sync.file_sha256(absolute_path)

    should_ingest, _ = shared_sync.should_ingest_file(repo_dir, relative_path, {"files": {}})
    assert should_ingest

    should_ingest, result = shared_sync.should_ingest_file(
        repo_dir,
        relative_path,
        {"files": {relative_path.as_posix(): {"sha256": digest}}},
    )
    assert not should_ingest
    assert result.reason == "same_path_and_content_already_synced"

    renamed_path = Path("data/processed/tweets/renamed.json")
    renamed_absolute = repo_dir / renamed_path
    renamed_absolute.write_text("[]", encoding="utf-8")
    should_ingest, result = shared_sync.should_ingest_file(
        repo_dir,
        renamed_path,
        {"files": {relative_path.as_posix(): {"sha256": digest}}},
    )
    assert not should_ingest
    assert result.reason == "same_content_already_synced"


def test_sync_shared_processed_evidence_initializes_from_all_tracked_files(
    tmp_path: Path,
    monkeypatch,
):
    relative_path = Path("data/processed/tweets/sample.json")
    absolute_path = tmp_path / relative_path
    absolute_path.parent.mkdir(parents=True)
    absolute_path.write_text("[]", encoding="utf-8")
    runner = FakeGitRunner(tracked_paths=[relative_path.as_posix()])

    def fake_ingest_tweet_file(_conn, path):
        assert path == absolute_path
        return IngestionResult(
            run_id="run",
            documents_seen=1,
            documents_inserted=1,
            documents_updated=0,
            mentions_created=0,
            entities_seen=0,
        )

    monkeypatch.setattr(shared_sync, "ingest_tweet_file", fake_ingest_tweet_file)

    result = shared_sync.sync_shared_processed_evidence(
        FakeConnection(),
        repo_dir=tmp_path,
        base_dir=tmp_path / "research-memory",
        skip_pull=True,
        runner=runner,
    )

    assert result.files_ingested == 1
    assert result.candidate_files == 1
    assert (tmp_path / "research-memory" / "data" / "shared-sync-state.json").exists()


def test_sync_shared_processed_evidence_uses_git_diff_after_pull(tmp_path: Path, monkeypatch):
    relative_path = Path("data/processed/articles/article.md")
    absolute_path = tmp_path / relative_path
    absolute_path.parent.mkdir(parents=True)
    absolute_path.write_text("# Article\n\nBody", encoding="utf-8")
    state_path = tmp_path / "research-memory" / "data" / "shared-sync-state.json"
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state_path.write_text('{"files": {}}', encoding="utf-8")
    runner = FakeGitRunner(changed_paths=[relative_path.as_posix()])

    def fake_ingest_markdown_file(_conn, path):
        assert path == absolute_path
        return IngestionResult(
            run_id="run",
            documents_seen=1,
            documents_inserted=1,
            documents_updated=0,
            mentions_created=0,
            entities_seen=0,
        )

    monkeypatch.setattr(shared_sync, "ingest_markdown_file", fake_ingest_markdown_file)

    result = shared_sync.sync_shared_processed_evidence(
        FakeConnection(),
        repo_dir=tmp_path,
        base_dir=tmp_path / "research-memory",
        runner=runner,
    )

    assert runner.pulled
    assert result.before_ref == "before-ref"
    assert result.after_ref == "after-ref"
    assert result.files_ingested == 1


def test_sync_shared_processed_evidence_ingests_newsletter_markdown(
    tmp_path: Path,
    monkeypatch,
):
    relative_path = Path("data/processed/newsletters/newsletter.md")
    absolute_path = tmp_path / relative_path
    absolute_path.parent.mkdir(parents=True)
    absolute_path.write_text("# Newsletter\n\nBody", encoding="utf-8")
    runner = FakeGitRunner(tracked_paths=[relative_path.as_posix()])

    def fake_ingest_newsletter_markdown_file(_conn, path):
        assert path == absolute_path
        return IngestionResult(
            run_id="run",
            documents_seen=1,
            documents_inserted=1,
            documents_updated=0,
            mentions_created=0,
            entities_seen=0,
        )

    monkeypatch.setattr(
        shared_sync,
        "ingest_newsletter_markdown_file",
        fake_ingest_newsletter_markdown_file,
    )

    result = shared_sync.sync_shared_processed_evidence(
        FakeConnection(),
        repo_dir=tmp_path,
        base_dir=tmp_path / "research-memory",
        skip_pull=True,
        runner=runner,
    )

    assert result.files_ingested == 1
    assert result.results[0].evidence_kind == "newsletter_markdown"


def test_sync_shared_processed_evidence_ingests_x_article_markdown(
    tmp_path: Path,
    monkeypatch,
):
    relative_path = Path("data/processed/articles/x-article.md")
    absolute_path = tmp_path / relative_path
    absolute_path.parent.mkdir(parents=True)
    absolute_path.write_text(
        '---\nresearch_memory_type: "x_article_export"\n---\n\n# X Article\n\n'
        "## Article Body\n\n$SIVE article body",
        encoding="utf-8",
    )
    runner = FakeGitRunner(tracked_paths=[relative_path.as_posix()])

    def fake_ingest_x_article_markdown_file(_conn, path):
        assert path == absolute_path
        return IngestionResult(
            run_id="run",
            documents_seen=1,
            documents_inserted=1,
            documents_updated=0,
            mentions_created=1,
            entities_seen=1,
        )

    monkeypatch.setattr(
        shared_sync,
        "ingest_x_article_markdown_file",
        fake_ingest_x_article_markdown_file,
    )

    result = shared_sync.sync_shared_processed_evidence(
        FakeConnection(),
        repo_dir=tmp_path,
        base_dir=tmp_path / "research-memory",
        skip_pull=True,
        runner=runner,
    )

    assert result.files_ingested == 1
    assert result.results[0].evidence_kind == "x_article"


def test_sync_shared_processed_evidence_can_include_local_untracked_files(
    tmp_path: Path,
    monkeypatch,
):
    relative_path = Path("data/processed/tweets/local.json")
    absolute_path = tmp_path / relative_path
    absolute_path.parent.mkdir(parents=True)
    absolute_path.write_text("[]", encoding="utf-8")
    runner = FakeGitRunner(tracked_paths=[])

    def fake_ingest_tweet_file(_conn, path):
        assert path == absolute_path
        return IngestionResult(
            run_id="run",
            documents_seen=1,
            documents_inserted=1,
            documents_updated=0,
            mentions_created=0,
            entities_seen=0,
        )

    monkeypatch.setattr(shared_sync, "ingest_tweet_file", fake_ingest_tweet_file)

    result = shared_sync.sync_shared_processed_evidence(
        FakeConnection(),
        repo_dir=tmp_path,
        base_dir=tmp_path / "research-memory",
        skip_pull=True,
        all_files=True,
        include_untracked=True,
        runner=runner,
    )

    assert result.candidate_files == 1
    assert result.files_ingested == 1
    assert result.results[0].relative_path == relative_path.as_posix()
