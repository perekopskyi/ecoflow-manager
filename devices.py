"""Device providers: one per device type, same interface for the bot.

A device record lives in a chat subscription:

- ``{"type": "ecoflow", "source": "env"}`` or with ``access_key``,
  ``secret_key``, ``sn`` when ``source`` is ``user``;
- ``{"type": "deye", "source": "env"}`` or with ``app_id``, ``app_secret``,
  ``email``, ``password_sha256``, ``sn``, ``station_id``, ``name``.

Records with ``source: env`` read their credentials from the environment.
"""

import logging
import os
import time
from dataclasses import asdict, fields

import dashboard
import deye_dashboard
import texts as t
from deye_client import DeyeClient
from ecoflow_client import DEFAULT_SN, EcoflowClient

log = logging.getLogger(__name__)

DEYE_ERRORS_SECONDS = 300
DEYE_HISTORY_SECONDS = 900
DEYE_ALERT_WINDOW_SECONDS = 7 * 24 * 3600


def _env_float(name, default):
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        return float(raw)
    except ValueError:
        return default


class EcoflowProvider:
    type = "ecoflow"
    title = "EcoFlow"

    def __init__(self, low_soc=20, poll_seconds=15):
        self.low_soc = low_soc
        self.poll_seconds = poll_seconds

    @classmethod
    def from_env(cls):
        return cls(
            low_soc=_env_float("ECOFLOW_LOW_SOC", 20),
            poll_seconds=_env_float("ECOFLOW_POLL_SECONDS", 15),
        )

    @staticmethod
    def env_configured():
        return bool(os.environ.get("ECOFLOW_ACCESS_KEY") and os.environ.get("ECOFLOW_SECRET_KEY"))

    @staticmethod
    def sn(device):
        if device.get("source") == "user":
            return device.get("sn") or ""
        return (os.environ.get("ECOFLOW_SN") or DEFAULT_SN).split()[0]

    def key(self, device):
        return f"{self.type}:{self.sn(device)}"

    def client(self, device):
        if device.get("source") == "user":
            return EcoflowClient(device["access_key"], device["secret_key"], device["sn"])
        return EcoflowClient.from_env()

    def name(self, device, snapshot=None):
        if snapshot is not None:
            return snapshot.product_name
        return f"EcoFlow {self.sn(device)}"

    def fetch(self, device):
        return dashboard.fetch_snapshot(self.client(device))

    def ok(self, snapshot):
        return snapshot.ok

    def error(self, snapshot):
        return snapshot.error

    render = staticmethod(dashboard.render)
    battery_text = staticmethod(dashboard.battery_text)
    power_text = staticmethod(dashboard.power_text)
    grid_text = staticmethod(dashboard.grid_text)

    def new_state(self):
        return dashboard.AlertState()

    def state_to_dict(self, state):
        return asdict(state)

    def state_from_dict(self, data):
        names = {item.name for item in fields(dashboard.AlertState)}
        return dashboard.AlertState(**{key: value for key, value in (data or {}).items() if key in names})

    def transitions(self, previous, snapshot, now):
        return dashboard.transition_alerts(previous, snapshot, self.low_soc)

    def charge_restart(self, previous, state):
        return dashboard.charge_restart(previous, state)

    def active_conditions(self, snapshot):
        return dashboard.active_conditions(snapshot, self.low_soc)

    def settings_text(self):
        return t.ecoflow_settings(self.low_soc)


