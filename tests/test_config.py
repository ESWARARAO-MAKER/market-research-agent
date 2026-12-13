from __future__ import annotations

from mra.config import load_env_file, parse_env_file


def test_env_file_lines_are_read_and_empty_values_are_skipped():
    text = """
# a comment
ANTHROPIC_API_KEY=
MRA_MODEL = claude-opus-5-5
export MRA_EFFORT="high"
QUOTED='single'
not a setting
"""
    assert parse_env_file(text) == {
        "MRA_MODEL": "claude-opus-5-5",
        "MRA_EFFORT": "high",
        "QUOTED": "single",
    }


def test_loading_fills_missing_variables_but_never_overrides_set_ones(tmp_path, monkeypatch):
    env_file = tmp_path / ".env"
    env_file.write_text("MRA_TEST_A=from-file\nMRA_TEST_B=from-file\n")
    monkeypatch.delenv("MRA_TEST_A", raising=False)
    monkeypatch.setenv("MRA_TEST_B", "from-shell")

    assert load_env_file(env_file) == env_file

    import os

    assert os.environ["MRA_TEST_A"] == "from-file"
    assert os.environ["MRA_TEST_B"] == "from-shell"
    monkeypatch.delenv("MRA_TEST_A")


def test_a_missing_env_file_is_not_an_error(tmp_path):
    assert load_env_file(tmp_path / "nope.env") is None
