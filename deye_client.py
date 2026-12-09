"""Deye Cloud OpenAPI client (read-only).

Endpoints and fields follow the Swagger spec at
https://eu1-developer.deyecloud.com/v2/api-docs:

- POST /v1.0/account/token?appId=...  body {appSecret, email, password}
  where password is the SHA-256 hex digest of the account password.
- Every other call sends the header ``authorization: Bearer <token>``.
- Each response carries ``code``, ``msg``, ``requestId`` and ``success``.
  ``success: false`` is an error.

Tokens are cached in memory per account. There is no documented refresh
call we rely on: when a token expires or is rejected we log in again.
Error messages never contain keys, passwords or tokens.
"""

import hashlib
import logging
import os
import threading
import time
from datetime import date

import requests
from pydantic import ValidationError

import deye_schemas as schemas

BASE_URL = "https://eu1-developer.deyecloud.com"
TOKEN_MARGIN_SECONDS = 300
DEFAULT_TOKEN_SECONDS = 3600
RETRY_STATUSES = {429, 500, 502, 503, 504}
AUTH_STATUSES = {401, 403}

log = logging.getLogger(__name__)

_tokens = {}
_tokens_lock = threading.Lock()


class DeyeError(Exception):
    def __init__(self, message, code=None):
        super().__init__(message)
        self.code = code


class DeyeAuthError(DeyeError):
    pass


def hash_password(password):
    return hashlib.sha256(password.encode("utf-8")).hexdigest()


def clear_token_cache():
    with _tokens_lock:
        _tokens.clear()


def _looks_like_auth_error(message):
    lowered = (message or "").lower()
    return "token" in lowered or "auth" in lowered or "login" in lowered


