import io
import json
from argparse import Namespace
from contextlib import nullcontext

from psycopg.errors import UndefinedTable

import research_memory.cli as cli
from research_memory.inbox import InboxFileResult, InboxIngestionResult
from research_memory.store import IngestionResult


def article_candidate():
    return {
        "tweet_id": "tweet-1",
        "tweet_url": "https://twitter.com/source/status/tweet-1",
        "article_url": "https://x.com/i/article/article-1",
        "author_handle": "source",
        "posted_at": "2026-05-19T10:59:03+00:00",
        "snippet": "https://t.co/article",
        "reasons": ["x_article_url"],
    }


def test_cmd_ingest_tweets_json_includes_article_link_candidates(tmp_path, monkeypatch, capsys):
    source = tmp_path / "tweets.json"
    source.write_text("[]", encoding="utf-8")

    def fake_ingest_tweet_file(_conn, path):
        assert path == source
        return IngestionResult(
            run_id="run",
            documents_seen=1,
            documents_inserted=1,
            documents_updated=0,
            mentions_created=0,
            entities_seen=0,
            article_link_candidates=[article_candidate()],
        )

    monkeypatch.setattr(cli, "connect", lambda: nullcontext(object()))
    monkeypatch.setattr(cli, "ingest_tweet_file", fake_ingest_tweet_file)

    assert cli.cmd_ingest_tweets(Namespace(input=str(source))) == 0

    payload = json.loads(capsys.readouterr().out)
    assert payload["article_link_candidates"][0]["article_url"] == (
        "https://x.com/i/article/article-1"
    )


def test_cmd_ingest_inbox_prints_article_link_candidates(tmp_path, monkeypatch, capsys):
    result = InboxIngestionResult(
        files_seen=1,
        files_succeeded=1,
        files_failed=0,
        log_path=str(tmp_path / "log.json"),
        results=[
            InboxFileResult(
                source_path="inbox/tweets/tweets.json",
                destination_path="data/processed/tweets/tweets.json",
                status="processed:tweet",
                documents_seen=1,
                documents_inserted=1,
                article_link_candidates=[article_candidate()],
            )
        ],
    )

    monkeypatch.setattr(cli, "connect", lambda: nullcontext(object()))
    monkeypatch.setattr(cli, "ingest_inbox", lambda _conn, _base_dir: result)

    assert (
        cli.cmd_ingest_inbox(
            Namespace(
                base_dir=str(tmp_path),
                skip_migrate=True,
                json=False,
                hide_article_candidates=False,
            )
        )
        == 0
    )

    output = capsys.readouterr().out
    assert "X Article links to review:" in output
    assert "https://x.com/i/article/article-1" in output
    assert output.rfind("X Article links to review:") > output.rfind("processed:tweet")


def test_cmd_article_candidates_from_log_prints_bottom_section(tmp_path, capsys):
    log = tmp_path / "ingest.json"
    log.write_text(
        json.dumps(
            {
                "results": [
                    {
                        "status": "processed:tweet",
                        "article_link_candidates": [article_candidate()],
                    }
                ]
            }
        ),
        encoding="utf-8",
    )

    assert cli.cmd_article_candidates_from_log(Namespace(log=str(log), json=False)) == 0

    output = capsys.readouterr().out
    assert "X Article links to review:" in output
    assert "https://x.com/i/article/article-1" in output


def test_query_command_blocks_when_migrations_are_pending(monkeypatch, capsys):
    called = False

    def fake_search(_args):
        nonlocal called
        called = True
        return 0

    def fake_guard():
        raise cli.PendingMigrationsError(["007_chunk_translations.sql"])

    monkeypatch.setattr(cli, "cmd_search", fake_search)
    monkeypatch.setattr(cli, "ensure_query_schema_current", fake_guard)

    assert cli.main(["search", "AI optical"]) == 1

    assert called is False
    output = capsys.readouterr()
    assert "research-memory migrate" in output.err
    assert "007_chunk_translations.sql" in output.err


def test_query_command_prints_migration_hint_on_undefined_table(monkeypatch, capsys):
    def fake_ticker(_args):
        raise UndefinedTable("relation chunk_translations does not exist")

    monkeypatch.setattr(cli, "cmd_ticker", fake_ticker)
    monkeypatch.setattr(cli, "ensure_query_schema_current", lambda: None)

    assert cli.main(["ticker", "COHR"]) == 1

    output = capsys.readouterr()
    assert "research-memory migrate" in output.err
    assert "chunk_translations" in output.err


def test_configure_standard_streams_allows_utf8_query_output(monkeypatch):
    stdout_buffer = io.BytesIO()
    stderr_buffer = io.BytesIO()
    stdout = io.TextIOWrapper(stdout_buffer, encoding="cp1252", errors="strict")
    stderr = io.TextIOWrapper(stderr_buffer, encoding="cp1252", errors="strict")

    monkeypatch.setattr(cli.sys, "stdout", stdout)
    monkeypatch.setattr(cli.sys, "stderr", stderr)

    cli.configure_standard_streams()
    cli.print_results(
        [
            {
                "source": "tweet",
                "posted_at": "2026-06-02T12:00:00+00:00",
                "reason_returned": "ticker_mention",
                "directness": "direct_ticker",
                "snippet": "MRVL 雪",
            }
        ]
    )

    stdout.flush()
    assert "MRVL 雪" in stdout_buffer.getvalue().decode("utf-8")
