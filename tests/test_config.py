from __future__ import annotations

from pathlib import Path

from amte.config import Settings, _bool_env, _float_env, _load_dotenv


def test_load_dotenv_reads_values_and_never_overrides_environment(tmp_path: Path, monkeypatch):
    env_file = tmp_path / ".env"
    env_file.write_text(
        "# comment line\n"
        "\n"
        "AMTE_TEST_A=from-file\n"
        "AMTE_TEST_B=\"quoted value\"\n"
        "AMTE_TEST_C='single quoted'\n"
        "not a valid line\n",
        encoding="utf-8",
    )
    monkeypatch.delenv("AMTE_TEST_A", raising=False)
    monkeypatch.delenv("AMTE_TEST_B", raising=False)
    monkeypatch.delenv("AMTE_TEST_C", raising=False)
    monkeypatch.setenv("AMTE_TEST_A", "from-env")
    _load_dotenv(env_file)
    import os

    assert os.environ["AMTE_TEST_A"] == "from-env"
    assert os.environ["AMTE_TEST_B"] == "quoted value"
    assert os.environ["AMTE_TEST_C"] == "single quoted"
    _load_dotenv(tmp_path / "missing.env")  # no-op


def test_float_env_falls_back_on_invalid_values(monkeypatch):
    monkeypatch.setenv("AMTE_TEST_FLOAT", "not-a-number")
    assert _float_env("AMTE_TEST_FLOAT", 2.5) == 2.5
    # Non-finite values parse as floats but must not reach timeouts or budgets.
    for non_finite in ("nan", "NaN", "inf", "-inf"):
        monkeypatch.setenv("AMTE_TEST_FLOAT", non_finite)
        assert _float_env("AMTE_TEST_FLOAT", 2.5) == 2.5
    monkeypatch.setenv("AMTE_TEST_FLOAT", "3.25")
    assert _float_env("AMTE_TEST_FLOAT", 2.5) == 3.25


def test_settings_from_env_uses_environment_overrides(tmp_path: Path, monkeypatch):
    db = tmp_path / "custom.db"
    monkeypatch.setenv("AMTE_DB_PATH", str(db))
    monkeypatch.setenv("AMTE_FRONTEND_DIR", str(tmp_path / "ui"))
    monkeypatch.setenv("AMTE_LLM_BASE_URL", "https://llm.example/v1")
    monkeypatch.setenv("AMTE_LLM_API_KEY", "key")
    monkeypatch.setenv("AMTE_LLM_MODEL", "model")
    monkeypatch.setenv("AMTE_LLM_TIMEOUT", "12.5")
    monkeypatch.setenv("AMTE_CODE_TIMEOUT", "2.5")
    settings = Settings.from_env(load_dotenv=False)
    assert settings.db_path == db
    assert settings.frontend_dir == tmp_path / "ui"
    assert settings.llm_configured is True
    assert settings.llm_timeout == 12.5
    assert settings.code_timeout_seconds == 2.5


def test_bool_env_and_expose_docs_default_off(monkeypatch):
    monkeypatch.delenv("AMTE_EXPOSE_DOCS", raising=False)
    assert _bool_env("AMTE_EXPOSE_DOCS") is False
    monkeypatch.setenv("AMTE_EXPOSE_DOCS", "1")
    assert _bool_env("AMTE_EXPOSE_DOCS") is True
    monkeypatch.setenv("AMTE_EXPOSE_DOCS", "no")
    assert _bool_env("AMTE_EXPOSE_DOCS", True) is False
    monkeypatch.setenv("AMTE_EXPOSE_DOCS", "")
    assert _bool_env("AMTE_EXPOSE_DOCS", True) is True


def test_llm_configured_requires_all_three_values(tmp_path: Path):
    partial = Settings(db_path=tmp_path / "x.db", frontend_dir=tmp_path, llm_base_url="https://x")
    assert partial.llm_configured is False


def test_default_paths_use_cwd_database_and_packaged_frontend(tmp_path: Path, monkeypatch):
    for key in ("AMTE_DB_PATH", "AMTE_FRONTEND_DIR"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.chdir(tmp_path)
    settings = Settings.from_env(load_dotenv=False)
    assert settings.db_path == tmp_path / "data" / "amte.db"
    assert (settings.frontend_dir / "index.html").is_file()
    assert (settings.frontend_dir / "app.js").is_file()
