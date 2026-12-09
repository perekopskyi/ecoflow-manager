"""Telegram dashboards for EcoFlow and Deye devices.

Each chat keeps one live dashboard message with a section per device.
Group chats use the devices configured in .env. A private chat picks a
device type (EcoFlow or Deye), sends its own keys, picks a device, and can
add more devices to the same dashboard.
"""

import asyncio
import logging
import os
import shutil
import sys
import time
import warnings
from datetime import datetime
from pathlib import Path

from telegram import BotCommand, InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ChatMemberStatus, ChatType
from telegram.error import BadRequest, Forbidden
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    ChatMemberHandler,
    CommandHandler,
    ContextTypes,
    ConversationHandler,
    MessageHandler,
    TypeHandler,
    filters,
)
from telegram.warnings import PTBUserWarning

import alert_state
import texts as t
from dashboard import local_timezone
from deye_client import DeyeClient, DeyeError, hash_password
from devices import build_providers
from ecoflow_client import EcoflowClient, EcoflowError, load_env

LEGACY_CHATS_FILE = Path(".telegram_chats.json")
CHAT_FILE = Path(".telegram_chat_id")
MESSAGE_FILE = Path(".dashboard_message_id")
CHATS_FILE = Path(".telegram_chats.json")
ALERTS_FILE = Path(".alert_state.json")
HEARTBEAT_FILE = Path("heartbeat")
GROUP_TYPES = {ChatType.GROUP, ChatType.SUPERGROUP}
(
    TYPE,
    ACCESS,
    SECRET,
    STATION,
    DEYE_APP,
    DEYE_SECRET,
    DEYE_EMAIL,
    DEYE_PASSWORD,
    DEYE_DEVICE,
) = range(9)
MAX_BACKOFF_SECONDS = 900
MANUAL_REFRESH_SECONDS = 30
CONVERSATION_TIMEOUT_SECONDS = 900
PENDING_KEYS = ("access_key", "secret_key", "stations", "deye")

log = logging.getLogger("bot")


def configure_paths(data_dir):
    """Keep state files in DATA_DIR. Copy an old chats file from the app folder once."""
    global CHATS_FILE, ALERTS_FILE, HEARTBEAT_FILE
    folder = Path(data_dir)
    folder.mkdir(parents=True, exist_ok=True)
    CHATS_FILE = folder / ".telegram_chats.json"
    ALERTS_FILE = folder / ".alert_state.json"
    HEARTBEAT_FILE = folder / "heartbeat"
    if (
        not CHATS_FILE.exists()
        and LEGACY_CHATS_FILE.exists()
        and LEGACY_CHATS_FILE.resolve() != CHATS_FILE.resolve()
    ):
        shutil.copy2(LEGACY_CHATS_FILE, CHATS_FILE)


# -- subscriptions -------------------------------------------------------


def env_device(device_type):
    return {"type": device_type, "source": "env"}


def env_devices(providers=None):
    providers = providers or build_providers()
    return [env_device(kind) for kind, provider in providers.items() if provider.env_configured()]


def ecoflow_user_device(access_key, secret_key, sn):
    return {
        "type": "ecoflow",
        "source": "user",
        "access_key": access_key,
        "secret_key": secret_key,
        "sn": sn,
    }


def deye_user_device(app_id, app_secret, email, password_sha256, sn, station_id=None, name=None):
    return {
        "type": "deye",
        "source": "user",
        "app_id": app_id,
        "app_secret": app_secret,
        "email": email,
        "password_sha256": password_sha256,
        "sn": sn,
        "station_id": station_id,
        "name": name,
    }


def normalize_record(value):
    """Current format, or migrate older single-EcoFlow records."""
    if isinstance(value, dict) and isinstance(value.get("devices"), list):
        devices = [device for device in value["devices"] if isinstance(device, dict) and device.get("type")]
        return {"message_id": value.get("message_id"), "devices": devices}
    if isinstance(value, dict):
        if value.get("source") == "user":
            device = ecoflow_user_device(value.get("access_key"), value.get("secret_key"), value.get("sn"))
        else:
            device = env_device("ecoflow")
        return {"message_id": value.get("message_id"), "devices": [device]}
    return {"message_id": value, "devices": [env_device("ecoflow")]}


