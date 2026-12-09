"""All user-facing bot text, in Ukrainian."""

# Units
W = "Вт"
KWH = "кВт·год"
V = "В"
HZ = "Гц"
CELSIUS = "°C"
DASH = "—"

# Durations
DAYS = "д"
HOURS = "год"
MINUTES = "хв"

# Presence
ONLINE = "🟢 онлайн"
OFFLINE = "🔴 офлайн"
NO_API = "⚪ немає зв'язку з API"
FETCH_FAILED = "⚠️ Не вдалося отримати дані"
UNKNOWN_ERROR = "невідома помилка"
UNKNOWN = "невідомо"

# Power states
IDLE = "простій"
DISCHARGING = "розряд"
CHARGING = "заряд"
PASSTHROUGH = "транзит"

# EcoFlow dashboard
ECOFLOW_IN = "⬇️ Вхід"
ECOFLOW_OUT = "⬆️ Вихід"
ECOFLOW_GRID = "🔌 Мережа"
ECOFLOW_SOLAR = "☀️ Сонце"
ECOFLOW_USB = "💻 USB"
ECOFLOW_REMAINING = "⏱ Залишилось"

# Shared alerts
GRID_BACK = "💡 Світло в будівлі!"
GRID_GONE = "🕯 Світло вийшло з чату!"


def alert_remaining(soc):
    return f"🔋 Залишилось {soc}%"


def alert_online(name):
    return f"🟢 {name} знову онлайн"


def alert_offline(name):
    return f"🔴 {name} офлайн"


def alert_low_soc(threshold, soc):
    return f"⚠️ Заряд нижче {threshold}%: зараз {soc}%"


def alert_soc_recovered(threshold, soc):
    return f"✅ Заряд знову вище {threshold}%: зараз {soc}%"


# Deye dashboard
DEYE_BATTERY = "🔋 Батарея"
DEYE_LOAD = "🏠 Навантаження"
DEYE_GRID = "🔌 Мережа"
DEYE_INVERTER = "🌡 Інвертор"
DEYE_ERRORS = "⚠️ Помилки"
DEYE_GRID_ON = "є"
DEYE_GRID_OFF = "немає"
DEYE_IMPORT = "імпорт"
DEYE_DATA_AT = "дані від"
DEYE_MODE = "режим"


def alert_deye_full(name, soc):
    return f"🔋 {name}: батарея заряджена ({soc}%)"


def alert_deye_high_load(name, watts, threshold):
    return f"🔥 {name}: велике навантаження {watts} Вт (поріг {threshold} Вт)"


def alert_deye_load_normal(name, watts):
    return f"✅ {name}: навантаження знизилось до {watts} Вт"


def alert_deye_hot(name, temp, threshold):
    return f"🌡 {name}: батарея нагрілась до {temp} °C (поріг {threshold} °C)"


def alert_deye_cool(name, temp):
    return f"✅ {name}: температура батареї в нормі, {temp} °C"


def alert_deye_error(name, text):
    return f"❗ {name}: помилка інвертора — {text}"


def alert_deye_error_cleared(name, text):
    return f"✅ {name}: помилка зникла — {text}"


def alert_deye_state(name, emoji, label):
    return f"{emoji} {name}: {label}"


# Bot: buttons
BTN_REFRESH = "🔄 Оновити"
BTN_RESTART = "Перезапустити"
BTN_ADD = "➕ Прилад"
BTN_STOP = "Зупинити"
BTN_ECOFLOW = "EcoFlow"
BTN_DEYE = "Deye"
BTN_DONE = "Готово"

# Bot: onboarding
CHOOSE_TYPE = "Який прилад підключити?"
CHOOSE_MORE = "Додати ще прилад?"
REFRESHING_DASHBOARD = "Оновлюю дашборд."
GROUP_CONNECTED = "Дашборд підключено до цього чату."
GROUP_NO_DEVICES = "Для групових чатів не налаштовано жодного приладу в .env."
GROUP_ADD_FORBIDDEN = "Ключі можна вводити лише в приватному чаті з ботом."
ECOFLOW_ASK_ACCESS = "Надішліть access key від EcoFlow."
ECOFLOW_ASK_SECRET = "Тепер надішліть secret key."
ECOFLOW_LOADING = "Запитую список станцій…"
ECOFLOW_NO_NETWORK = "Не вдалося зв'язатися з EcoFlow. Надішліть access key ще раз."
ECOFLOW_NO_STATIONS = "На цих ключах немає станцій. Надішліть access key ще раз."
ECOFLOW_EMPTY_LIST = "Список станцій порожній. Надішліть access key ще раз."
CHOOSE_STATION = "Оберіть станцію."
DEFAULT_STATION = "Станція"
CHOICE_EXPIRED = "Вибір застарів. Почніть з /start"
STATION_SELECTED = "Станцію обрано"
DEYE_ASK_APP_ID = (
    "Надішліть App ID з developer.deyecloud.com (розділ Application).\n"
    "Усі повідомлення з ключами бот одразу видаляє."
)
DEYE_ASK_SECRET = "Тепер надішліть App Secret."
DEYE_ASK_EMAIL = "Надішліть email від акаунта Deye Cloud."
DEYE_ASK_PASSWORD = (
    "Надішліть пароль від Deye Cloud.\n"
    "Бот зберігає лише його SHA-256 хеш, але для Deye API цей хеш діє як пароль. "
    "Від'єднати прилад можна командою /devices."
)
DEYE_LOADING = "Перевіряю ключі й шукаю інвертори…"
DEYE_NO_NETWORK = "Не вдалося зв'язатися з Deye Cloud. Надішліть App ID ще раз."
DEYE_NO_DEVICES = "На цьому акаунті немає приладів. Надішліть App ID ще раз."
CHOOSE_DEVICE = "Оберіть прилад."
DEFAULT_DEVICE = "Прилад"
DEVICE_SELECTED = "Прилад обрано"
CANCELLED = "Підключення скасовано."


