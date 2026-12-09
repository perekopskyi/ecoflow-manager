"""Dashboard assembly, caching and alert persistence with a fake Telegram bot."""

import asyncio
from types import SimpleNamespace

import bot
import deye_dashboard as dd
from devices import DeyeProvider, EcoflowProvider
from test_chats import use_temp_files
from test_deye import sample_points, snapshot


class FakeBot:
    def __init__(self):
        self.sent = []
        self.edited = []
        self.next_id = 100

    async def send_message(self, chat_id, text, reply_markup=None):
        self.next_id += 1
        self.sent.append((chat_id, text))
        return SimpleNamespace(message_id=self.next_id)

    async def edit_message_text(self, text, chat_id, message_id, reply_markup=None):
        self.edited.append((chat_id, message_id, text))

    async def delete_message(self, chat_id, message_id):
        return True


class ScriptedDeye(DeyeProvider):
    """DeyeProvider whose fetch returns queued snapshots."""

    def __init__(self, snapshots, poll_seconds=0):
        super().__init__(limits=dd.DeyeLimits(cooldown_seconds=0), poll_seconds=poll_seconds)
        self.queue = list(snapshots)
        self.fetches = 0

    def fetch(self, device):
        self.fetches += 1
        return self.queue.pop(0) if len(self.queue) > 1 else self.queue[0]


class StaticEcoflow(EcoflowProvider):
    def fetch(self, device):
        from dashboard import snapshot_from_quota

        return snapshot_from_quota({"pd.soc": 50}, {"online": 1, "productName": "DELTA Pro"})


def make_app(providers):
    data = {"providers": providers, "cache": {}, "alerts": {}, "last_text": {}, "lock": asyncio.Lock()}
    return SimpleNamespace(bot_data=data)


def deye_record():
    return bot.deye_user_device("app", "secret", "e", "hash", "2609075329", station_id=5, name="Deye Дім")


def test_dashboard_has_a_section_per_device():
    use_temp_files()
    bot.add_device(1, bot.ecoflow_user_device("a", "s", "SN1"))
    bot.add_device(1, deye_record())
    app = make_app({"ecoflow": StaticEcoflow(), "deye": ScriptedDeye([snapshot()])})
    fake = FakeBot()
    asyncio.run(bot.refresh(app, fake))
    assert len(fake.sent) == 1
    text = fake.sent[0][1]
    assert "🔋 DELTA Pro" in text
    assert "⚡ Deye Дім" in text
    assert bot.load_chats()["1"]["message_id"] == 101


def test_alerts_once_per_fetch_and_dashboard_not_reedited_from_cache():
    use_temp_files()
    bot.add_device(1, deye_record())
    deye = ScriptedDeye([snapshot(), snapshot(sample_points(GridVoltageL1L2="0"))], poll_seconds=0)
    app = make_app({"deye": deye})
    fake = FakeBot()
    asyncio.run(bot.refresh(app, fake))
    asyncio.run(bot.refresh(app, fake))
    assert ("1", "🕯 Світло вийшло з чату!") in [(str(chat), text) for chat, text in fake.sent]

    deye.poll_seconds = 3600  # next refresh uses the cache
    asyncio.run(bot.refresh(app, fake))
    edits_before = len(fake.edited)
    sent_before = len(fake.sent)
    asyncio.run(bot.refresh(app, fake))
    assert deye.fetches == 3
    assert len(fake.edited) == edits_before
    assert len(fake.sent) == sent_before


def test_fetch_errors_back_off():
    use_temp_files()
    bot.add_device(1, deye_record())
    failed = dd.snapshot_from_data("2609075329", name="Deye", error="HTTP 503")
    deye = ScriptedDeye([failed], poll_seconds=120)
    app = make_app({"deye": deye})
    asyncio.run(bot.refresh(app, FakeBot()))
    entry = app.bot_data["cache"]["deye:2609075329"]
    first_delay = entry["next_at"] - entry["fetched_at"]
    entry["next_at"] = 0
    asyncio.run(bot.refresh(app, FakeBot()))
    entry = app.bot_data["cache"]["deye:2609075329"]
    assert entry["failures"] == 2
    assert entry["last_error"] == "HTTP 503"
    assert first_delay == 120
    assert entry["next_at"] - entry["fetched_at"] == 240


