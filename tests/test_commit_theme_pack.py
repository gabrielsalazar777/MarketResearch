import importlib.util
from pathlib import Path

import pytest


def load_module():
    script_path = Path(__file__).resolve().parents[1] / "scripts" / "commit_theme_pack.py"
    spec = importlib.util.spec_from_file_location("commit_theme_pack", script_path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_theme_pack_repo_path_accepts_shared_theme_json(tmp_path: Path):
    module = load_module()
    repo_dir = tmp_path
    base_dir = repo_dir / "research-memory"
    pack = base_dir / "shared" / "themes" / "theme-pack.json"
    pack.parent.mkdir(parents=True)
    pack.write_text("{}", encoding="utf-8")

    repo_path = module.theme_pack_repo_path(
        base_dir,
        repo_dir,
        Path("shared/themes/theme-pack.json"),
    )

    assert repo_path == Path("shared/themes/theme-pack.json")


def test_theme_pack_repo_path_rejects_non_theme_path(tmp_path: Path):
    module = load_module()
    repo_dir = tmp_path
    base_dir = repo_dir / "research-memory"
    outside = base_dir / "README.md"
    outside.parent.mkdir(parents=True)
    outside.write_text("hello", encoding="utf-8")

    with pytest.raises(ValueError, match="non-theme-pack path"):
        module.theme_pack_repo_path(base_dir, repo_dir, Path("README.md"))


def test_theme_pack_repo_path_rejects_other_shared_theme_json(tmp_path: Path):
    module = load_module()
    repo_dir = tmp_path
    base_dir = repo_dir / "research-memory"
    pack = base_dir / "shared" / "themes" / "other-pack.json"
    pack.parent.mkdir(parents=True)
    pack.write_text("{}", encoding="utf-8")

    with pytest.raises(ValueError, match="non-theme-pack path"):
        module.theme_pack_repo_path(base_dir, repo_dir, Path("shared/themes/other-pack.json"))


def test_default_commit_message_mentions_theme_pack():
    module = load_module()

    assert "Share research theme pack" in module.default_commit_message()