def load_chats():
    """chat id -> {"message_id", "devices": [...]}. Older formats are migrated."""
    if CHATS_FILE.exists():
        stored = alert_state.read_json(CHATS_FILE, {})
        chats = {str(chat_id): normalize_record(value) for chat_id, value in stored.items()}
        if any(not isinstance(value, dict) or "devices" not in value for value in stored.values()):
            save_chats(chats)
        return chats

    chats = {}
    legacy_id = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if not legacy_id and CHAT_FILE.exists():
        legacy_id = CHAT_FILE.read_text(encoding="utf-8").strip()
    if legacy_id:
        message_id = None
        if MESSAGE_FILE.exists() and MESSAGE_FILE.read_text(encoding="utf-8").strip():
            message_id = int(MESSAGE_FILE.read_text(encoding="utf-8").strip())
        chats[str(int(legacy_id))] = normalize_record(message_id)
        save_chats(chats)
    return chats


def save_chats(chats):
    alert_state.write_json(CHATS_FILE, chats, private=True)


def chat_record(chat_id):
    return load_chats().get(str(chat_id))


def is_subscribed(chat_id):
    record = chat_record(chat_id)
    return record is not None and bool(record["devices"])


def subscribe_env(chat_id, providers=None):
    """Subscribe a group to the .env devices. False when .env has none."""
    chats = load_chats()
    key = str(chat_id)
    if key in chats and chats[key]["devices"]:
        return True
    devices = env_devices(providers)
    if not devices:
        return False
    chats[key] = {"message_id": chats.get(key, {}).get("message_id"), "devices": devices}
    save_chats(chats)
    return True


def _same_device(left, right):
    return left.get("type") == right.get("type") and left.get("sn") == right.get("sn")


def add_device(chat_id, device):
    """Add a device to a chat, replacing one of the same type and SN."""
    chats = load_chats()
    record = chats.setdefault(str(chat_id), {"message_id": None, "devices": []})
    record["devices"] = [item for item in record["devices"] if not _same_device(item, device)]
    record["devices"].append(device)
    save_chats(chats)


def remove_device(chat_id, index):
    chats = load_chats()
    record = chats.get(str(chat_id))
    if record is None or not 0 <= index < len(record["devices"]):
        return None
    removed = record["devices"].pop(index)
    save_chats(chats)
    return removed


def forget_chat(chat_id):
    chats = load_chats()
    if str(chat_id) not in chats:
        return
    chats.pop(str(chat_id))
    save_chats(chats)


def set_message_id(chat_id, message_id):
    chats = load_chats()
    record = chats.get(str(chat_id))
    if record is None:
        return
    record["message_id"] = message_id
    save_chats(chats)


# -- alert state persistence ----------------------------------------------


def load_alert_entries(providers):
    entries = {}
    for key, value in alert_state.load(ALERTS_FILE).items():
        provider = providers.get((value or {}).get("type"))
        if provider is None:
            continue
        entries[key] = {"type": provider.type, "state": provider.state_from_dict(value.get("state")), "seq": 0}
    return entries


def save_alert_entries(application):
    providers = application.bot_data["providers"]
    data = {}
    for key, entry in application.bot_data["alerts"].items():
        provider = providers.get(entry["type"])
        if provider is not None:
            data[key] = {"type": entry["type"], "state": provider.state_to_dict(entry["state"])}
    try:
        alert_state.save(ALERTS_FILE, data)
    except OSError as exc:
        log.warning("Cannot save alert state: %s", exc)


def drop_chat_state(application, chat_id, device_key=None):
    prefix = f"{chat_id}|"
    alerts = application.bot_data["alerts"]
    for key in list(alerts):
        if key.startswith(prefix) and (device_key is None or key == prefix + device_key):
            alerts.pop(key)
    application.bot_data["last_text"].pop(str(chat_id), None)


# -- telegram helpers -----------------------------------------------------


def keyboard():
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton(t.BTN_REFRESH, callback_data="refresh"),
                InlineKeyboardButton(t.BTN_RESTART, callback_data="restart"),
            ],
            [
                InlineKeyboardButton(t.BTN_ADD, callback_data="add"),
                InlineKeyboardButton(t.BTN_STOP, callback_data="stop"),
            ],
        ]
    )


def type_keyboard(done=False):
    rows = [
        [
            InlineKeyboardButton(t.BTN_ECOFLOW, callback_data="type:ecoflow"),
            InlineKeyboardButton(t.BTN_DEYE, callback_data="type:deye"),
        ]
    ]
    if done:
        rows.append([InlineKeyboardButton(t.BTN_DONE, callback_data="type:done")])
    return InlineKeyboardMarkup(rows)


async def delete_quietly(bot, chat_id, message_id):
    try:
        await bot.delete_message(chat_id=chat_id, message_id=message_id)
    except (BadRequest, Forbidden):
        return


