"""Deye inverter snapshot, Telegram text and alert rules. No network.

Telemetry comes from two documented calls:

- /v1.0/device/latest: ``deviceDataList[].dataList`` of {key, value, unit}.
- /v1.0/station/latest: fixed fields (batterySOC, batteryPower,
  consumptionPower, gridPower, purchasePower, chargePower, dischargePower).

The keys inside ``dataList`` are not listed in the spec. ``KEYS`` maps
each field to names matched case-insensitively, first match wins. The
first name in each list was confirmed on a SUN-5K-SG06LP1-EU
(``python deye_probe.py latest``, 2026-12-09); the rest are fallbacks.
A value that is missing stays ``None`` and renders as "—": it never
becomes 0.

Pitfalls seen on the device: ``ACVoltageRUA`` is the inverter output
voltage and stays at ~220 V during an outage, so it must not be used for
grid presence; ``DC Temperature`` reads nonsense (-24.7 °C).
"""

from dataclasses import asdict, dataclass, field, fields
from datetime import datetime

import texts as t
from dashboard import format_kwh, format_soc, local_now, local_timezone, soc_bar

DEFAULT_CAPACITY_KWH = 10.24
GRID_MIN_VOLTS = 80
BATTERY_IDLE_WATTS = 20
# BatteryPower > 0 while discharging: confirmed against station/latest
# dischargePower on the device.
DISCHARGE_POSITIVE = True

KEYS = {
    "soc": ["SOC", "BMSSOC"],
    "battery_voltage": ["BatteryVoltage", "BMSVoltage"],
    "battery_current": ["BatteryCurrent", "BMSCurrent"],
    "battery_power": ["BatteryPower"],
    "battery_temp": ["BMSTemperature", "Temperature- Battery", "BatteryTemperature"],
    "grid_voltage": ["GridVoltageL1L2", "GridVoltageL1", "GridVoltage"],
    "grid_frequency": ["GridFrequency"],
    "grid_power": ["TotalGridPower"],
    "load_power": ["TotalConsumptionPower", "UPSLoadPower"],
    "load_voltage": ["LoadVoltageL1L2", "LoadVoltageL1", "LoadVoltage"],
    "load_frequency": ["LoadFrequency", "ACOutputFrequencyR"],
    "inverter_temp": ["AC Temperature", "ACTemperature"],
    "mode": ["RunningStatus", "WorkMode"],
}


def _number(value):
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _points(item):
    """{lowercase key: raw value} from a device latest item."""
    if item is None:
        return {}
    out = {}
    for point in item.dataList:
        if point.key:
            out[point.key.lower()] = point.value
    return out


def _pick(points, name):
    for key in KEYS[name]:
        value = points.get(key.lower())
        if value is not None and value != "":
            return value
    return None


def _timestamp(value):
    number = _number(value)
    if number is not None:
        if number > 1e12:
            number /= 1000
        return datetime.fromtimestamp(number, local_timezone())
    if isinstance(value, str) and value:
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=local_timezone())
        return parsed.astimezone(local_timezone())
    return None


@dataclass
class DeyeSnapshot:
    name: str
    sn: str
    online: bool | None = None
    soc: float | None = None
    energy_kwh: float | None = None
    battery_voltage: float | None = None
    battery_current: float | None = None
    battery_power: float | None = None
    battery_temp: float | None = None
    battery_state: str | None = None
    grid_voltage: float | None = None
    grid_frequency: float | None = None
    grid_power: float | None = None
    grid_present: bool | None = None
    load_power: float | None = None
    load_voltage: float | None = None
    load_frequency: float | None = None
    inverter_temp: float | None = None
    mode: str | None = None
    errors: list | None = None
    data_time: datetime | None = None
    updated_at: datetime = field(default_factory=local_now)
    error: str | None = None

    @property
    def ok(self):
        return self.error is None


def battery_state(power, charge=None, discharge=None):
    """Charging, discharging or idle, from charge/discharge power or the sign of battery power."""
    charge = _number(charge)
    discharge = _number(discharge)
    if charge is not None and charge > BATTERY_IDLE_WATTS:
        return t.CHARGING
    if discharge is not None and discharge > BATTERY_IDLE_WATTS:
        return t.DISCHARGING
    power = _number(power)
    if power is None:
        if charge is not None or discharge is not None:
            return t.IDLE
        return None
    if abs(power) <= BATTERY_IDLE_WATTS:
        return t.IDLE
    discharging = power > 0 if DISCHARGE_POSITIVE else power < 0
    return t.DISCHARGING if discharging else t.CHARGING


