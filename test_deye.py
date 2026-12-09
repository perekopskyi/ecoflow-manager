"""Deye client, snapshot, text and alerts. No network, no real keys.

Sample payloads follow the Swagger spec. The dataList keys are the
candidates in deye_dashboard.KEYS; replace them with real ones from
``python deye_probe.py latest`` once the account is connected.
"""

import json
from datetime import datetime
from pathlib import Path

import pytest
import requests

import deye_client
import deye_dashboard as dd
import deye_schemas as schemas
from deye_client import DeyeAuthError, DeyeClient, DeyeError, hash_password

NOW = datetime(2026, 12, 9, 15, 30, 0)
OK = {"code": "1000000", "msg": "success", "success": True, "requestId": "r"}


class FakeResponse:
    def __init__(self, status_code=200, payload=None):
        self.status_code = status_code
        self._payload = payload

    def json(self):
        if isinstance(self._payload, Exception):
            raise self._payload
        return self._payload


class FakeSession:
    def __init__(self, routes):
        self.routes = routes
        self.calls = []

    def post(self, url, json=None, params=None, headers=None, timeout=None):
        path = url.split("deyecloud.com", 1)[1]
        self.calls.append({"path": path, "json": json, "params": params, "headers": headers})
        handler = self.routes[path]
        result = handler(self.calls[-1]) if callable(handler) else handler
        if isinstance(result, list):
            return result.pop(0)
        return result


def token_ok(token="T1", expires="5184000"):
    return FakeResponse(payload={**OK, "accessToken": token, "expiresIn": expires, "tokenType": "bearer"})


def make_client(session, clock=lambda: 1000.0):
    deye_client.clear_token_cache()
    return DeyeClient("app", "secret", "me@example.com", hash_password("pw"), session=session, sleep=lambda _s: None, clock=clock)


def latest_payload(points, state=1, sn="2609075329"):
    return {
        **OK,
        "deviceDataList": [
            {
                "deviceSn": sn,
                "deviceType": "INVERTER",
                "deviceState": state,
                "collectionTime": 1765287000,
                "dataList": [{"key": key, "value": value, "unit": ""} for key, value in points.items()],
            }
        ],
    }


def sample_points(**overrides):
    points = {
        "SOC": "85",
        "BatteryVoltage": "52.4",
        "BatteryCurrent": "-8.6",
        "BatteryPower": "450",
        "BMSTemperature": "24",
        "GridVoltageL1L2": "231",
        "GridFrequency": "50.01",
        "TotalGridPower": "0",
        "TotalConsumptionPower": "720",
        "LoadVoltageL1L2": "230",
        "ACOutputFrequencyR": "50",
        "AC Temperature": "41",
    }
    points.update(overrides)
    return points


# -- client ---------------------------------------------------------------


def test_password_is_sha256_hex():
    assert hash_password("pw") == "30c952fab122c3f9759f02a6d95c3758b246b4fee239957b2d4fee46e26170c4"


def test_token_request_and_cache():
    session = FakeSession(
        {
            "/v1.0/account/token": [token_ok()],
            "/v1.0/device/latest": lambda _call: FakeResponse(payload=latest_payload(sample_points())),
        }
    )
    client = make_client(session)
    client.device_latest(["2609075329"])
    client.device_latest(["2609075329"])
    token_call = session.calls[0]
    assert token_call["params"] == {"appId": "app"}
    assert token_call["json"] == {"appSecret": "secret", "email": "me@example.com", "password": hash_password("pw")}
    paths = [call["path"] for call in session.calls]
    assert paths.count("/v1.0/account/token") == 1
    assert session.calls[1]["headers"] == {"authorization": "Bearer T1"}


def test_token_is_renewed_before_expiry():
    now = [1000.0]
    session = FakeSession(
        {
            "/v1.0/account/token": [token_ok("T1", "600"), token_ok("T2", "600")],
            "/v1.0/station/latest": lambda _call: FakeResponse(payload={**OK, "batterySOC": 50}),
        }
    )
    client = make_client(session, clock=lambda: now[0])
    client.station_latest(1)
    now[0] += 400  # inside the 5-minute margin of a 600 s token
    client.station_latest(1)
    assert session.calls[-1]["headers"] == {"authorization": "Bearer T2"}


def test_rejected_token_logs_in_again_once():
    session = FakeSession(
        {
            "/v1.0/account/token": [token_ok("T1"), token_ok("T2")],
            "/v1.0/station/latest": [FakeResponse(401), FakeResponse(payload={**OK, "batterySOC": 50})],
        }
    )
    client = make_client(session)
    assert client.station_latest(1).batterySOC == 50
    assert session.calls[-1]["headers"] == {"authorization": "Bearer T2"}


