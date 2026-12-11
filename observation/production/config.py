"""Versioned, strict deployment settings with separate runtime credential loading."""

from __future__ import annotations

import ipaddress
import os
import re
import stat
from dataclasses import dataclass, replace
from pathlib import Path
from types import SimpleNamespace

from observation.config import ConfigError, read_json_config
from observation.dashboard.binding import deployment
from platform_adapters.configuration import PlatformConfig

HOST = re.compile(r"[A-Za-z0-9][A-Za-z0-9.-]{0,252}")


def _path(base, value, label):
    if not isinstance(value, str) or not value.strip() or "\0" in value or len(value) > 4096:
        raise ConfigError(f"{label} must be a filesystem path")
    return (base / value).absolute()


def _number(raw, name, default, minimum, maximum):
    value = raw.get(name, default)
    if type(value) is not int or not minimum <= value <= maximum:
        raise ConfigError(f"{name} must be an integer between {minimum} and {maximum}")
    return value


@dataclass(frozen=True)
class Deployment:
    source: Path
    profile_path: Path
    data_dir: Path
    ui_directory: Path | None
    bind: str
    port: int
    allowed_hosts: tuple[str, ...]
    health_host: str
    tls_cert: Path | None
    tls_key: Path | None
    health_ca: Path | None
    observe: bool
    shutdown_seconds: int
    minimum_free_bytes: int
    backup_max_age_hours: int
    requests_per_minute: int

    @classmethod
    def load(cls, source):
        source = Path(source).absolute()
        raw = read_json_config(source)
        fields = {
            "schema_version", "profile", "data_dir", "ui_directory", "bind", "port", "allowed_hosts",
            "health_host", "tls_cert", "tls_key", "health_ca", "observe", "shutdown_seconds",
            "minimum_free_bytes", "backup_max_age_hours", "requests_per_minute",
        }
        if not isinstance(raw, dict) or raw.keys() - fields:
            raise ConfigError("deployment contains an unknown field")
        if type(raw.get("schema_version")) is not int or raw["schema_version"] != 1:
            raise ConfigError("deployment schema_version must be 1")
        bind = raw.get("bind", "127.0.0.1")
        try:
            address = ipaddress.IPv4Address(bind)
        except (ValueError, TypeError):
            raise ConfigError("bind must be an IPv4 address") from None
        if not isinstance(bind, str) or bind != str(address):
            raise ConfigError("bind must be a canonical IPv4 address")
        hosts = raw.get("allowed_hosts", ["127.0.0.1", "localhost"])
        if (
            not isinstance(hosts, list) or not 1 <= len(hosts) <= 16
            or any(not isinstance(host, str) or HOST.fullmatch(host) is None for host in hosts)
        ):
            raise ConfigError("allowed_hosts must contain explicit hostnames or IPv4 addresses")
        health_host = raw.get("health_host", "127.0.0.1")
        if health_host not in hosts or health_host not in ("localhost", "127.0.0.1"):
            raise ConfigError("health_host must be an allowed loopback hostname")
        options = {}
        for name in ("ui_directory", "tls_cert", "tls_key", "health_ca"):
            options[name] = _path(source.parent, raw[name], name) if raw.get(name) is not None else None
        if bool(options["tls_cert"]) != bool(options["tls_key"]) or (
            not address.is_loopback and not options["tls_cert"]
        ):
            raise ConfigError("network binding requires TLS certificate and key")
        observe = raw.get("observe", False)
        if type(observe) is not bool:
            raise ConfigError("observe must be a boolean")
        return cls(
            source, _path(source.parent, raw.get("profile"), "profile"),
            _path(source.parent, raw.get("data_dir"), "data_dir"),
            **options, bind=bind, port=_number(raw, "port", 8765, 1, 65535),
            allowed_hosts=tuple(dict.fromkeys(hosts)), health_host=health_host, observe=observe,
            shutdown_seconds=_number(raw, "shutdown_seconds", 15, 3, 120),
            minimum_free_bytes=_number(raw, "minimum_free_bytes", 256 * 1024**2, 0, 2**50),
            backup_max_age_hours=_number(raw, "backup_max_age_hours", 48, 1, 8760),
            requests_per_minute=_number(raw, "requests_per_minute", 120, 30, 6000),
        )

    def profile(self):
        profile = PlatformConfig.parse(read_json_config(self.profile_path))
        media = replace(profile.media, directory=self.data_dir,
                        min_free_bytes=max(profile.media.min_free_bytes, self.minimum_free_bytes)) if profile.media else None
        notifications = replace(profile.notifications, database=self.data_dir / "outbox.sqlite3") if profile.notifications else None
        return replace(profile, media=media, notifications=notifications)

    def public_profile(self):
        raw = read_json_config(self.profile_path)
        PlatformConfig.parse(raw)
        if "media" in raw:
            raw["media"]["directory"] = "."
        if "notifications" in raw:
            raw["notifications"]["database"] = "outbox.sqlite3"
        return raw

    def prepare_data(self):
        self.data_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        mode = self.data_dir.lstat().st_mode
        if not stat.S_ISDIR(mode) or (os.name == "posix" and mode & 0o077):
            raise ConfigError("data directory must be private and cannot be a symlink")

    def credentials(self, environ):
        values = load_secrets(environ, {"OBS_DASHBOARD_USER", "OBS_DASHBOARD_PASSWORD"})
        arguments = SimpleNamespace(
            host=self.bind, require_auth=True, tls_cert=self.tls_cert, tls_key=self.tls_key,
            allowed_host=self.allowed_hosts, cors_origin=None,
        )
        return deployment(arguments, values)[0]


def load_secrets(environ, keys):
    values = {}
    for key in keys:
        value, filename = environ.get(key), environ.get(key + "_FILE")
        if filename and value is not None:
            raise ConfigError("choose either an environment value or a credential file")
        if filename:
            path = Path(filename)
            try:
                mode = path.lstat().st_mode
                if not stat.S_ISREG(mode) or (os.name == "posix" and mode & 0o077):
                    raise ConfigError("credential files must be private regular files")
                with path.open("rb") as source:
                    payload = source.read(4097)
                if len(payload) > 4096:
                    raise ConfigError("credential file exceeds size limit")
                value = payload.decode("utf-8").rstrip("\r\n")
            except (OSError, UnicodeError, ValueError):
                raise ConfigError("credential file is invalid or unavailable") from None
        if value is not None:
            if len(value) > 4096 or any(ord(char) < 32 for char in value):
                raise ConfigError("credential value is invalid")
            values[key] = value
    return values