def grid_present(voltage, import_watts=None):
    volts = _number(voltage)
    if volts is not None:
        return volts >= GRID_MIN_VOLTS
    watts = _number(import_watts)
    if watts is not None and watts > BATTERY_IDLE_WATTS:
        return True
    return None


def _online(state):
    if state in (1, 2):
        return True
    if state == 3:
        return False
    return None


def snapshot_from_data(
    sn,
    latest=None,
    station=None,
    errors=None,
    name=None,
    capacity_kwh=DEFAULT_CAPACITY_KWH,
    updated_at=None,
    error=None,
):
    """Build a snapshot from a DeviceLatestItem and a StationLatest (both optional)."""
    title = name or f"Deye {sn}"
    if error is not None:
        return DeyeSnapshot(name=title, sn=sn, updated_at=updated_at or local_now(), error=error)
    points = _points(latest)

    def value(key, station_field=None):
        number = _number(_pick(points, key))
        if number is None and station is not None and station_field:
            number = _number(getattr(station, station_field, None))
        return number

    soc = value("soc", "batterySOC")
    battery_power = value("battery_power", "batteryPower")
    grid_voltage = value("grid_voltage")
    grid_power = value("grid_power", "purchasePower")
    mode = _pick(points, "mode")
    data_time = None
    if latest is not None:
        data_time = _timestamp(latest.collectionTime)
    if data_time is None and station is not None:
        data_time = _timestamp(station.lastUpdateTime)
    return DeyeSnapshot(
        name=title,
        sn=sn,
        online=_online(latest.deviceState if latest is not None else None),
        soc=soc,
        energy_kwh=None if soc is None else soc / 100 * capacity_kwh,
        battery_voltage=value("battery_voltage"),
        battery_current=value("battery_current"),
        battery_power=battery_power,
        battery_temp=value("battery_temp"),
        battery_state=battery_state(
            battery_power,
            getattr(station, "chargePower", None),
            getattr(station, "dischargePower", None),
        ),
        grid_voltage=grid_voltage,
        grid_frequency=value("grid_frequency"),
        grid_power=grid_power,
        grid_present=grid_present(grid_voltage, grid_power),
        load_power=value("load_power", "consumptionPower"),
        load_voltage=value("load_voltage"),
        load_frequency=value("load_frequency"),
        inverter_temp=value("inverter_temp"),
        mode=None if mode is None else str(mode),
        errors=errors,
        data_time=data_time,
        updated_at=updated_at or local_now(),
    )


def active_errors(alert_list):
    """[(key, text)] for open device alerts (status 1)."""
    out = []
    for alert in alert_list:
        if alert.status not in (1, None):
            continue
        code = "" if alert.alertCode is None else str(alert.alertCode)
        text = " ".join(part for part in (code, alert.alertName or "") if part) or t.UNKNOWN
        out.append((f"{code}|{alert.alertStartTime}", text))
    return out


# -- text -----------------------------------------------------------------


def _fmt(value, unit, digits=0):
    if value is None:
        return t.DASH
    if digits:
        return f"{value:.{digits}f} {unit}"
    return f"{int(round(value))} {unit}"


def _join(*parts):
    return " · ".join(part for part in parts if part)


def _presence(snapshot):
    if snapshot.online is True:
        return t.ONLINE
    if snapshot.online is False:
        return t.OFFLINE
    return t.NO_API


def _state_emoji(state):
    return {t.CHARGING: "🔌", t.DISCHARGING: "⚡", t.IDLE: "⏸"}.get(state, "❔")


def _battery_line(snapshot):
    power = None if snapshot.battery_power is None else abs(snapshot.battery_power)
    return f"{t.DEYE_BATTERY}: " + _join(
        snapshot.battery_state or t.UNKNOWN,
        _fmt(power, t.W),
        _fmt(snapshot.battery_voltage, t.V, 1),
        _fmt(snapshot.battery_current, t.AMP, 1) if snapshot.battery_current is not None else "",
        _fmt(snapshot.battery_temp, t.CELSIUS) if snapshot.battery_temp is not None else "",
    )


def _load_line(snapshot):
    return f"{t.DEYE_LOAD}: " + _join(
        _fmt(snapshot.load_power, t.W),
        _fmt(snapshot.load_voltage, t.V) if snapshot.load_voltage is not None else "",
        _fmt(snapshot.load_frequency, t.HZ, 1) if snapshot.load_frequency is not None else "",
    )