def test_api_error_message_has_no_secrets():
    session = FakeSession(
        {"/v1.0/account/token": FakeResponse(payload={"code": "2101006", "msg": "appSecret incorrect", "success": False})}
    )
    client = make_client(session)
    with pytest.raises(DeyeError) as info:
        client.token()
    text = str(info.value)
    assert "2101006" in text
    assert "secret" not in text.replace("appSecret", "")
    assert hash_password("pw") not in text


def test_network_errors_are_retried_with_backoff():
    sleeps = []

    def flaky(_call):
        if len(sleeps) < 2:
            raise requests.ConnectionError("boom")
        return token_ok()

    class Session(FakeSession):
        def post(self, url, **kwargs):
            self.calls.append(kwargs)
            return flaky(kwargs)

    deye_client.clear_token_cache()
    client = DeyeClient("app", "s", "e", "h", session=Session({}), sleep=sleeps.append)
    assert client.token() == "T1"
    assert sleeps == [1.0, 2.0]


def test_server_errors_give_up_after_retries():
    session = FakeSession({"/v1.0/account/token": lambda _call: FakeResponse(503)})
    client = make_client(session)
    with pytest.raises(DeyeError, match="HTTP 503"):
        client.token()
    assert len(session.calls) == 3


def test_invalid_response_shape_is_rejected():
    session = FakeSession(
        {
            "/v1.0/account/token": [token_ok()],
            "/v1.0/device/latest": FakeResponse(payload={**OK, "deviceDataList": "oops"}),
        }
    )
    with pytest.raises(DeyeError, match="некоректна відповідь"):
        make_client(session).device_latest(["x"])


def test_auth_error_type_for_token_messages():
    session = FakeSession(
        {
            "/v1.0/account/token": [token_ok(), token_ok()],
            "/v1.0/station/latest": lambda _call: FakeResponse(payload={"success": False, "msg": "token expired", "code": "x"}),
        }
    )
    with pytest.raises(DeyeAuthError):
        make_client(session).station_latest(1)


def test_list_devices_walks_stations():
    session = FakeSession(
        {
            "/v1.0/account/token": [token_ok()],
            "/v1.0/station/list": FakeResponse(payload={**OK, "stationList": [{"id": 5, "name": "Дім"}], "total": 1}),
            "/v1.0/station/device": FakeResponse(
                payload={
                    **OK,
                    "deviceListItems": [
                        {"deviceSn": "2609075329", "deviceType": "INVERTER"},
                        {"deviceSn": "1579057641", "deviceType": "COLLECTOR"},
                    ],
                }
            ),
        }
    )
    found = make_client(session).list_devices()
    assert [(station.id, device.deviceSn) for station, device in found] == [(5, "2609075329"), (5, "1579057641")]
    assert session.calls[-1]["json"]["stationIds"] == [5]


# -- snapshot and text ------------------------------------------------------


def snapshot(points=None, state=1, station=None, errors=None):
    item = schemas.DeviceLatest.model_validate(latest_payload(sample_points() if points is None else points, state)).deviceDataList[0]
    return dd.snapshot_from_data("2609075329", latest=item, station=station, errors=errors, name="Deye Дім", updated_at=NOW)


def test_snapshot_normalizes_values():
    snap = snapshot()
    assert snap.online is True
    assert snap.soc == 85
    assert snap.energy_kwh == pytest.approx(8.704)
    assert snap.battery_state == "розряд"
    assert snap.grid_present is True
    assert snap.load_power == 720
    assert snap.inverter_temp == 41


def test_missing_values_stay_none_not_zero():
    snap = snapshot({"SOC": "60"})
    assert snap.load_power is None
    assert snap.grid_present is None
    assert snap.battery_temp is None
    text = dd.render(snap)
    assert "🏠 Навантаження: —" in text
    assert "🔌 Мережа: невідомо" in text


def test_station_latest_fills_gaps():
    station = schemas.StationLatest(batterySOC=70, consumptionPower=300, chargePower=500, dischargePower=0)
    snap = snapshot({}, station=station)
    assert snap.soc == 70
    assert snap.load_power == 300
    assert snap.battery_state == "заряд"


def test_offline_state():
    assert snapshot(state=3).online is False
    assert snapshot(state=2).online is True