async def upsert_dashboard(bot, chat_id, text):
    record = chat_record(chat_id)
    message_id = None if record is None else record.get("message_id")
    if message_id is not None:
        try:
            await bot.edit_message_text(
                text,
                chat_id=chat_id,
                message_id=message_id,
                reply_markup=keyboard(),
            )
            return
        except BadRequest as exc:
            if "message is not modified" in str(exc).lower():
                return
    message = await bot.send_message(chat_id=chat_id, text=text, reply_markup=keyboard())
    set_message_id(chat_id, message.message_id)


async def drop_dashboard_message(bot, chat_id):
    record = chat_record(chat_id)
    message_id = None if record is None else record.get("message_id")
    set_message_id(chat_id, None)
    if message_id:
        await delete_quietly(bot, chat_id, message_id)


async def publish(application, bot, chat_id, text, alerts, repost_dashboard=False):
    last_text = application.bot_data["last_text"]
    try:
        if repost_dashboard:
            await drop_dashboard_message(bot, chat_id)
        for alert in alerts:
            await bot.send_message(chat_id=chat_id, text=alert)
        if repost_dashboard or last_text.get(str(chat_id)) != text:
            await upsert_dashboard(bot, chat_id, text)
            last_text[str(chat_id)] = text
    except Forbidden:
        log.warning("Bot was removed from chat %s", chat_id)
        forget_chat(chat_id)
        drop_chat_state(application, chat_id)


# -- polling --------------------------------------------------------------


async def ensure_snapshot(application, device, force=False):
    """Cached snapshot for a device. Fetches when due; backs off after errors."""
    provider = application.bot_data["providers"][device["type"]]
    key = provider.key(device)
    cache = application.bot_data["cache"]
    entry = cache.get(key)
    now = time.time()
    due = (
        entry is None
        or now >= entry["next_at"]
        or (force and now - entry["fetched_at"] >= MANUAL_REFRESH_SECONDS)
    )
    if not due:
        return entry
    snapshot = await asyncio.to_thread(provider.fetch, device)
    entry = entry or {"seq": 0, "failures": 0, "last_ok_at": None, "last_error": None}
    entry.update(snapshot=snapshot, fetched_at=now, seq=entry["seq"] + 1, type=provider.type)
    if provider.ok(snapshot):
        entry.update(failures=0, last_ok_at=now, last_error=None, next_at=now + provider.poll_seconds)
    else:
        entry["failures"] += 1
        entry["last_error"] = provider.error(snapshot)
        delay = min(
            provider.poll_seconds * 2 ** (entry["failures"] - 1),
            max(MAX_BACKOFF_SECONDS, provider.poll_seconds),
        )
        entry["next_at"] = now + delay
        log.warning("%s: fetch failed (%s in a row), next try in %.0f s", key, entry["failures"], delay)
    cache[key] = entry
    return entry


def device_entries(application, record):
    """[(provider, device, cache entry or None)] for a chat record."""
    providers = application.bot_data["providers"]
    out = []
    for device in record["devices"]:
        provider = providers.get(device.get("type"))
        if provider is None:
            continue
        out.append((provider, device, application.bot_data["cache"].get(provider.key(device))))
    return out


async def update_chat(application, bot, chat_id, repost=None, force=False):
    record = chat_record(chat_id)
    if record is None or not record["devices"]:
        return
    if repost is not None:
        _, message_id = repost
        set_message_id(chat_id, None)
        application.bot_data["last_text"].pop(str(chat_id), None)
        await delete_quietly(bot, chat_id, message_id)
        if message_id > 1:
            await delete_quietly(bot, chat_id, message_id - 1)
    alerts_map = application.bot_data["alerts"]
    sections = []
    alerts = []
    repost_dashboard = False
    for provider, device, _entry in device_entries(application, record):
        entry = await ensure_snapshot(application, device, force=force)
        snapshot = entry["snapshot"]
        alert_key = f"{chat_id}|{provider.key(device)}"
        alert_entry = alerts_map.get(alert_key) or {"type": provider.type, "state": provider.new_state(), "seq": 0}
        if alert_entry["seq"] != entry["seq"]:
            new_alerts, state = provider.transitions(alert_entry["state"], snapshot, time.time())
            repost_dashboard = repost_dashboard or provider.charge_restart(alert_entry["state"], state)
            alerts.extend(new_alerts)
            alerts_map[alert_key] = {"type": provider.type, "state": state, "seq": entry["seq"]}
        sections.append(provider.render(snapshot))
    if not sections:
        return
    await publish(application, bot, chat_id, "\n\n".join(sections), alerts, repost_dashboard=repost_dashboard)