def _grid_line(snapshot):
    if snapshot.grid_present is True:
        status = t.DEYE_GRID_ON
    elif snapshot.grid_present is False:
        status = t.DEYE_GRID_OFF
    else:
        status = t.UNKNOWN
    return f"{t.DEYE_GRID}: " + _join(
        status,
        _fmt(snapshot.grid_voltage, t.V) if snapshot.grid_voltage is not None else "",
        _fmt(snapshot.grid_frequency, t.HZ, 1) if snapshot.grid_frequency is not None else "",
        f"{t.DEYE_IMPORT} {_fmt(snapshot.grid_power, t.W)}" if snapshot.grid_power is not None else "",
    )


def _inverter_line(snapshot):
    if snapshot.inverter_temp is None and snapshot.mode is None:
        return None
    return f"{t.DEYE_INVERTER}: " + _join(
        _fmt(snapshot.inverter_temp, t.CELSIUS) if snapshot.inverter_temp is not None else "",
        f"{t.DEYE_MODE} {snapshot.mode}" if snapshot.mode is not None else "",
    )


def _errors_line(snapshot):
    if not snapshot.errors:
        return None
    return f"{t.DEYE_ERRORS}: " + "; ".join(text for _key, text in snapshot.errors)


def _clock_line(snapshot):
    line = f"🕐 {snapshot.updated_at.strftime('%H:%M:%S')}"
    if snapshot.data_time is not None:
        line += f" · {t.DEYE_DATA_AT} {snapshot.data_time.strftime('%H:%M')}"
    return line


def _header(snapshot):
    return f"⚡ {snapshot.name}"


def _soc_lines(snapshot):
    return [
        f"{format_soc(snapshot.soc)}% · {format_kwh(snapshot.energy_kwh)} {t.KWH}",
        soc_bar(snapshot.soc),
    ]


def render(snapshot):
    lines = [_header(snapshot), _presence(snapshot), ""]
    if not snapshot.ok:
        lines.extend([t.FETCH_FAILED, snapshot.error or t.UNKNOWN_ERROR])
        return "\n".join(lines)
    lines.extend(_soc_lines(snapshot))
    lines.append("")
    lines.extend([_battery_line(snapshot), _load_line(snapshot), _grid_line(snapshot)])
    for extra in (_inverter_line(snapshot), _errors_line(snapshot)):
        if extra:
            lines.append(extra)
    lines.extend(["", _clock_line(snapshot)])
    return "\n".join(lines)


def _section(snapshot, body):
    lines = [f"{_header(snapshot)} · {_presence(snapshot)}"]
    if not snapshot.ok:
        lines.extend([t.FETCH_FAILED, snapshot.error or t.UNKNOWN_ERROR])
    else:
        lines.extend(line for line in body if line)
    return "\n".join(lines)


def battery_text(snapshot):
    return _section(snapshot, [*_soc_lines(snapshot), _battery_line(snapshot)])


def power_text(snapshot):
    return _section(snapshot, [_load_line(snapshot), _battery_line(snapshot)])


def grid_text(snapshot):
    return _section(snapshot, [_grid_line(snapshot)])


def today_text(snapshot, history):
    """Daily totals (device/history granularity 2), labelled via texts.TODAY_LABELS."""
    items = []
    for row in history.dataList:
        items.extend(row.itemList)
    lines = [f"📅 {_header(snapshot)}"]
    for item in items:
        label = t.TODAY_LABELS.get(item.key or "", item.name or item.key or "?")
        if label is None:
            continue
        unit = t.KWH if (item.unit or "").lower() == "kwh" else (item.unit or "")
        value = t.DASH if item.value is None else item.value
        lines.append(f"{label}: {value} {unit}".rstrip())
    if len(lines) == 1:
        lines.append(t.TODAY_EMPTY)
    return "\n".join(lines)


# -- alerts ---------------------------------------------------------------


@dataclass
class DeyeLimits:
    low_soc: float = 40
    full_soc: float = 100
    high_load_w: float = 4000
    battery_temp_c: float | None = None
    cooldown_seconds: float = 600
    soc_hysteresis: float = 5
    high_load_cycles: int = 2


@dataclass
class DeyeAlertState:
    seen: bool = False
    online: bool | None = None
    grid_present: bool | None = None
    low: bool | None = None
    full: bool | None = None
    load_streak: int = 0
    high_load: bool = False
    high_load_notified: bool = False
    hot: bool = False
    hot_notified: bool = False
    errors: dict = field(default_factory=dict)
    last_sent: dict = field(default_factory=dict)

    def to_dict(self):
        return asdict(self)

    @classmethod
    def from_dict(cls, data):
        names = {item.name for item in fields(cls)}
        return cls(**{key: value for key, value in (data or {}).items() if key in names})


def _cooled(state, rule, now, limits):
    last = state.last_sent.get(rule)
    return last is None or now - last >= limits.cooldown_seconds


