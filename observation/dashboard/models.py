"""Public API schemas. Local paths, credentials and outbox internals are excluded."""

from typing import Generic, Literal, Optional, TypeVar

from pydantic import BaseModel, Field

T = TypeVar("T")


class Page(BaseModel, Generic[T]):
    items: list[T]
    total: int
    limit: int
    offset: int


class DetectionView(BaseModel):
    event_id: str
    sensor_id: str
    observed_at_utc_ms: Optional[int]
    confidence: Optional[float] = Field(None, ge=0, le=1)
    recording_id: Optional[str] = None
    recording_status: str = "unknown"


class RecordingView(BaseModel):
    recording_id: str
    event_id: str
    sensor_id: str
    camera_id: str
    started_at_utc_ms: Optional[int]
    ended_at_utc_ms: Optional[int]
    saved_at_utc_ms: Optional[int]
    recording_format: str
    file_size: int
    integrity: Literal["unchecked", "verified", "corrupt"] = "unchecked"
    preview_available: bool


class VerificationView(BaseModel):
    recording_id: str
    integrity: Literal["verified", "corrupt"]
    sha256: Optional[str] = None


class PreviewView(BaseModel):
    width: int
    height: int
    fps: int
    frames: list[str]


class NotificationView(BaseModel):
    notification_id: str
    event_id: str
    provider: str
    provider_type: str
    state: str
    attempts: int
    retry_count: int
    attempted_at_ms: Optional[int]
    delivered_at_ms: Optional[int]
    next_at_ms: Optional[int]
    last_failure: Optional[str]


class DeviceView(BaseModel):
    identifier: str
    role: str
    driver: Optional[str]
    status: str
    available: Optional[bool]
    hardware_verification: str
    event_types: list[str] = Field(default_factory=list)
    recording_supported: Optional[bool] = None
    connected: Optional[bool] = None


class ErrorView(BaseModel):
    timestamp: Optional[int]
    severity: str
    component: str
    error_code: str


class StorageView(BaseModel):
    used_bytes: int
    quota_bytes: int
    free_bytes: Optional[int]
    records: int
    corrupt_records: int


class ReconciliationView(BaseModel):
    passes: int = 0
    examined: int = 0
    reconciled: int = 0
    deferred: int = 0
    last_run_utc_ms: int = 0


class HealthView(BaseModel):
    status: Literal["ok", "degraded"]
    simulation: bool
    api_version: int = 1


class StatusView(BaseModel):
    simulation: bool
    engine_state: Optional[str]
    uptime_ms: int
    uptime_source: Literal["engine", "dashboard"]
    camera_available: Optional[bool]
    sensors_online: int
    sensors_total: int
    detection_count: int
    notification_counts: dict[str, int]
    storage: StorageView
    recent_errors: list[ErrorView]
    reconciliation: ReconciliationView


class ConfigView(BaseModel):
    platform: str
    simulation: bool
    read_only: bool = True
    sensor_ids: list[str]
    recording_duration_ms: int
    event_queue_capacity: int
    storage_quota_bytes: int
    outbox_capacity: Optional[int]
    providers: dict[str, str]
