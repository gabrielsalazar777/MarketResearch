import os

from research_memory.config import load_dotenv_file


def test_load_dotenv_file_preserves_existing_environment(tmp_path, monkeypatch):
    path = tmp_path / ".env"
    path.write_text("OPENAI_KEY=from-file\nOTHER=value\n", encoding="utf-8")
    monkeypatch.setenv("OPENAI_KEY", "from-env")

    load_dotenv_file(path)

    assert os.environ["OPENAI_KEY"] == "from-env"
    assert os.environ["OTHER"] == "value"