class DeyeProvider:
    type = "deye"
    title = "Deye"

    def __init__(self, limits=None, poll_seconds=120, capacity_kwh=deye_dashboard.DEFAULT_CAPACITY_KWH, clock=time.time):
        self.limits = limits or deye_dashboard.DeyeLimits()
        self.poll_seconds = poll_seconds
        self.capacity_kwh = capacity_kwh
        self.clock = clock
        self._aux = {}

    @classmethod
    def from_env(cls):
        temp = os.environ.get("DEYE_BATTERY_TEMP_WARN_C", "").strip()
        limits = deye_dashboard.DeyeLimits(
            low_soc=_env_float("DEYE_LOW_SOC", 40),
            full_soc=_env_float("DEYE_FULL_SOC", 100),
            high_load_w=_env_float("DEYE_HIGH_LOAD_W", 4000),
            battery_temp_c=_env_float("DEYE_BATTERY_TEMP_WARN_C", 0) if temp else None,
            cooldown_seconds=_env_float("ALERT_COOLDOWN_SECONDS", 600),
        )
        return cls(
            limits=limits,
            poll_seconds=_env_float("DEYE_POLL_SECONDS", 120),
            capacity_kwh=_env_float("DEYE_BATTERY_KWH", deye_dashboard.DEFAULT_CAPACITY_KWH),
        )

    @staticmethod
    def env_configured():
        return all(
            os.environ.get(name)
            for name in ("DEYE_APP_ID", "DEYE_APP_SECRET", "DEYE_EMAIL", "DEYE_PASSWORD", "DEYE_SN")
        )

    @staticmethod
    def sn(device):
        if device.get("source") == "user":
            return device.get("sn") or ""
        return os.environ.get("DEYE_SN", "").strip()

    def key(self, device):
        return f"{self.type}:{self.sn(device)}"

    def client(self, device):
        if device.get("source") == "user":
            return DeyeClient(
                device["app_id"],
                device["app_secret"],
                device["email"],
                device["password_sha256"],
                base_url=os.environ.get("DEYE_API_BASE_URL", "").strip() or None,
            )
        return DeyeClient.from_env()

    def name(self, device, snapshot=None):
        if snapshot is not None:
            return snapshot.name
        if device.get("source") == "user" and device.get("name"):
            return device["name"]
        return os.environ.get("DEYE_NAME", "").strip() or f"Deye {self.sn(device)}"

    def _aux_for(self, device):
        return self._aux.setdefault(self.key(device), {})

    def _station_id(self, client, device, aux):
        station_id = device.get("station_id") or aux.get("station_id")
        if station_id is None:
            station_id = client.find_station_id(self.sn(device))
            aux["station_id"] = station_id
        return station_id

    def _errors(self, client, sn, aux, now):
        if now - aux.get("errors_at", 0) < DEYE_ERRORS_SECONDS:
            return aux.get("errors")
        try:
            response = client.device_alerts(sn, now - DEYE_ALERT_WINDOW_SECONDS, now)
        except Exception as exc:
            log.warning("Deye %s: alert list failed: %s", sn, exc)
            return aux.get("errors")
        aux["errors"] = deye_dashboard.active_errors(response.alertList)
        aux["errors_at"] = now
        return aux["errors"]

    def fetch(self, device):
        sn = self.sn(device)
        name = self.name(device)
        aux = self._aux_for(device)
        now = self.clock()
        try:
            client = self.client(device)
            latest = None
            for item in client.device_latest([sn]).deviceDataList:
                if item.deviceSn in (None, sn):
                    latest = item
                    break
            station = None
            try:
                station_id = self._station_id(client, device, aux)
                if station_id is not None:
                    station = client.station_latest(station_id)
            except Exception as exc:
                log.warning("Deye %s: station data failed: %s", sn, exc)
            if latest is None and station is None:
                raise RuntimeError(t.DEYE_NO_DATA)
            errors = self._errors(client, sn, aux, now)
        except Exception as exc:
            return deye_dashboard.snapshot_from_data(sn, name=name, error=str(exc))
        return deye_dashboard.snapshot_from_data(
            sn,
            latest=latest,
            station=station,
            errors=errors,
            name=name,
            capacity_kwh=self.capacity_kwh,
        )

    def today_text(self, device, snapshot):
        """Daily totals, cached for 15 minutes. Makes an API call when stale."""
        aux = self._aux_for(device)
        now = self.clock()
        if now - aux.get("history_at", 0) >= DEYE_HISTORY_SECONDS or "history" not in aux:
            history = self.client(device).device_history_day(self.sn(device), dashboard.local_now().date())
            aux["history"] = history
            aux["history_at"] = now
        return deye_dashboard.today_text(snapshot, aux["history"])

    def ok(self, snapshot):
        return snapshot.ok

    def error(self, snapshot):
        return snapshot.error

    render = staticmethod(deye_dashboard.render)
    battery_text = staticmethod(deye_dashboard.battery_text)
    power_text = staticmethod(deye_dashboard.power_text)
    grid_text = staticmethod(deye_dashboard.grid_text)

    def new_state(self):
        return deye_dashboard.DeyeAlertState()

    def state_to_dict(self, state):
        return state.to_dict()

    def state_from_dict(self, data):
        return deye_dashboard.DeyeAlertState.from_dict(data)

    def transitions(self, previous, snapshot, now):
        return deye_dashboard.transition_alerts(previous, snapshot, self.limits, now)

    def charge_restart(self, previous, state):
        return False

    def active_conditions(self, snapshot):
        return deye_dashboard.active_conditions(snapshot, self.limits)

    def settings_text(self):
        limits = self.limits
        return t.deye_settings(
            limits.low_soc,
            limits.full_soc,
            limits.high_load_w,
            limits.battery_temp_c,
            self.poll_seconds,
        )


def build_providers():
    return {provider.type: provider for provider in (EcoflowProvider.from_env(), DeyeProvider.from_env())}
