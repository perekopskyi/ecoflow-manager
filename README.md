# EcoFlow and Deye Monitor

A Telegram bot that monitors home power devices: **EcoFlow** power stations and **Deye** hybrid inverters. It keeps one live dashboard in your chat, with a section for each connected device, and sends alerts when something important changes. The bot speaks Ukrainian.

> **Interfaces:** the Telegram bot, plus an EcoFlow-only Apple Watch app in [`watch/`](watch/). There is no web dashboard.

The bot only reads data. It never changes inverter or station settings.

## What it does

- **EcoFlow:** battery charge and stored energy, input and output power, grid, solar and USB power, remaining time, online status. Refreshes every 15 seconds by default.
- **Deye:** battery charge, voltage, current, power, temperature and charge/discharge state; load power, voltage and frequency; grid availability, voltage, frequency and imported power; inverter temperature and active errors; daily totals with `/today`. Refreshes every 120 seconds by default.
- **Alerts:** online/offline, grid lost/restored, low battery and recovery. For Deye also full charge, high load, battery temperature (optional) and new or cleared inverter errors. Each alert is sent once per change, and alert state survives restarts.

## Requirements

- Python 3.12+ (or Docker with Docker Compose)
- A Telegram bot token from [@BotFather](https://t.me/BotFather)
- For EcoFlow: an EcoFlow Open API access key and secret key
- For Deye: a Deye Cloud developer app (App ID and App Secret from [developer.deyecloud.com](https://developer.deyecloud.com)) and your Deye Cloud email and password

## Set up

1. Clone the repository and enter its directory.
2. Create a `.env` file from the example:

   ```bash
   cp .env.example .env
   ```

3. Fill in the settings. Only `TELEGRAM_BOT_TOKEN` is required. The EcoFlow and Deye accounts in `.env` are used for group chats; in a private chat each user connects their own devices.

   | Variable | Default | Description |
   | --- | --- | --- |
   | `TELEGRAM_BOT_TOKEN` | — | Token from @BotFather |
   | `ECOFLOW_ACCESS_KEY`, `ECOFLOW_SECRET_KEY`, `ECOFLOW_SN` | — | EcoFlow account and station for groups |
   | `ECOFLOW_LOW_SOC` | `20` | EcoFlow low-charge threshold, % |
   | `ECOFLOW_POLL_SECONDS` | `15` | EcoFlow polling interval |
   | `DEYE_APP_ID`, `DEYE_APP_SECRET`, `DEYE_EMAIL`, `DEYE_PASSWORD`, `DEYE_SN` | — | Deye account and inverter for groups |
   | `DEYE_API_BASE_URL` | `https://eu1-developer.deyecloud.com` | Deye Cloud regional host |
   | `DEYE_NAME` | `Deye <SN>` | Name shown on the dashboard |
   | `DEYE_POLL_SECONDS` | `120` | Deye polling interval |
   | `DEYE_BATTERY_KWH` | `10.24` | Battery capacity used for stored energy |
   | `DEYE_LOW_SOC` / `DEYE_FULL_SOC` | `40` / `100` | Low and full battery thresholds, % |
   | `DEYE_HIGH_LOAD_W` | `4000` | High-load threshold, W |
   | `DEYE_BATTERY_TEMP_WARN_C` | off | Battery temperature warning, °C |
   | `ALERT_COOLDOWN_SECONDS` | `600` | Minimum gap between repeated high-load or temperature alerts |
   | `DASHBOARD_TZ` | `Europe/Kyiv` | Time zone of the dashboard clock |
   | `DATA_DIR` | `.` | Folder for state files (`/app/data` in Docker) |
   | `LOG_LEVEL` | `INFO` | Log level |

4. Install dependencies and start the bot:

   ```bash
   python3 -m venv .venv
   source .venv/bin/activate
   pip install -r requirements.txt
   python bot.py
   ```

Or run it with Docker Compose:

```bash
docker compose up -d --build
```

### Check the Deye connection

`deye_probe.py` reads the Deye account from `.env` and prints what the API returns:

```bash
python deye_probe.py token     # login works
python deye_probe.py devices   # stations and devices on the account
python deye_probe.py latest    # all live values as key = value unit
```

Raw responses are saved to `deye_raw/` (gitignored). The live-value key names are not listed in the Deye documentation, so check the `latest` output against `KEYS` in `deye_dashboard.py` when you connect a new inverter model.

## Use the bot

In a private chat, send `/start` and pick **EcoFlow** or **Deye**, then send your keys. The bot deletes each message with a key right away. After a device is connected you can add another one or press **Готово** (Done).

Add the bot to a group to show the devices configured in `.env`.

| Command | What it does |
| --- | --- |
| `/start` | Connect a device, or refresh the dashboard |
| `/add` | Add another device |
| `/devices` | List devices and disconnect one |
| `/status` | Full overview |
| `/battery` | Battery and charge |
| `/power` | Current consumption |
| `/grid` | Grid status |
| `/today` | Today's totals (Deye) |
| `/alerts` | Alert thresholds and active alerts |
| `/health` | Last successful update and API errors per device |
| `/stop` | Stop the dashboard and delete this chat's keys |
| `/cancel` | Cancel connecting a device |

The dashboard buttons refresh it, repost it at the bottom of the chat, add a device, or stop it. **Перезапустити** (Restart) only reposts the message; it does not restart any device.

## Credential handling

The bot stores each chat's devices in `.telegram_chats.json` inside `DATA_DIR`, with owner-only permissions. EcoFlow keys and the Deye App ID and App Secret are stored as sent. The Deye password is stored only as its SHA-256 hash, but the Deye API accepts that hash as a password, so protect it like one. `/stop` and `/devices` delete stored keys. Keep the host private, and never commit `.env`, `.telegram_chats.json` or `.alert_state.json`.

## Deployment

`docker-compose.yml` runs the bot as a restartable container with a health check and keeps its state in `./data`. `deploy.sh` copies the project to the configured SSH server and rebuilds the container there. On the first deploy with the `./data` volume it copies the existing subscriptions out of the old container. Edit the server address in the script before using it, and make sure your SSH account can run Docker Compose with `sudo`.

## Tests

```bash
pip install pytest
pytest
```

The tests need no network and no real keys.