def test_render_full_dashboard():
    text = dd.render(snapshot(errors=[("F13|1", "F13 Grid lost")]))
    assert text.startswith("⚡ Deye Дім\n🟢 онлайн")
    assert "85% · 8.70 кВт·год" in text
    assert "🔋" * 8 + "🪫" * 2 in text or "🔋" * 9 + "🪫" in text
    assert "🔋 Батарея: розряд · 450 Вт · 52.4 В · -8.6 А · 24 °C" in text
    assert "🏠 Навантаження: 720 Вт · 230 В · 50.0 Гц" in text
    assert "🔌 Мережа: є · 231 В · 50.0 Гц · імпорт 0 Вт" in text
    assert "🌡 Інвертор: 41 °C" in text
    assert "⚠️ Помилки: F13 Grid lost" in text
    assert "🕐 15:30:00" in text


def test_render_error():
    snap = dd.snapshot_from_data("SN", name="Deye", error="HTTP 503", updated_at=NOW)
    text = dd.render(snap)
    assert "⚠️ Не вдалося отримати дані" in text
    assert "HTTP 503" in text


FIXTURES = Path(__file__).parent / "fixtures"


def fixture(name):
    return json.loads((FIXTURES / f"deye_{name}.json").read_text(encoding="utf-8"))


def test_real_device_response():
    """Captured from the SUN-5K-SG06LP1-EU on 2026-12-09: grid on, battery discharging."""
    item = schemas.DeviceLatest.model_validate(fixture("latest")).deviceDataList[0]
    station = schemas.StationLatest.model_validate(fixture("station"))
    snap = dd.snapshot_from_data("2609075329", latest=item, station=station, errors=[], name="Deye", updated_at=NOW)
    assert snap.online is True
    assert snap.soc == 93
    assert snap.battery_voltage == 52.5
    assert snap.battery_current == 12.32
    assert snap.battery_power == 646
    assert snap.battery_state == "розряд"
    assert snap.battery_temp == 22
    assert snap.grid_voltage == 220.4
    assert snap.grid_present is True
    assert snap.grid_frequency == 50.02
    assert snap.grid_power == 20
    assert snap.load_power == 634
    assert snap.load_voltage == 222.3
    assert snap.load_frequency == 50
    assert snap.inverter_temp == 37.5  # AC Temperature, not the bogus DC one
    text = dd.render(snap)
    assert "93% · 9.52 кВт·год" in text
    assert "🔋 Батарея: розряд · 646 Вт · 52.5 В · 12.3 А · 22 °C" in text
    assert "🏠 Навантаження: 634 Вт · 222 В · 50.0 Гц" in text
    assert "🔌 Мережа: є · 220 В · 50.0 Гц · імпорт 20 Вт" in text


def test_inverter_output_voltage_is_not_grid_voltage():
    """During an outage the AC output stays at ~220 V; grid presence must ignore it."""
    payload = fixture("latest")
    for point in payload["deviceDataList"][0]["dataList"]:
        if point["key"] == "GridVoltageL1L2":
            point["value"] = "0.00"
    item = schemas.DeviceLatest.model_validate(payload).deviceDataList[0]
    snap = dd.snapshot_from_data("2609075329", latest=item, name="Deye", updated_at=NOW)
    assert snap.grid_present is False


def test_today_text_uses_ukrainian_labels():
    history = schemas.DeviceHistory.model_validate(fixture("today"))
    text = dd.today_text(snapshot(), history)
    assert "🏠 Спожито: 2.00 кВт·год" in text
    assert "🔌 З мережі: 6.30 кВт·год" in text
    assert "🔋 Заряджено: 4.60 кВт·год" in text
    assert "🪫 Розряджено: 0.30 кВт·год" in text
    assert "Production" not in text
    assert "Generator" not in text


def test_today_text_empty():
    text = dd.today_text(snapshot(), schemas.DeviceHistory.model_validate({**OK, "dataList": []}))
    assert "Deye не повернув статистику за сьогодні." in text


# -- alerts -----------------------------------------------------------------


LIMITS = dd.DeyeLimits(low_soc=40, full_soc=100, high_load_w=4000, battery_temp_c=45, cooldown_seconds=600)


def run(states, start=None, now=0):
    state = start or dd.DeyeAlertState()
    out = []
    for index, snap in enumerate(states):
        alerts, state = dd.transition_alerts(state, snap, LIMITS, now + index * 120)
        out.append(alerts)
    return out, state


def test_first_sample_only_records():
    alerts, state = run([snapshot(sample_points(SOC="30"))])
    assert alerts == [[]]
    assert state.low is True


def test_low_battery_alert_with_hysteresis_and_recovery():
    alerts, _state = run(
        [
            snapshot(sample_points(SOC="45")),
            snapshot(sample_points(SOC="40")),
            snapshot(sample_points(SOC="39")),
            snapshot(sample_points(SOC="42")),
            snapshot(sample_points(SOC="46")),
        ]
    )
    assert alerts[1] == ["⚠️ Заряд нижче 40%: зараз 40%"]
    assert alerts[2] == []
    assert alerts[3] == []
    assert alerts[4] == ["✅ Заряд знову вище 40%: зараз 46%"]