async def refresh(application, bot, only_chat=None, repost=None, force=False):
    async with application.bot_data["lock"]:
        if only_chat is None:
            chat_ids = [int(chat_id) for chat_id in load_chats()]
        else:
            chat_ids = [only_chat]
        for chat_id in chat_ids:
            manual = repost if repost is not None and repost[0] == chat_id else None
            try:
                await update_chat(application, bot, chat_id, manual, force=force)
            except Exception:
                log.exception("Chat %s update failed", chat_id)
        save_alert_entries(application)


def write_heartbeat():
    try:
        HEARTBEAT_FILE.write_text(str(int(time.time())), encoding="utf-8")
    except OSError as exc:
        log.warning("Cannot write heartbeat: %s", exc)


async def poll_job(context: ContextTypes.DEFAULT_TYPE):
    await refresh(context.application, context.bot)
    write_heartbeat()


# -- onboarding -----------------------------------------------------------


def clear_pending_keys(context):
    for key in PENDING_KEYS:
        context.user_data.pop(key, None)


async def ask_type(chat, done=False, text=t.CHOOSE_TYPE):
    await chat.send_message(text, reply_markup=type_keyboard(done=done))
    return TYPE


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat = update.effective_chat
    if chat is None or update.message is None:
        return ConversationHandler.END
    if chat.type in GROUP_TYPES:
        if is_subscribed(chat.id):
            await update.message.reply_text(t.REFRESHING_DASHBOARD)
        elif subscribe_env(chat.id, context.application.bot_data["providers"]):
            await update.message.reply_text(t.GROUP_CONNECTED)
        else:
            await update.message.reply_text(t.GROUP_NO_DEVICES)
            return ConversationHandler.END
        await refresh(context.application, context.bot, only_chat=chat.id)
        return ConversationHandler.END
    if is_subscribed(chat.id):
        await update.message.reply_text(t.REFRESHING_DASHBOARD)
        await refresh(context.application, context.bot, only_chat=chat.id)
        return ConversationHandler.END
    clear_pending_keys(context)
    return await ask_type(chat)


async def add_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat = update.effective_chat
    if chat is None or update.message is None:
        return ConversationHandler.END
    if chat.type in GROUP_TYPES:
        await update.message.reply_text(t.GROUP_ADD_FORBIDDEN)
        return ConversationHandler.END
    clear_pending_keys(context)
    return await ask_type(chat, done=is_subscribed(chat.id))