class DeyeClient:
    def __init__(
        self,
        app_id,
        app_secret,
        email,
        password_sha256,
        base_url=BASE_URL,
        timeout=30,
        retries=3,
        session=None,
        sleep=time.sleep,
        clock=time.time,
    ):
        self.app_id = app_id
        self.app_secret = app_secret
        self.email = email
        self.password_sha256 = password_sha256
        self.base_url = (base_url or BASE_URL).rstrip("/")
        self.timeout = timeout
        self.retries = max(1, retries)
        self.session = session or requests
        self.sleep = sleep
        self.clock = clock

    @classmethod
    def from_env(cls):
        password = os.environ.get("DEYE_PASSWORD", "")
        return cls(
            os.environ["DEYE_APP_ID"],
            os.environ["DEYE_APP_SECRET"],
            os.environ["DEYE_EMAIL"],
            hash_password(password) if password else "",
            base_url=os.environ.get("DEYE_API_BASE_URL", "").strip() or BASE_URL,
        )

    # -- transport -------------------------------------------------------

    @property
    def _cache_key(self):
        return (self.base_url, self.app_id, self.email)

    def _http(self, path, body, params=None, headers=None):
        """POST with retries on network errors, 429 and 5xx. Returns parsed JSON."""
        url = f"{self.base_url}{path}"
        delay = 1.0
        for attempt in range(1, self.retries + 1):
            try:
                response = self.session.post(
                    url,
                    json=body,
                    params=params,
                    headers=headers or {},
                    timeout=self.timeout,
                )
            except (requests.ConnectionError, requests.Timeout) as exc:
                if attempt == self.retries:
                    raise DeyeError(f"мережа недоступна ({type(exc).__name__})") from None
                log.warning("Deye %s: network error, retry %s", path, attempt)
                self.sleep(delay)
                delay *= 2
                continue
            status = response.status_code
            if status in AUTH_STATUSES:
                raise DeyeAuthError(f"HTTP {status}", code=status)
            if status in RETRY_STATUSES and attempt < self.retries:
                log.warning("Deye %s: HTTP %s, retry %s", path, status, attempt)
                self.sleep(delay)
                delay *= 2
                continue
            if status >= 400:
                raise DeyeError(f"HTTP {status}", code=status)
            try:
                return response.json()
            except ValueError:
                raise DeyeError("відповідь не є JSON") from None
        raise DeyeError("вичерпано спроби")

    @staticmethod
    def _parse(model, payload, path):
        try:
            parsed = model.model_validate(payload)
        except ValidationError:
            log.warning("Deye %s: unexpected response shape", path)
            raise DeyeError("некоректна відповідь API") from None
        if parsed.success is False:
            message = parsed.msg or "помилка API"
            error = DeyeAuthError if _looks_like_auth_error(message) else DeyeError
            raise error(f"{message} (code {parsed.code})", code=parsed.code)
        return parsed

    # -- auth ------------------------------------------------------------

    def token(self, force=False):
        now = self.clock()
        with _tokens_lock:
            cached = _tokens.get(self._cache_key)
        if cached and not force and cached[1] - TOKEN_MARGIN_SECONDS > now:
            return cached[0]
        path = "/v1.0/account/token"
        payload = self._http(
            path,
            {
                "appSecret": self.app_secret,
                "email": self.email,
                "password": self.password_sha256,
            },
            params={"appId": self.app_id},
        )
        if isinstance(payload, dict) and isinstance(payload.get("data"), dict):
            payload = {**payload, **payload["data"]}
        parsed = self._parse(schemas.TokenResponse, payload, path)
        if not parsed.accessToken:
            raise DeyeAuthError("Deye не видав токен")
        try:
            lifetime = float(parsed.expiresIn)
        except (TypeError, ValueError):
            lifetime = DEFAULT_TOKEN_SECONDS
        with _tokens_lock:
            _tokens[self._cache_key] = (parsed.accessToken, now + lifetime)
        return parsed.accessToken

    def _call(self, model, path, body):
        """Authorized call. Logs in again once if the token is rejected."""
        for attempt in (1, 2):
            headers = {"authorization": f"Bearer {self.token(force=attempt == 2)}"}
            try:
                return self._parse(model, self._http(path, body, headers=headers), path)
            except DeyeAuthError:
                if attempt == 2:
                    raise
                log.info("Deye %s: token rejected, logging in again", path)
        raise DeyeError("unreachable")

    # -- endpoints -------------------------------------------------------

    def station_list(self, page=1, size=50):
        return self._call(schemas.StationList, "/v1.0/station/list", {"page": page, "size": size})

    def station_devices(self, station_ids, page=1, size=50):
        return self._call(
            schemas.StationDevices,
            "/v1.0/station/device",
            {"stationIds": list(station_ids)[:10], "page": page, "size": size},
        )

    def device_latest(self, sns):
        return self._call(schemas.DeviceLatest, "/v1.0/device/latest", {"deviceList": list(sns)[:10]})

    def station_latest(self, station_id):
        return self._call(schemas.StationLatest, "/v1.0/station/latest", {"stationId": station_id})

    def device_alerts(self, sn, start_ts, end_ts, size=100):
        return self._call(
            schemas.DeviceAlerts,
            "/v1.0/device/alertList",
            {
                "deviceSn": sn,
                "startTimestamp": int(start_ts),
                "endTimestamp": int(end_ts),
                "page": 1,
                "size": size,
            },
        )

    def device_history_day(self, sn, day=None):
        """Daily totals (granularity 2) for one day."""
        day_text = (day or date.today()).isoformat()
        return self._call(
            schemas.DeviceHistory,
            "/v1.0/device/history",
            {"deviceSn": sn, "granularity": 2, "startAt": day_text, "endAt": day_text},
        )

    def list_devices(self):
        """[(station, device)] across all stations of the account."""
        found = []
        for station in self.station_list().stationList:
            if station.id is None:
                continue
            for device in self.station_devices([station.id]).deviceListItems:
                if device.deviceSn:
                    found.append((station, device))
        return found

    def find_station_id(self, sn):
        for station, device in self.list_devices():
            if device.deviceSn == sn and station is not None:
                return station.id
        return None