def transition_alerts(previous, snapshot, limits, now):
    """Return (alerts, next state). Missing data never raises or clears an alert."""
    if not snapshot.ok:
        return [], previous
    name = snapshot.name
    state = DeyeAlertState.from_dict(previous.to_dict())
    state.errors = dict(previous.errors)
    state.last_sent = dict(previous.last_sent)
    alerts = []
    first = not previous.seen
    state.seen = True

    if snapshot.online is not None:
        if not first and previous.online is not None and snapshot.online != previous.online:
            alerts.append(t.alert_online(name) if snapshot.online else t.alert_offline(name))
        state.online = snapshot.online

    if snapshot.grid_present is not None:
        if not first and previous.grid_present is not None and snapshot.grid_present != previous.grid_present:
            alerts.append(t.GRID_BACK if snapshot.grid_present else t.GRID_GONE)
        state.grid_present = snapshot.grid_present

    if snapshot.soc is not None:
        soc = snapshot.soc
        soc_text = format_soc(soc)
        if previous.low:
            low = soc < limits.low_soc + limits.soc_hysteresis
        else:
            low = soc <= limits.low_soc
        if not first and previous.low is not None and low != previous.low:
            threshold = f"{limits.low_soc:g}"
            alerts.append(t.alert_low_soc(threshold, soc_text) if low else t.alert_soc_recovered(threshold, soc_text))
        state.low = low

        if previous.full:
            full = soc > limits.full_soc - limits.soc_hysteresis
        else:
            full = soc >= limits.full_soc
        if not first and previous.full is False and full:
            alerts.append(t.alert_deye_full(name, soc_text))
        state.full = full

    if snapshot.load_power is not None:
        load = snapshot.load_power
        if load >= limits.high_load_w:
            state.load_streak = previous.load_streak + 1
        else:
            state.load_streak = 0
        if not previous.high_load and state.load_streak >= limits.high_load_cycles:
            state.high_load = True
            if not first and _cooled(state, "high_load", now, limits):
                alerts.append(t.alert_deye_high_load(name, int(round(load)), f"{limits.high_load_w:g}"))
                state.high_load_notified = True
                state.last_sent["high_load"] = now
            else:
                state.high_load_notified = False
        elif previous.high_load and load < limits.high_load_w * 0.9:
            state.high_load = False
            if previous.high_load_notified:
                alerts.append(t.alert_deye_load_normal(name, int(round(load))))
            state.high_load_notified = False

    if limits.battery_temp_c is not None and snapshot.battery_temp is not None:
        temp = snapshot.battery_temp
        if not previous.hot and temp >= limits.battery_temp_c:
            state.hot = True
            if not first and _cooled(state, "hot", now, limits):
                alerts.append(t.alert_deye_hot(name, f"{temp:g}", f"{limits.battery_temp_c:g}"))
                state.hot_notified = True
                state.last_sent["hot"] = now
            else:
                state.hot_notified = False
        elif previous.hot and temp < limits.battery_temp_c - 2:
            state.hot = False
            if previous.hot_notified:
                alerts.append(t.alert_deye_cool(name, f"{temp:g}"))
            state.hot_notified = False

    if snapshot.errors is not None:
        current = dict(snapshot.errors)
        if not first:
            for key, text in current.items():
                if key not in previous.errors:
                    alerts.append(t.alert_deye_error(name, text))
            for key, text in previous.errors.items():
                if key not in current:
                    alerts.append(t.alert_deye_error_cleared(name, text))
        state.errors = current

    return alerts, state


def active_conditions(snapshot, limits):
    """Alert conditions that hold right now, for /alerts."""
    if not snapshot.ok:
        return []
    name = snapshot.name
    active = []
    if snapshot.online is False:
        active.append(t.alert_offline(name))
    if snapshot.grid_present is False:
        active.append(t.GRID_GONE)
    if snapshot.soc is not None and snapshot.soc <= limits.low_soc:
        active.append(t.alert_low_soc(f"{limits.low_soc:g}", format_soc(snapshot.soc)))
    if snapshot.load_power is not None and snapshot.load_power >= limits.high_load_w:
        active.append(t.alert_deye_high_load(name, int(round(snapshot.load_power)), f"{limits.high_load_w:g}"))
    if limits.battery_temp_c is not None and snapshot.battery_temp is not None and snapshot.battery_temp >= limits.battery_temp_c:
        active.append(t.alert_deye_hot(name, f"{snapshot.battery_temp:g}", f"{limits.battery_temp_c:g}"))
    for _key, text in snapshot.errors or []:
        active.append(t.alert_deye_error(name, text))
    return active