def test_alert_state_survives_restart():
    use_temp_files()
    bot.add_device(1, deye_record())
    deye = ScriptedDeye([snapshot()])
    app = make_app({"deye": deye})
    asyncio.run(bot.refresh(app, FakeBot()))
    assert bot.ALERTS_FILE.exists()

    restarted = ScriptedDeye([snapshot(sample_points(GridVoltageL1L2="0"))])
    providers = {"deye": restarted}
    app2 = make_app(providers)
    app2.bot_data["alerts"] = bot.load_alert_entries(providers)
    fake = FakeBot()
    asyncio.run(bot.refresh(app2, fake))
    texts = [text for _chat, text in fake.sent]
    assert "🕯 Світло вийшло з чату!" in texts


def test_stopped_chat_drops_alert_state():
    use_temp_files()
    bot.add_device(1, deye_record())
    app = make_app({"deye": ScriptedDeye([snapshot()])})
    fake = FakeBot()
    asyncio.run(bot.refresh(app, fake))
    assert app.bot_data["alerts"]
    assert asyncio.run(bot.stop_dashboard(app, fake, 1))
    assert app.bot_data["alerts"] == {}
    assert "1" not in bot.load_chats()


class FakeChat:
    def __init__(self, chat_id=7, chat_type="private"):
        self.id = chat_id
        self.type = chat_type
        self.sent = []

    async def send_message(self, text, reply_markup=None):
        self.sent.append(text)
        return SimpleNamespace(message_id=len(self.sent))


def text_update(chat, text, message_id=50):
    message = SimpleNamespace(text=text, chat=chat, chat_id=chat.id, message_id=message_id)
    return SimpleNamespace(message=message, effective_chat=chat)


def test_deye_onboarding_hashes_password_and_saves_single_inverter(monkeypatch):
    use_temp_files()
    from deye_client import hash_password
    from deye_schemas import Device, Station

    class FakeClient:
        def __init__(self, app_id, app_secret, email, password_sha256, base_url=None):
            assert password_sha256 == hash_password("pw")

        def list_devices(self):
            return [
                (Station(id=5, name="Дім"), Device(deviceSn="2609075329", deviceType="INVERTER")),
                (Station(id=5, name="Дім"), Device(deviceSn="1579057641", deviceType="COLLECTOR")),
            ]

    monkeypatch.setattr(bot, "DeyeClient", FakeClient)
    chat = FakeChat()
    fake_bot = FakeBot()
    app = make_app({"deye": ScriptedDeye([snapshot()])})
    context = SimpleNamespace(user_data={}, bot=fake_bot, application=app)

    assert asyncio.run(bot.receive_deye_app_id(text_update(chat, "app"), context)) == bot.DEYE_SECRET
    assert asyncio.run(bot.receive_deye_secret(text_update(chat, "secret"), context)) == bot.DEYE_EMAIL
    assert asyncio.run(bot.receive_deye_email(text_update(chat, "me@example.com"), context)) == bot.DEYE_PASSWORD
    state = asyncio.run(bot.receive_deye_password(text_update(chat, "pw"), context))

    assert state == bot.TYPE
    device = bot.load_chats()["7"]["devices"][0]
    assert device == bot.deye_user_device(
        "app", "secret", "me@example.com", hash_password("pw"), "2609075329", station_id=5, name="Deye Дім"
    )
    assert "pw" not in bot.CHATS_FILE.read_text(encoding="utf-8").replace(hash_password("pw"), "")
    assert context.user_data == {}
    assert "Підключено Deye Дім." in chat.sent
    assert chat.sent[-1] == "Додати ще прилад?"
    assert any("⚡ Deye Дім" in text for _chat, text in fake_bot.sent)
