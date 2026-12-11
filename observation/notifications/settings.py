"""Validate trusted provider settings and environment variable references."""

from __future__ import annotations

import re
import string
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType
from typing import Mapping

from observation.config import ConfigError
from observation.notifications.model import valid_id

ENV_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,127}")
HOST = re.compile(r"[A-Za-z0-9][A-Za-z0-9.-]{0,252}")
TEMPLATE_FIELDS = {"summary", "event_id", "sensor_id", "detected_at_utc", "recording_status", "recording_id"}
DEFAULT_TEMPLATE = (
    "{summary}\nUTC: {detected_at_utc}\nEvent: {event_id}\nSensor: {sensor_id}"
    "\nRecording: {recording_status}\nRecording ID: {recording_id}"
)


def _integer(raw, field_name, default, low, high):
    value = raw.get(field_name, default)
    if type(value) is not int or not low <= value <= high:
        raise ConfigError(f"notifications.{field_name} must be an integer from {low} to {high}")
    return value


def _env_names(raw, required, optional):
    fields = {}
    for key in required | (optional & raw.keys()):
        name = raw.get(key)
        if not isinstance(name, str) or ENV_NAME.fullmatch(name) is None:
            raise ConfigError(f"notifications provider requires a valid {key} environment variable name")
        fields[key] = name
    return fields


def _template(value):
    if not isinstance(value, str) or not 1 <= len(value) <= 2048:
        raise ConfigError("invalid Telegram message template")
    try:
        if any(
            field_name is not None and (field_name not in TEMPLATE_FIELDS or spec or conversion)
            for _, field_name, spec, conversion in string.Formatter().parse(value)
        ):
            raise ValueError
    except ValueError:
        raise ConfigError("invalid Telegram template fields") from None
    return value


@dataclass(frozen=True)
class ProviderSettings:
    provider_id: str
    kind: str
    minimum_interval_ms: int
    timeout_ms: int
    options: Mapping = field(repr=False)

    @classmethod
    def parse(cls, name, raw):
        if not valid_id(name) or not isinstance(raw, dict):
            raise ConfigError("invalid notification provider ID or settings")
        required, optional = {
            "mock": (set(), set()),
            "telegram": ({"token_env", "chat_id_env"}, {"template"}),
            "webhook": ({"url_env"}, {"secret_env"}),
            "mqtt": ({"host", "topic"}, {"port", "username_env", "password_env"}),
        }.get(raw.get("kind") if isinstance(raw.get("kind"), str) else "", (None, None))
        if required is None or raw.keys() - (required | optional | {"kind", "minimum_interval_ms", "timeout_ms"}):
            raise ConfigError("unknown notification provider kind or field")
        kind = raw["kind"]
        interval = _integer(raw, "minimum_interval_ms", 1000 if kind == "telegram" else 0, 0, 3600000)
        timeout = _integer(raw, "timeout_ms", 5000, 100, 30000)
        options = _env_names(
            raw, {key for key in required if key.endswith("_env")},
            {key for key in optional if key.endswith("_env")},
        )
        if kind == "telegram":
            options["template"] = _template(raw.get("template", DEFAULT_TEMPLATE))
        elif kind == "mqtt":
            host, topic = raw.get("host"), raw.get("topic")
            if not isinstance(host, str) or HOST.fullmatch(host) is None:
                raise ConfigError("MQTT host must be a hostname or IPv4 address")
            if (
                not isinstance(topic, str) or not 1 <= len(topic) <= 256
                or any(ord(char) < 32 or char in "+#" for char in topic)
            ):
                raise ConfigError("MQTT topic must be a fixed publish topic")
            if ("username_env" in options) != ("password_env" in options):
                raise ConfigError("configure both MQTT credential environment variables or neither")
            options.update(host=host, topic=topic, port=_integer(raw, "port", 8883, 1, 65535))
        return cls(name, kind, interval, timeout, MappingProxyType(options))


@dataclass(frozen=True)
class NotificationSettings:
    database: Path
    providers: tuple[ProviderSettings, ...]
    capacity: int
    database_bytes: int
    max_attempts: int
    retention_ms: int
    base_backoff_ms: int
    max_backoff_ms: int
    lease_ms: int
    poll_ms: int
    notify_failures: bool

    @classmethod
    def parse(cls, raw):
        if not isinstance(raw, dict) or raw.keys() - cls.__dataclass_fields__.keys():
            raise ConfigError("notifications must contain known outbox settings")
        path = raw.get("database")
        if not isinstance(path, str) or not path.strip() or "\0" in path or len(path) > 4096:
            raise ConfigError("notifications.database must be a filesystem path")
        providers = raw.get("providers")
        if not isinstance(providers, dict) or not 1 <= len(providers) <= 8:
            raise ConfigError("configure 1 to 8 notification providers")
        providers = tuple(ProviderSettings.parse(name, item) for name, item in providers.items())
        numbers = {}
        for key, default, low, high in (
            ("capacity", 512, 1, 10000), ("database_bytes", 8 * 1024**2, 128 * 1024, 128 * 1024**2),
            ("max_attempts", 5, 1, 32), ("retention_ms", 7 * 86400000, 1000, 366 * 86400000),
            ("base_backoff_ms", 1000, 1, 3600000), ("max_backoff_ms", 60000, 1, 86400000),
            ("lease_ms", 120000, 1000, 600000), ("poll_ms", 250, 10, 60000),
        ):
            numbers[key] = _integer(raw, key, default, low, high)
        if numbers["base_backoff_ms"] > numbers["max_backoff_ms"]:
            raise ConfigError("notifications.base_backoff_ms exceeds max_backoff_ms")
        if numbers["lease_ms"] <= 3 * max(provider.timeout_ms for provider in providers):
            raise ConfigError("notifications.lease_ms must exceed three provider timeouts")
        failures = raw.get("notify_failures", False)
        if type(failures) is not bool:
            raise ConfigError("notifications.notify_failures must be a boolean")
        return cls(Path(path), providers, **numbers, notify_failures=failures)
