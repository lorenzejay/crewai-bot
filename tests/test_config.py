import json
import subprocess
import sys

import pytest

from bot.core import config


def test_defaults_to_dev_with_private_data_dir():
    assert config.ENV == "dev"
    assert not config.IS_PROD
    assert config.DATA_DIR != config.ROOT  # never writes into the tracked templates


def test_dev_overlay_turns_off_schedules_and_real_texts():
    cfg = config.load_config(config.ROOT / "config" / "bot.json")
    assert cfg.heartbeat["enabled"] is False
    assert cfg.heartbeat["at"] == ["08:30"]  # untouched keys survive the merge
    assert cfg.triggers["enabled"] is False
    assert cfg.dream["enabled"] is False
    assert cfg.imessage["dry_run"] is True


def test_overlay_merges_deeply(tmp_path):
    (tmp_path / "bot.json").write_text(json.dumps({"a": {"x": 1, "y": 2}, "b": 1}))
    (tmp_path / "bot.dev.json").write_text(json.dumps({"a": {"y": 3}}))
    cfg = config.load_config(tmp_path / "bot.json")
    assert cfg.raw == {"a": {"x": 1, "y": 3}, "b": 1}
    config.load_config(config.ROOT / "config" / "bot.json")  # restore for other tests


def test_prod_box_cannot_start_as_dev(monkeypatch):
    monkeypatch.setenv("SSM_PARAMETER_PREFIX", "/crewai-bot/")
    with pytest.raises(SystemExit):
        config.check_environment()


def test_unknown_env_is_rejected():
    result = subprocess.run(  # noqa: PLW1510 - the exit code is what we test
        [sys.executable, "-c", "import bot.core.config"],
        env={"CREWAI_BOT_ENV": "staging", "PATH": ""},
        capture_output=True,
        text=True,
    )
    assert result.returncode != 0
    assert "CREWAI_BOT_ENV" in result.stderr


def test_dev_imessage_is_dry_run_unless_asked_for(monkeypatch):
    cfg = config.load_config(config.ROOT / "config" / "bot.json")
    assert cfg.imessage["dry_run"] is True
    assert cfg.imessage["reply_prefix"] == "[dev] "
    monkeypatch.setenv("KEIKI_API_KEY", "sk_live_test")
    monkeypatch.setenv("CREWAI_BOT_IMESSAGE_LIVE", "1")
    assert cfg.imessage["dry_run"] is False
    assert cfg.imessage["enabled"] is True
    monkeypatch.delenv("KEIKI_API_KEY")
    assert cfg.imessage["enabled"] is False
