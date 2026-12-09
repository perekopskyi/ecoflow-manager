# CLAUDE.md

Monitor for home power devices. Two clients:

1. **Telegram bot** (Python, repo root): one live dashboard message per chat with a section per device, plus alerts. Supports two device types: **EcoFlow** (DELTA Pro, EcoFlow Open API, EU host `https://api-e.ecoflow.com`, HMAC-SHA256 signed requests) and **Deye** (hybrid inverter, Deye Cloud OpenAPI, EU host `https://eu1-developer.deyecloud.com`, bearer token). Read-only for Deye.
2. **Apple Watch app + complication** (Swift, `watch/`): EcoFlow only, reads the API directly from the watch.

Language: all bot text is **Ukrainian** and lives in `texts.py`; add new bot strings there. The watch UI and `watch/README.md` are still in Russian.

## Commands

```bash
# Python setup
python3 -m venv .venv && source .venv/bin/activate && pip install -r requirements.txt
pip install pytest            # pytest is not in requirements.txt

python bot.py                 # run the bot (reads .env)
pytest                        # test_dashboard, test_chats, test_deye, test_bot; no network, no real keys
pytest test_deye.py::test_render_full_dashboard

python ecoflow_delta_pro.py devices|status   # EcoFlow probe; status writes quota_all.json (gitignored)
python deye_probe.py token|devices|latest|station|points|alerts|today   # Deye probe; writes deye_raw/ (gitignored)

docker compose up -d --build  # run in a container; state lives in ./data
./deploy.sh                   # tar over SSH to the home server, then sudo docker compose up --build

# Watch app (needs Xcode + xcodegen)
DEVELOPMENT_TEAM=<TeamID> BUNDLE_PREFIX=com.<name> watch/scripts/make-secrets.sh   # .env -> watch/Secrets.xcconfig
cd watch && xcodegen generate && open EcoflowWatch.xcodeproj
xcodebuild test -scheme EcoflowWatch -destination 'platform=watchOS Simulator,name=Apple Watch Series 8 (45mm)'
```

## Python layout

- `texts.py` — every user-facing bot string (Ukrainian), including the command list for `setMyCommands` and the `/today` labels (`TODAY_LABELS`, `None` hides an item).
- `ecoflow_client.py` — `EcoflowClient` (`list_devices`, `get_quota`, `set_quota`, `device_record`), request signing (`headers_for`: flattened params sorted by key, then `accessKey`, `nonce`, `timestamp`), and `load_env()`, a minimal `.env` parser that never overrides variables already set. API responses are valid only when `code == "0"`; anything else raises `EcoflowError`.
- `dashboard.py` — EcoFlow logic, no network except `fetch_snapshot`:
  - `snapshot_from_quota` maps flat quota keys (`pd.soc`, `pd.wattsInSum`, `inv.inputWatts`, `mppt.inWatts`, `bmsMaster.remainCap`/`vol`, `inv.acInVol`, …) to a `Snapshot`. Unit quirks: `mppt.inWatts` is in 0.1 W; `inv.acInVol` is in mV when ≥1000 (grid counts as present at ≥80 V); kWh = mAh × mV / 1e9.
  - `render` builds the dashboard section; `battery_text` / `power_text` / `grid_text` / `active_conditions` serve the commands. Solar is hidden when 0. "Passthrough" (`транзит`) replaces the state label when |in − out| ≤ 5 W.
  - `transition_alerts(previous, snapshot, low_soc)` returns `(alerts, new_state)`. Alerts cover online/offline, label change, grid change, crossing the low-SOC threshold, and each 10% step while discharging. `charge_restart` returns True when the state flips to charging; the bot then reposts the dashboard at the bottom of the chat.
  - Shared helpers used by Deye too: `local_now` / `local_timezone` (`DASHBOARD_TZ`, default `Europe/Kyiv`), `soc_bar`, `format_soc`, `format_kwh`.
