"""Pydantic models for Deye Cloud OpenAPI responses.

Field names come from the Swagger spec at
https://eu1-developer.deyecloud.com/v2/api-docs. Unknown fields are kept
(extra="allow") so that a new API field never breaks parsing.
"""

from pydantic import BaseModel, ConfigDict, Field


class _Model(BaseModel):
    model_config = ConfigDict(extra="allow", populate_by_name=True)


class Envelope(_Model):
    code: str | int | None = None
    msg: str | None = None
    success: bool | None = None
    requestId: str | None = None


class TokenResponse(Envelope):
    accessToken: str | None = None
    expiresIn: str | int | None = None


class Station(_Model):
    id: int | None = None
    name: str | None = None


class StationList(Envelope):
    stationList: list[Station] = Field(default_factory=list)
    total: int | None = None


class Device(_Model):
    deviceSn: str | None = None
    deviceType: str | None = None
    deviceState: int | None = None
    stationId: int | None = None
    productId: str | None = None


class StationDevices(Envelope):
    deviceListItems: list[Device] = Field(default_factory=list)
    total: int | None = None


class DataPoint(_Model):
    key: str | None = None
    value: str | float | int | None = None
    unit: str | None = None
    name: str | None = None


class DeviceLatestItem(_Model):
    deviceSn: str | None = None
    deviceType: str | None = None
    deviceState: int | None = None
    collectionTime: int | str | None = None
    dataList: list[DataPoint] = Field(default_factory=list)


class DeviceLatest(Envelope):
    deviceDataList: list[DeviceLatestItem] = Field(default_factory=list)


class StationLatest(Envelope):
    generationPower: float | None = None
    batterySOC: float | None = None
    batteryPower: float | None = None
    consumptionPower: float | None = None
    gridPower: float | None = None
    purchasePower: float | None = None
    wirePower: float | None = None
    chargePower: float | None = None
    dischargePower: float | None = None
    lastUpdateTime: str | int | float | None = None


class DeviceAlert(_Model):
    alertCode: str | int | None = None
    alertName: str | None = None
    alertStartTime: str | int | None = None
    alertEndTime: str | int | None = None
    level: str | int | None = None
    status: int | None = None


class DeviceAlerts(Envelope):
    alertList: list[DeviceAlert] = Field(default_factory=list)
    total: int | None = None


class HistoryItem(_Model):
    collectionTime: str | int | None = None
    itemList: list[DataPoint] = Field(default_factory=list)


class DeviceHistory(Envelope):
    dataList: list[HistoryItem] = Field(default_factory=list)
