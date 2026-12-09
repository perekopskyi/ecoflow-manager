"""Subscription storage. No network and no real keys."""

import json
import os
import stat
import tempfile
from pathlib import Path

import bot


def use_temp_files():
    folder = Path(tempfile.mkdtemp())
    bot.CHATS_FILE = folder / "chats.json"
    bot.ALERTS_FILE = folder / "alerts.json"
    bot.HEARTBEAT_FILE = folder / "heartbeat"
    bot.CHAT_FILE = folder / "legacy_chat"
    bot.MESSAGE_FILE = folder / "legacy_message"
    os.environ.pop("TELEGRAM_CHAT_ID", None)
    return folder


def deye_device(sn="2609075329"):
    return bot.deye_user_device("app", "secret", "me@example.com", "hash", sn, station_id=5, name="Deye Дім")


def test_legacy_chat_is_env_ecoflow_without_keys(monkeypatch):
    folder = use_temp_files()
    monkeypatch.setenv("ECOFLOW_ACCESS_KEY", "a")
    monkeypatch.setenv("ECOFLOW_SECRET_KEY", "s")
    for name in ("DEYE_APP_ID", "DEYE_APP_SECRET", "DEYE_EMAIL", "DEYE_PASSWORD", "DEYE_SN"):
        monkeypatch.delenv(name, raising=False)
    (folder / "legacy_chat").write_text("42", encoding="utf-8")
    (folder / "legacy_message").write_text("7", encoding="utf-8")
    record = bot.load_chats()["42"]
    assert record == {"message_id": 7, "devices": [{"type": "ecoflow", "source": "env"}]}
    assert bot.subscribe_env(-5)
    assert bot.load_chats()["42"]["message_id"] == 7
    assert bot.load_chats()["-5"]["devices"] == [{"type": "ecoflow", "source": "env"}]


def test_group_gets_every_env_device(monkeypatch):
    use_temp_files()
    for name, value in {
        "ECOFLOW_ACCESS_KEY": "a",
        "ECOFLOW_SECRET_KEY": "s",
        "DEYE_APP_ID": "id",
        "DEYE_APP_SECRET": "secret",
        "DEYE_EMAIL": "e",
        "DEYE_PASSWORD": "p",
        "DEYE_SN": "2609075329",
    }.items():
        monkeypatch.setenv(name, value)
    assert bot.subscribe_env(-9)
    types = [device["type"] for device in bot.load_chats()["-9"]["devices"]]
    assert types == ["ecoflow", "deye"]


def test_group_without_env_devices_is_not_subscribed(monkeypatch):
    use_temp_files()
    for name in ("ECOFLOW_ACCESS_KEY", "ECOFLOW_SECRET_KEY", "DEYE_APP_ID"):
        monkeypatch.delenv(name, raising=False)
    assert not bot.subscribe_env(-10)
    assert "-10" not in bot.load_chats()


def test_user_devices_are_stored_and_stop_removes_them():
    use_temp_files()
    bot.add_device(222, bot.ecoflow_user_device("access-key", "secret-key", "SN1"))
    bot.add_device(222, deye_device())
    saved = bot.load_chats()["222"]
    assert [device["type"] for device in saved["devices"]] == ["ecoflow", "deye"]
    assert saved["devices"][0]["access_key"] == "access-key"
    assert saved["devices"][1]["password_sha256"] == "hash"
    assert "password" not in saved["devices"][1]
    mode = stat.S_IMODE(bot.CHATS_FILE.stat().st_mode)
    assert mode == 0o600
    bot.forget_chat(222)
    assert "222" not in bot.load_chats()


def test_same_device_is_replaced_not_duplicated():
    use_temp_files()
    bot.add_device(1, deye_device())
    bot.add_device(1, deye_device())
    bot.add_device(1, deye_device("OTHER"))
    assert [device["sn"] for device in bot.load_chats()["1"]["devices"]] == ["2609075329", "OTHER"]


def test_remove_device_by_index():
    use_temp_files()
    bot.add_device(1, bot.ecoflow_user_device("a", "s", "SN1"))
    bot.add_device(1, deye_device())
    removed = bot.remove_device(1, 0)
    assert removed["type"] == "ecoflow"
    assert [device["type"] for device in bot.load_chats()["1"]["devices"]] == ["deye"]
    assert bot.remove_device(1, 5) is None


def test_old_formats_are_migrated():
    use_temp_files()
    old = {
        "7": 3,
        "8": {"source": "env", "message_id": 4},
        "9": {"source": "user", "message_id": None, "access_key": "a", "secret_key": "s", "sn": "SN"},
    }
    bot.CHATS_FILE.write_text(json.dumps(old), encoding="utf-8")
    chats = bot.load_chats()
    assert chats["7"] == {"message_id": 3, "devices": [{"type": "ecoflow", "source": "env"}]}
    assert chats["8"] == {"message_id": 4, "devices": [{"type": "ecoflow", "source": "env"}]}
    assert chats["9"]["devices"] == [bot.ecoflow_user_device("a", "s", "SN")]
    assert json.loads(bot.CHATS_FILE.read_text(encoding="utf-8")) == chats


def test_configure_paths_copies_legacy_chats_once(monkeypatch, tmp_path):
    legacy = tmp_path / "legacy.json"
    legacy.write_text('{"1": 2}', encoding="utf-8")
    monkeypatch.setattr(bot, "LEGACY_CHATS_FILE", legacy)
    bot.configure_paths(tmp_path / "data")
    assert bot.CHATS_FILE == tmp_path / "data" / ".telegram_chats.json"
    assert bot.CHATS_FILE.read_text(encoding="utf-8") == '{"1": 2}'
    legacy.write_text('{"3": 4}', encoding="utf-8")
    bot.configure_paths(tmp_path / "data")
    assert bot.CHATS_FILE.read_text(encoding="utf-8") == '{"1": 2}'