async def add_button(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    if query is None or query.message is None:
        return ConversationHandler.END
    chat = query.message.chat
    if chat.type in GROUP_TYPES:
        await query.answer(t.GROUP_ADD_FORBIDDEN, show_alert=True)
        return ConversationHandler.END
    await query.answer()
    clear_pending_keys(context)
    return await ask_type(chat, done=is_subscribed(chat.id))


async def choose_type(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    if query is None or query.message is None or not query.data:
        return TYPE
    await query.answer()
    choice = query.data.removeprefix("type:")
    chat_id = query.message.chat_id
    if choice == "ecoflow":
        await query.edit_message_text(t.ECOFLOW_ASK_ACCESS)
        return ACCESS
    if choice == "deye":
        context.user_data["deye"] = {}
        await query.edit_message_text(t.DEYE_ASK_APP_ID)
        return DEYE_APP
    clear_pending_keys(context)
    await query.edit_message_text(t.REFRESHING_DASHBOARD)
    if is_subscribed(chat_id):
        await refresh(context.application, context.bot, only_chat=chat_id)
    return ConversationHandler.END


async def device_added(context, chat):
    clear_pending_keys(context)
    await refresh(context.application, context.bot, only_chat=chat.id)
    return await ask_type(chat, done=True, text=t.CHOOSE_MORE)


async def receive_access(update: Update, context: ContextTypes.DEFAULT_TYPE):
    message = update.message
    if message is None or not message.text:
        return ACCESS
    context.user_data["access_key"] = message.text.strip()
    await delete_quietly(context.bot, message.chat_id, message.message_id)
    await message.chat.send_message(t.ECOFLOW_ASK_SECRET)
    return SECRET


async def receive_secret(update: Update, context: ContextTypes.DEFAULT_TYPE):
    message = update.message
    if message is None or not message.text:
        return SECRET
    secret_key = message.text.strip()
    await delete_quietly(context.bot, message.chat_id, message.message_id)
    access_key = context.user_data.get("access_key", "")
    context.user_data["secret_key"] = secret_key
    await message.chat.send_message(t.ECOFLOW_LOADING)
    try:
        payload = await asyncio.to_thread(EcoflowClient(access_key, secret_key, "pending").list_devices)
    except EcoflowError as exc:
        clear_pending_keys(context)
        await message.chat.send_message(t.ecoflow_rejected(exc))
        return ACCESS
    except Exception:
        log.warning("EcoFlow device list request failed")
        clear_pending_keys(context)
        await message.chat.send_message(t.ECOFLOW_NO_NETWORK)
        return ACCESS
    devices = payload.get("data") or []
    if not devices:
        clear_pending_keys(context)
        await message.chat.send_message(t.ECOFLOW_NO_STATIONS)
        return ACCESS
    stations = {}
    buttons = []
    for device in devices:
        sn = str(device.get("sn") or "")
        if not sn:
            continue
        name = device.get("productName") or t.DEFAULT_STATION
        stations[sn] = name
        buttons.append([InlineKeyboardButton(f"{name} ({sn})", callback_data=f"sn:{sn}")])
    if not stations:
        clear_pending_keys(context)
        await message.chat.send_message(t.ECOFLOW_EMPTY_LIST)
        return ACCESS
    context.user_data["access_key"] = access_key
    context.user_data["secret_key"] = secret_key
    context.user_data["stations"] = stations
    await message.chat.send_message(t.CHOOSE_STATION, reply_markup=InlineKeyboardMarkup(buttons))
    return STATION


async def choose_station(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    if query is None or query.message is None or not query.data:
        return STATION
    sn = query.data.removeprefix("sn:")
    stations = context.user_data.get("stations") or {}
    access_key = context.user_data.get("access_key")
    secret_key = context.user_data.get("secret_key")
    if sn not in stations or not access_key or not secret_key:
        await query.answer(t.CHOICE_EXPIRED, show_alert=True)
        clear_pending_keys(context)
        return ConversationHandler.END
    add_device(query.message.chat_id, ecoflow_user_device(access_key, secret_key, sn))
    await query.answer(t.STATION_SELECTED)
    await query.edit_message_text(t.connected(stations[sn]))
    return await device_added(context, query.message.chat)


async def _deye_step(update, context, field, next_prompt, next_state, same_state):
    message = update.message
    if message is None or not message.text:
        return same_state
    context.user_data.setdefault("deye", {})[field] = message.text.strip()
    await delete_quietly(context.bot, message.chat_id, message.message_id)
    await message.chat.send_message(next_prompt)
    return next_state


async def receive_deye_app_id(update: Update, context: ContextTypes.DEFAULT_TYPE):
    return await _deye_step(update, context, "app_id", t.DEYE_ASK_SECRET, DEYE_SECRET, DEYE_APP)


async def receive_deye_secret(update: Update, context: ContextTypes.DEFAULT_TYPE):
    return await _deye_step(update, context, "app_secret", t.DEYE_ASK_EMAIL, DEYE_EMAIL, DEYE_SECRET)


async def receive_deye_email(update: Update, context: ContextTypes.DEFAULT_TYPE):
    return await _deye_step(update, context, "email", t.DEYE_ASK_PASSWORD, DEYE_PASSWORD, DEYE_EMAIL)


def deye_device_name(station, sn):
    if station is not None and station.name:
        return f"Deye {station.name}"
    return f"Deye {sn}"


async def receive_deye_password(update: Update, context: ContextTypes.DEFAULT_TYPE):
    message = update.message
    if message is None or not message.text:
        return DEYE_PASSWORD
    pending = context.user_data.setdefault("deye", {})
    pending["password_sha256"] = hash_password(message.text.strip())
    await delete_quietly(context.bot, message.chat_id, message.message_id)
    await message.chat.send_message(t.DEYE_LOADING)
    client = DeyeClient(
        pending.get("app_id", ""),
        pending.get("app_secret", ""),
        pending.get("email", ""),
        pending["password_sha256"],
        base_url=os.environ.get("DEYE_API_BASE_URL", "").strip() or None,
    )
    try:
        found = await asyncio.to_thread(client.list_devices)
    except DeyeError as exc:
        context.user_data["deye"] = {}
        await message.chat.send_message(t.deye_rejected(exc))
        return DEYE_APP
    except Exception:
        log.warning("Deye device list request failed")
        context.user_data["deye"] = {}
        await message.chat.send_message(t.DEYE_NO_NETWORK)
        return DEYE_APP
    inverters = [item for item in found if "INVERTER" in (item[1].deviceType or "").upper()] or found
    if not inverters:
        context.user_data["deye"] = {}
        await message.chat.send_message(t.DEYE_NO_DEVICES)
        return DEYE_APP
    choices = {}
    buttons = []
    for station, device in inverters:
        sn = device.deviceSn
        choices[sn] = {
            "station_id": None if station is None else station.id,
            "name": deye_device_name(station, sn),
        }
        label = " · ".join(part for part in (station.name if station else None, device.deviceType) if part)
        buttons.append([InlineKeyboardButton(f"{label or t.DEFAULT_DEVICE} ({sn})", callback_data=f"deye:{sn}")])
    pending["devices"] = choices
    if len(choices) == 1:
        return await finish_deye(context, message.chat, next(iter(choices)))
    await message.chat.send_message(t.CHOOSE_DEVICE, reply_markup=InlineKeyboardMarkup(buttons))
    return DEYE_DEVICE


async def finish_deye(context, chat, sn):
    pending = context.user_data.get("deye") or {}
    choice = (pending.get("devices") or {}).get(sn)
    required = ("app_id", "app_secret", "email", "password_sha256")
    if choice is None or not all(pending.get(key) for key in required):
        clear_pending_keys(context)
        await chat.send_message(t.CHOICE_EXPIRED)
        return ConversationHandler.END
    device = deye_user_device(
        pending["app_id"],
        pending["app_secret"],
        pending["email"],
        pending["password_sha256"],
        sn,
        station_id=choice["station_id"],
        name=choice["name"],
    )
    add_device(chat.id, device)
    await chat.send_message(t.connected(choice["name"]))
    return await device_added(context, chat)


async def choose_deye_device(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    if query is None or query.message is None or not query.data:
        return DEYE_DEVICE
    await query.answer(t.DEVICE_SELECTED)
    sn = query.data.removeprefix("deye:")
    await query.edit_message_reply_markup(reply_markup=None)
    return await finish_deye(context, query.message.chat, sn)


async def cancel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    clear_pending_keys(context)
    if update.message is not None:
        await update.message.reply_text(t.CANCELLED)
    return ConversationHandler.END


async def conversation_timeout(update: object, context: ContextTypes.DEFAULT_TYPE):
    clear_pending_keys(context)


# -- read-only commands ---------------------------------------------------


async def cached_entries(update, context):
    """Entries for this chat, fetching once if a device has no data yet."""
    chat = update.effective_chat
    if chat is None or update.message is None:
        return None
    record = chat_record(chat.id)
    if record is None or not record["devices"]:
        await update.message.reply_text(t.NO_DEVICES if record else t.START_FIRST)
        return None
    entries = device_entries(context.application, record)
    if any(entry is None for _p, _d, entry in entries):
        await refresh(context.application, context.bot, only_chat=chat.id)
        entries = device_entries(context.application, record)
    if any(entry is None for _p, _d, entry in entries):
        await update.message.reply_text(t.NO_DATA_YET)
        return None
    return entries


async def _reply_sections(update, context, method):
    entries = await cached_entries(update, context)
    if entries is None:
        return
    text = "\n\n".join(getattr(provider, method)(entry["snapshot"]) for provider, _device, entry in entries)
    await update.message.reply_text(text)


async def status_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await _reply_sections(update, context, "render")


async def battery_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await _reply_sections(update, context, "battery_text")


async def power_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await _reply_sections(update, context, "power_text")


async def grid_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await _reply_sections(update, context, "grid_text")


async def today_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    entries = await cached_entries(update, context)
    if entries is None:
        return
    sections = []
    for provider, device, entry in entries:
        if not hasattr(provider, "today_text"):
            continue
        try:
            sections.append(await asyncio.to_thread(provider.today_text, device, entry["snapshot"]))
        except Exception as exc:
            sections.append(f"{provider.name(device, entry['snapshot'])}\n{t.FETCH_FAILED}\n{exc}")
    await update.message.reply_text("\n\n".join(sections) if sections else t.TODAY_ONLY_DEYE)


async def alerts_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    entries = await cached_entries(update, context)
    if entries is None:
        return
    settings = []
    active = []
    for provider, _device, entry in entries:
        line = provider.settings_text()
        if line not in settings:
            settings.append(line)
        active.extend(provider.active_conditions(entry["snapshot"]))
    lines = [t.ALERT_SETTINGS, *[f"• {line}" for line in settings], ""]
    if active:
        lines.append(t.ACTIVE_ALERTS)
        lines.extend(f"• {line}" for line in active)
    else:
        lines.append(t.NO_ACTIVE_ALERTS)
    await update.message.reply_text("\n".join(lines))


def _clock(timestamp):
    if timestamp is None:
        return t.HEALTH_NEVER
    return datetime.fromtimestamp(timestamp, local_timezone()).strftime("%d.%m %H:%M:%S")


async def health_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat = update.effective_chat
    if chat is None or update.message is None:
        return
    application = context.application
    started_at = application.bot_data.get("started_at")
    lines = [t.HEALTH_TITLE, t.health_started(_clock(started_at))]
    record = chat_record(chat.id)
    now = time.time()
    for provider, device, entry in device_entries(application, record or {"devices": []}):
        snapshot = None if entry is None else entry["snapshot"]
        lines.append("")
        lines.append(f"{provider.name(device, snapshot)}")
        if entry is None:
            lines.append(t.NO_DATA_YET)
            continue
        lines.append(t.health_device(
            _clock(entry["last_ok_at"]),
            entry["failures"],
            max(0, int(entry["next_at"] - now)),
            provider.poll_seconds,
        ))
        if entry["last_error"]:
            lines.append(t.health_error(entry["last_error"]))
    await update.message.reply_text("\n".join(lines))


async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.message is not None:
        await update.message.reply_text(t.HELP)


def devices_markup(application, chat_id, record):
    providers = application.bot_data["providers"]
    lines = [t.DEVICES_TITLE]
    buttons = []
    for index, device in enumerate(record["devices"]):
        provider = providers.get(device.get("type"))
        if provider is None:
            continue
        entry = application.bot_data["cache"].get(provider.key(device))
        name = provider.name(device, None if entry is None else entry["snapshot"])
        lines.append(f"{index + 1}. {name} ({provider.sn(device)})")
        if device.get("source") == "user":
            buttons.append([InlineKeyboardButton(t.remove_button(index + 1, name), callback_data=f"rm:{index}")])
    buttons.append([InlineKeyboardButton(t.BTN_ADD, callback_data="add")])
    return "\n".join(lines), InlineKeyboardMarkup(buttons)


async def devices_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat = update.effective_chat
    if chat is None or update.message is None:
        return
    record = chat_record(chat.id)
    if record is None or not record["devices"]:
        await update.message.reply_text(t.NO_DEVICES)
        return
    text, markup = devices_markup(context.application, chat.id, record)
    if chat.type in GROUP_TYPES:
        await update.message.reply_text(f"{text}\n\n{t.DEVICES_ENV_NOTE}")
        return
    await update.message.reply_text(text, reply_markup=markup)


async def on_remove(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    if query is None or query.message is None or not query.data:
        return
    chat = query.message.chat
    if chat.type in GROUP_TYPES:
        await query.answer(t.DEVICES_ENV_NOTE, show_alert=True)
        return
    application = context.application
    async with application.bot_data["lock"]:
        removed = remove_device(chat.id, int(query.data.removeprefix("rm:")))
        if removed is not None:
            provider = application.bot_data["providers"].get(removed.get("type"))
            if provider is not None:
                drop_chat_state(application, chat.id, provider.key(removed))
            application.bot_data["last_text"].pop(str(chat.id), None)
    if removed is None:
        await query.answer(t.CHOICE_EXPIRED, show_alert=True)
        return
    await query.answer(t.DEVICE_REMOVED)
    record = chat_record(chat.id)
    if record is None or not record["devices"]:
        await stop_dashboard(application, context.bot, chat.id)
        await query.edit_message_text(t.STOPPED)
        return
    text, markup = devices_markup(application, chat.id, record)
    await query.edit_message_text(text, reply_markup=markup)
    await refresh(application, context.bot, only_chat=chat.id)


# -- dashboard buttons and membership ----------------------------------------


async def stop_dashboard(application, bot, chat_id):
    async with application.bot_data["lock"]:
        record = chat_record(chat_id)
        if record is None:
            return False
        message_id = record.get("message_id")
        forget_chat(chat_id)
        drop_chat_state(application, chat_id)
        save_alert_entries(application)
        if message_id:
            await delete_quietly(bot, chat_id, message_id)
        return True


async def stop_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat = update.effective_chat
    if chat is None or update.message is None:
        return
    stopped = await stop_dashboard(context.application, context.bot, chat.id)
    await update.message.reply_text(t.STOPPED if stopped else t.NO_DASHBOARD)


async def _subscribed_query(update):
    query = update.callback_query
    if query is None or query.message is None:
        return None
    if not is_subscribed(query.message.chat_id):
        await query.answer(t.NO_ACCESS, show_alert=True)
        return None
    return query


async def on_refresh(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = await _subscribed_query(update)
    if query is None:
        return
    await query.answer(t.ANSWER_REFRESH)
    await refresh(context.application, context.bot, only_chat=query.message.chat_id, force=True)


async def on_restart(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = await _subscribed_query(update)
    if query is None:
        return
    await query.answer(t.ANSWER_RESTART)
    await refresh(
        context.application,
        context.bot,
        only_chat=query.message.chat_id,
        repost=(query.message.chat_id, query.message.message_id),
    )


async def on_stop(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = await _subscribed_query(update)
    if query is None:
        return
    await query.answer(t.ANSWER_STOP)
    await stop_dashboard(context.application, context.bot, query.message.chat_id)
    await context.bot.send_message(query.message.chat_id, t.STOPPED)


async def on_membership(update: Update, context: ContextTypes.DEFAULT_TYPE):
    membership = update.my_chat_member
    if membership is None or membership.chat.type not in GROUP_TYPES:
        return
    chat_id = membership.chat.id
    status = membership.new_chat_member.status
    if status in (ChatMemberStatus.MEMBER, ChatMemberStatus.ADMINISTRATOR):
        if subscribe_env(chat_id, context.application.bot_data["providers"]):
            await context.bot.send_message(chat_id, t.GROUP_CONNECTED)
            await refresh(context.application, context.bot, only_chat=chat_id)
        else:
            await context.bot.send_message(chat_id, t.GROUP_NO_DEVICES)
        return
    if status in (ChatMemberStatus.LEFT, ChatMemberStatus.BANNED):
        forget_chat(chat_id)
        drop_chat_state(context.application, chat_id)


# -- application ----------------------------------------------------------


async def post_init(application: Application):
    application.bot_data["lock"] = asyncio.Lock()
    application.bot_data["started_at"] = time.time()
    try:
        await application.bot.set_my_commands([BotCommand(name, text) for name, text in t.COMMANDS])
    except Exception as exc:
        log.warning("Cannot set bot commands: %s", exc)


async def post_shutdown(application: Application):
    save_alert_entries(application)


def build_application(token, providers):
    application = (
        Application.builder()
        .token(token)
        .post_init(post_init)
        .post_shutdown(post_shutdown)
        .build()
    )
    application.bot_data.update(
        providers=providers,
        cache={},
        alerts=load_alert_entries(providers),
        last_text={},
    )
    text_input = filters.TEXT & ~filters.COMMAND
    onboarding = ConversationHandler(
        entry_points=[
            CommandHandler("start", start),
            CommandHandler("add", add_command),
            CallbackQueryHandler(add_button, pattern=r"^add$"),
        ],
        states={
            TYPE: [CallbackQueryHandler(choose_type, pattern=r"^type:")],
            ACCESS: [MessageHandler(text_input, receive_access)],
            SECRET: [MessageHandler(text_input, receive_secret)],
            STATION: [CallbackQueryHandler(choose_station, pattern=r"^sn:")],
            DEYE_APP: [MessageHandler(text_input, receive_deye_app_id)],
            DEYE_SECRET: [MessageHandler(text_input, receive_deye_secret)],
            DEYE_EMAIL: [MessageHandler(text_input, receive_deye_email)],
            DEYE_PASSWORD: [MessageHandler(text_input, receive_deye_password)],
            DEYE_DEVICE: [CallbackQueryHandler(choose_deye_device, pattern=r"^deye:")],
            ConversationHandler.TIMEOUT: [TypeHandler(Update, conversation_timeout)],
        },
        fallbacks=[
            CommandHandler("cancel", cancel),
            CommandHandler("start", start),
            CommandHandler("add", add_command),
        ],
        conversation_timeout=CONVERSATION_TIMEOUT_SECONDS,
    )
    application.add_handler(onboarding)
    for name, handler in (
        ("status", status_command),
        ("battery", battery_command),
        ("power", power_command),
        ("grid", grid_command),
        ("today", today_command),
        ("alerts", alerts_command),
        ("health", health_command),
        ("devices", devices_command),
        ("help", help_command),
        ("stop", stop_command),
    ):
        application.add_handler(CommandHandler(name, handler))
    application.add_handler(CallbackQueryHandler(on_refresh, pattern="^refresh$"))
    application.add_handler(CallbackQueryHandler(on_restart, pattern="^restart$"))
    application.add_handler(CallbackQueryHandler(on_stop, pattern="^stop$"))
    application.add_handler(CallbackQueryHandler(on_remove, pattern=r"^rm:\d+$"))
    application.add_handler(ChatMemberHandler(on_membership, ChatMemberHandler.MY_CHAT_MEMBER))
    return application


def main():
    load_env()
    logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO").upper(), format="%(asctime)s %(levelname)s %(name)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    warnings.filterwarnings("ignore", message=".*per_message.*", category=PTBUserWarning)
    configure_paths(os.environ.get("DATA_DIR", ".").strip() or ".")
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    if not token:
        sys.exit(t.MISSING_TOKEN)

    providers = build_providers()
    interval = min(provider.poll_seconds for provider in providers.values())
    application = build_application(token, providers)
    if application.job_queue is None:
        sys.exit(t.MISSING_JOB_QUEUE)
    application.job_queue.run_repeating(poll_job, interval=interval, first=1)
    print(t.started(interval), flush=True)
    application.run_polling()


if __name__ == "__main__":
    main()