- `deye_client.py` — `DeyeClient`. Token: `POST /v1.0/account/token?appId=…` with `{appSecret, email, password: sha256 hex}`; cached in memory per account, renewed 5 min before `expiresIn`, and after a 401/403 or a token-related `success: false` it logs in again once. Retries network errors, 429 and 5xx with backoff 1 s, 2 s. Error messages never contain keys, the password hash or the token. Endpoints: `station_list`, `station_devices`, `device_latest`, `station_latest`, `device_alerts`, `device_history_day`, plus `list_devices` / `find_station_id`.
- `deye_schemas.py` — Pydantic v2 models for the responses (`extra="allow"`). A shape mismatch raises `DeyeError("некоректна відповідь API")`.
- `deye_dashboard.py` — Deye logic, no network:
  - `snapshot_from_data` merges `device/latest` `dataList` (key/value pairs) with `station/latest` fields. The first name in each `KEYS` list was confirmed on the SUN-5K-SG06LP1-EU; real responses are in `fixtures/deye_*.json` and `test_deye.py::test_real_device_response` checks them. Do **not** use `ACVoltageRUA` for grid presence: it is the inverter output and stays at ~220 V in an outage. `DC Temperature` is bogus; use `AC Temperature`. Positive `BatteryPower` means discharging (`DISCHARGE_POSITIVE`, confirmed). For a different inverter model, re-run `python deye_probe.py latest` and update `KEYS` and the fixtures together.
  - Missing values stay `None` and render as "—", never 0. Energy = SOC × `DEYE_BATTERY_KWH` (10.24).
  - `transition_alerts(previous, snapshot, limits, now)`: online/offline, grid lost/restored, low SOC (≤ 40, clears at +5 %), full (≥ 100), high load (≥ 4000 W for 2 polls, clears below 90 %), battery temperature (only if `DEYE_BATTERY_TEMP_WARN_C` is set), new/cleared inverter errors from `alertList`. Cooldown applies to high load and temperature only. An error snapshot or a missing field never raises or clears an alert.
- `devices.py` — `EcoflowProvider` and `DeyeProvider` give the bot one interface (`key`, `fetch`, `render`, `*_text`, `transitions`, state (de)serialization, `poll_seconds`). `DeyeProvider` fetches `alertList` at most every 5 min and daily history (for `/today`) at most every 15 min.
- `alert_state.py` — atomic JSON read/write (temp file + rename).
- `bot.py` — python-telegram-bot with the `job-queue` extra (required; the bot exits without it).
  - Subscriptions live in `$DATA_DIR/.telegram_chats.json` (chmod 600): `chat_id -> {"message_id", "devices": [...]}`. A device is `{"type": "ecoflow"|"deye", "source": "env"|"user", …credentials}`; Deye user devices store `password_sha256`, never the password. `load_chats` migrates every older format (single EcoFlow records, bare message ids, `.telegram_chat_id` / `.dashboard_message_id`). `configure_paths` copies an old `./.telegram_chats.json` into `DATA_DIR` once. The file is re-read on every operation.
  - Group chats get every device configured in `.env`. Private chats go through a `ConversationHandler`: TYPE (`type:ecoflow|deye|done`) → EcoFlow ACCESS → SECRET → STATION (`sn:<SN>`), or Deye DEYE_APP → DEYE_SECRET → DEYE_EMAIL → DEYE_PASSWORD → DEYE_DEVICE (`deye:<SN>`, skipped when there is one inverter); then "add another?" loops back to TYPE. Key messages are deleted. Entry points: `/start`, `/add`, the `add` button.
  - `poll_job` ticks at the smallest provider interval. `ensure_snapshot` caches per device key (`ecoflow:<SN>` / `deye:<SN>`), refetches when due, and backs off exponentially (up to 15 min) after errors. Alerts are evaluated once per new fetch (`seq`), not on every tick. The dashboard is edited only when its text changes.
  - Alert state is kept in `bot_data["alerts"]` keyed `"<chat>|<device key>"` and saved to `$DATA_DIR/.alert_state.json` after each refresh, so a restart does not re-send or lose alerts.
  - Commands read the cache: `/status`, `/battery`, `/power`, `/grid`, `/today` (Deye; calls history at most every 15 min), `/alerts`, `/health`, `/devices` (remove buttons `rm:<index>`), `/help`, `/stop`, `/cancel`. Dashboard buttons: `refresh` (forces a fetch if the cache is older than 30 s), `restart` (only reposts the message), `add`, `stop` (removes the subscription and its keys). A `Forbidden` error drops the chat.
  - `poll_job` writes `$DATA_DIR/heartbeat`; the Docker healthcheck checks its age.