def ecoflow_rejected(error):
    return f"EcoFlow відхилив ключі: {error}. Надішліть access key ще раз."


def deye_rejected(error):
    return f"Deye Cloud відхилив дані: {error}. Надішліть App ID ще раз."


def connected(name):
    return f"Підключено {name}."


# Bot: commands
START_FIRST = "Спершу надішліть /start у цьому чаті."
STOPPED = "Дашборд зупинено. Ключі цього чату видалено."
NO_DASHBOARD = "У цьому чаті немає дашборда."
NO_ACCESS = "Немає доступу"
ANSWER_REFRESH = "Оновлюю"
ANSWER_RESTART = "Перезапускаю"
ANSWER_STOP = "Зупиняю"
NO_DATA_YET = "Даних ще немає, перший запит виконується."
NO_DEVICES = "У цьому чаті немає приладів. Додайте прилад: /add"
TODAY_ONLY_DEYE = "Статистика за день доступна лише для Deye."
TODAY_EMPTY = "Deye не повернув статистику за сьогодні."
# Deye daily totals (device/history keys). None hides the item:
# no solar panels or generator on this system.
TODAY_LABELS = {
    "Consumption": "🏠 Спожито",
    "ElectricityPurchasing": "🔌 З мережі",
    "ChargingCapacity": "🔋 Заряджено",
    "DischargingCapacity": "🪫 Розряджено",
    "GridFeed-in": "↗️ Віддано в мережу",
    "Production": None,
    "GeneratorPowerGeneration": None,
}
DEVICES_TITLE = "Прилади цього чату:"
DEVICE_REMOVED = "Прилад від'єднано"
DEVICES_ENV_NOTE = "Прилади з .env у групі змінити не можна."
NO_ACTIVE_ALERTS = "Активних тривог немає."
ACTIVE_ALERTS = "Активні тривоги:"
ALERT_SETTINGS = "Налаштування тривог:"
HEALTH_TITLE = "🩺 Стан бота"
HEALTH_NEVER = "ще не було"
HELP = (
    "⚡ Монітор EcoFlow і Deye\n\n"
    "/start — підключити прилад або оновити дашборд\n"
    "/add — додати ще прилад\n"
    "/devices — список приладів і від'єднання\n"
    "/status — повний огляд\n"
    "/battery — батарея і заряд\n"
    "/power — поточне споживання\n"
    "/grid — мережа\n"
    "/today — статистика за сьогодні (Deye)\n"
    "/alerts — налаштування і активні тривоги\n"
    "/health — стан бота і зв'язку з API\n"
    "/stop — зупинити дашборд і видалити ключі\n"
    "/cancel — скасувати підключення"
)
COMMANDS = [
    ("start", "Підключити прилад або оновити дашборд"),
    ("add", "Додати ще прилад"),
    ("devices", "Прилади і від'єднання"),
    ("status", "Повний огляд"),
    ("battery", "Батарея"),
    ("power", "Споживання"),
    ("grid", "Мережа"),
    ("today", "Статистика за сьогодні"),
    ("alerts", "Тривоги"),
    ("health", "Стан бота"),
    ("help", "Допомога"),
    ("stop", "Зупинити дашборд"),
]

MISSING_TOKEN = "Задайте TELEGRAM_BOT_TOKEN у .env (токен від @BotFather)."
MISSING_JOB_QUEUE = "Встановіть python-telegram-bot[job-queue], без нього немає фонового опитування."


def started(interval):
    return f"Бот запущено. Опитування кожні {interval:g} с. Напишіть боту /start."


AMP = "А"
DEYE_NO_DATA = "Deye не повернув даних для цього приладу"


def health_started(when):
    return f"Працює з {when}"


def health_device(last_ok, failures, next_in, poll_seconds):
    return (
        f"Останнє успішне оновлення: {last_ok}\n"
        f"Помилок поспіль: {failures} · наступний запит через {next_in} с "
        f"(інтервал {poll_seconds:g} с)"
    )


def health_error(error):
    return f"Остання помилка: {error}"


def remove_button(number, name):
    return f"✖ {number}. {name}"


def ecoflow_settings(low_soc):
    return f"EcoFlow: заряд нижче {low_soc:g}%, мережа, онлайн/офлайн, кожні 10% розряду"


def deye_settings(low_soc, full_soc, high_load_w, battery_temp_c, poll_seconds):
    parts = [
        f"заряд ≤ {low_soc:g}%",
        f"повний заряд ≥ {full_soc:g}%",
        f"навантаження ≥ {high_load_w:g} {W}",
    ]
    if battery_temp_c is not None:
        parts.append(f"температура батареї ≥ {battery_temp_c:g} {CELSIUS}")
    parts.append("мережа, онлайн/офлайн, помилки інвертора")
    return f"Deye: {', '.join(parts)}; опитування кожні {poll_seconds:g} с"
