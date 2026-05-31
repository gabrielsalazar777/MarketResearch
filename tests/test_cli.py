import json
from argparse import Namespace
from contextlib import nullcontext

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