- `ecoflow_delta_pro.py` — CLI for manual EcoFlow experiments, including `set_quota` write commands. Most command IDs are marked **unverified** on the DELTA Pro; don't wire them into the bot without testing them on the device.
- `deye_probe.py` — read-only Deye CLI for discovering real keys and response shapes.

Tests swap the module-level path constants (`bot.CHATS_FILE`, `bot.ALERTS_FILE`, `bot.HEARTBEAT_FILE` etc., see `test_chats.use_temp_files`) for temp files. Follow that pattern rather than touching the real state files. `test_bot.py` drives `refresh` with a fake Telegram bot and scripted providers.

## Watch app (`watch/`)

- `project.yml` is the XcodeGen spec; the `.xcodeproj`, `Info.plist`s and entitlements are generated and gitignored. Edit `project.yml`, not the generated files.
- Targets: `EcoflowWatch` (watch-only app, `App/`), `EcoflowComplication` (WidgetKit, `Widget/`), `EcoflowWatchTests` (`Tests/`). `Shared/` is compiled into both the app and the widget.
- `Shared/Snapshot.swift` is a **port of `dashboard.py`** (same quota keys, scaling and passthrough rules). When you change EcoFlow parsing in one, change the other and both test suites.
- Keys come from `Secrets.xcconfig` (generated from `.env`, gitignored), go into Info.plist, and are read by `EcoflowConfig.fromBundle()`. The app and widget share the last snapshot through an App Group (`SnapshotStore`, UserDefaults suite `group.<BUNDLE_PREFIX>.ecoflow`).

## Config (`.env`, see `.env.example`)

- Required: `TELEGRAM_BOT_TOKEN`.
- EcoFlow account for groups: `ECOFLOW_ACCESS_KEY`, `ECOFLOW_SECRET_KEY`, `ECOFLOW_SN`; `ECOFLOW_LOW_SOC` (20), `ECOFLOW_POLL_SECONDS` (15).
- Deye account for groups: `DEYE_APP_ID`, `DEYE_APP_SECRET`, `DEYE_EMAIL`, `DEYE_PASSWORD`, `DEYE_SN`, optional `DEYE_NAME`, `DEYE_API_BASE_URL`; `DEYE_POLL_SECONDS` (120), `DEYE_BATTERY_KWH` (10.24), `DEYE_LOW_SOC` (40), `DEYE_FULL_SOC` (100), `DEYE_HIGH_LOAD_W` (4000), `DEYE_BATTERY_TEMP_WARN_C` (off), `ALERT_COOLDOWN_SECONDS` (600).
- Other: `TELEGRAM_CHAT_ID`, `DASHBOARD_TZ`, `DATA_DIR` (`.`; `/app/data` in Docker), `LOG_LEVEL`.

## Gotchas

- **Secrets:** never commit or print `.env`, `.telegram_chats.json` (users' EcoFlow keys and Deye password hashes), `.alert_state.json`, `deye_raw/` or `watch/Secrets.xcconfig`.
- The Deye password hash works as a password for the Deye API. Treat it like one.
- Deye rate limits are not documented; keep `DEYE_POLL_SECONDS` at 120 or more.
- Docker: `.dockerignore` keeps `.env`, state files and `watch/` out of the image, and the Dockerfile copies only `*.py`. State lives in the `./data` volume. `deploy.sh` does not upload local state, and on the first deploy with the volume it copies `/app/.telegram_chats.json` out of the old container.
- `deploy.sh` has a hardcoded SSH target (`SERVER=`); edit it for a different host.