def test_full_charge_alert_once():
    alerts, _state = run(
        [
            snapshot(sample_points(SOC="98")),
            snapshot(sample_points(SOC="100")),
            snapshot(sample_points(SOC="100")),
            snapshot(sample_points(SOC="99")),
        ]
    )
    assert alerts[1] == ["🔋 Deye Дім: батарея заряджена (100%)"]
    assert alerts[2:] == [[], []]


def test_grid_and_online_transitions():
    alerts, _state = run(
        [
            snapshot(),
            snapshot(sample_points(GridVoltageL1L2="0")),
            snapshot(sample_points(GridVoltageL1L2="0"), state=3),
            snapshot(),
        ]
    )
    assert alerts[1] == ["🕯 Світло вийшло з чату!"]
    assert alerts[2] == ["🔴 Deye Дім офлайн"]
    assert alerts[3] == ["🟢 Deye Дім знову онлайн", "💡 Світло в будівлі!"]


def test_missing_data_raises_no_alert():
    _alerts, state = run([snapshot()])
    failed = dd.snapshot_from_data("SN", name="Deye", error="timeout")
    alerts, same = dd.transition_alerts(state, failed, LIMITS, 999)
    assert alerts == []
    assert same is state
    alerts, state = dd.transition_alerts(state, snapshot({"SOC": "85"}), LIMITS, 1000)
    assert alerts == []
    assert state.grid_present is True


def test_high_load_needs_two_cycles_and_recovers():
    alerts, _state = run(
        [
            snapshot(),
            snapshot(sample_points(TotalConsumptionPower="4100")),
            snapshot(sample_points(TotalConsumptionPower="4200")),
            snapshot(sample_points(TotalConsumptionPower="3800")),
            snapshot(sample_points(TotalConsumptionPower="3500")),
        ]
    )
    assert alerts[1] == []
    assert alerts[2] == ["🔥 Deye Дім: велике навантаження 4200 Вт (поріг 4000 Вт)"]
    assert alerts[3] == []
    assert alerts[4] == ["✅ Deye Дім: навантаження знизилось до 3500 Вт"]


def test_high_load_cooldown_suppresses_repeat_and_its_recovery():
    high = snapshot(sample_points(TotalConsumptionPower="4500"))
    low = snapshot(sample_points(TotalConsumptionPower="1000"))
    alerts, _state = run([low, high, high, low, high, high, low])
    assert len(alerts[2]) == 1
    assert len(alerts[3]) == 1
    assert alerts[5] == []  # 360 s after the first alert, inside the 600 s cooldown
    assert alerts[6] == []


def test_battery_temperature():
    alerts, _state = run(
        [
            snapshot(),
            snapshot(sample_points(BMSTemperature="46")),
            snapshot(sample_points(BMSTemperature="44")),
            snapshot(sample_points(BMSTemperature="42")),
        ]
    )
    assert alerts[1] == ["🌡 Deye Дім: батарея нагрілась до 46 °C (поріг 45 °C)"]
    assert alerts[2] == []
    assert alerts[3] == ["✅ Deye Дім: температура батареї в нормі, 42 °C"]


def test_new_inverter_error_and_clear():
    alerts, _state = run(
        [
            snapshot(errors=[]),
            snapshot(errors=[("F13|1", "F13 Grid lost")]),
            snapshot(errors=None),
            snapshot(errors=[("F13|1", "F13 Grid lost")]),
            snapshot(errors=[]),
        ]
    )
    assert alerts[1] == ["❗ Deye Дім: помилка інвертора — F13 Grid lost"]
    assert alerts[2] == []
    assert alerts[3] == []
    assert alerts[4] == ["✅ Deye Дім: помилка зникла — F13 Grid lost"]


def test_alert_state_round_trips_through_json():
    _alerts, state = run([snapshot(), snapshot(errors=[("F13|1", "F13")])])
    restored = dd.DeyeAlertState.from_dict(state.to_dict())
    assert restored == state
    alerts, _next = dd.transition_alerts(restored, snapshot(errors=[("F13|1", "F13")]), LIMITS, 10_000)
    assert alerts == []


def test_active_errors_keep_open_only():
    items = schemas.DeviceAlerts.model_validate(
        {
            **OK,
            "alertList": [
                {"alertCode": "F13", "alertName": "Grid lost", "alertStartTime": 1, "status": 1},
                {"alertCode": "F20", "alertName": "Old", "alertStartTime": 2, "status": 0},
            ],
        }
    ).alertList
    assert dd.active_errors(items) == [("F13|1", "F13 Grid lost")]
