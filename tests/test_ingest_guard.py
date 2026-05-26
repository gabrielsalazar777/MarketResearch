import importlib.util
from pathlib import Path


def load_guard_module():
    script_path = Path(__file__).resolve().parents[1] / "scripts" / "verify_inbox_ingest.py"
    spec = importlib.util.spec_from_file_location("verify_inbox_ingest", script_path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_preflight_blocks_document_count_drop(tmp_path: Path, capsys):
    guard = load_guard_module()
    state_path = tmp_path / "db-guard-state.json"
    guard.write_state(state_path, 500)

    result = guard.preflight(124, state_path)

    assert result == 1
    assert "document count dropped from 500 to 124" in capsys.readouterr().err


def test_verify_fails_when_log_insertions_do_not_reach_docker_db(tmp_path: Path, capsys):
    guard = load_guard_module()
    log_path = tmp_path / "ingest-log.json"
    log_path.write_text(
        '{"results": [{"documents_inserted": 124}, {"documents_inserted": 10}]}',
        encoding="utf-8",
    )

    result = guard.verify(1000, 1000, log_path, tmp_path / "state.json")

    assert result == 1
    assert "134 inserted documents" in capsys.readouterr().err


def test_verify_updates_guard_state_after_confirmed_insertions(tmp_path: Path):
    guard = load_guard_module()
    state_path = tmp_path / "state.json"
    log_path = tmp_path / "ingest-log.json"
    log_path.write_text('{"results": [{"documents_inserted": 25}]}', encoding="utf-8")

    result = guard.verify(100, 130, log_path, state_path)

    assert result == 0
    assert guard.read_state(state_path) == {"documents": 130}
