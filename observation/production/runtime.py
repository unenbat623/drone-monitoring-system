"""Supervised CLI service entry points. Provider construction is local only."""

from __future__ import annotations

import base64
import importlib.metadata
import json
import os
import re
import signal
import ssl
from contextlib import contextmanager
from threading import Event as Signal, Thread
from urllib.request import HTTPSHandler, HTTPRedirectHandler, ProxyHandler, Request, build_opener

from observation.config import ConfigError
from observation.media.storage import RecordingStore, _locked, _regular
from observation.notifications.outbox import OutboxBusy, OutboxError, SQLiteOutbox
from observation.notifications.providers import MockProvider, ProviderSetupError, build_provider
from observation.notifications.reconcile import Reconciler
from observation.notifications.service import DeliveryService
from observation.production import VERSION
from observation.production.config import load_secrets
from observation.production.diagnostics import Diagnostics, write_worker_state
from observation.production.security import RateLimit
from platform_adapters.registry import AdapterError, BuildContext, PlatformFactory

RELEASE_PACKAGES = ("fastapi", "pydantic", "uvicorn", "psutil", "paho-mqtt")


def release_info():
    build = os.environ.get("OBS_BUILD_REV", "")
    packages = {}
    for name in RELEASE_PACKAGES:
        try:
            packages[name] = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            packages[name] = None
    return {
        "schema_version": 1, "version": VERSION, "status": "host-pre-release",
        "physical_verification": "UNVERIFIED",
        "build_revision": build if re.fullmatch(r"[a-f0-9]{7,64}", build) else None,
        "python_runtime": packages,
    }


@contextmanager
def service_lock(directory, role):
    path = directory / f".{role}.lock"
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        if not _regular(path):
            raise ConfigError("invalid supervisor lock") from None
    else:
        with os.fdopen(fd, "wb") as stream:
            stream.write(b"\0")
    try:
        with path.open("r+b") as stream, _locked(stream):
            yield
    except BlockingIOError:
        raise ConfigError("another instance holds the service lock") from None


def validate(settings, environ, *, strict_ui=True):
    profile = settings.profile()
    settings.credentials(environ)
    if settings.ui_directory is not None and not (settings.ui_directory / "index.html").is_file() and strict_ui:
        raise ConfigError("built dashboard export is unavailable")
    if settings.tls_cert:
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        try:
            if not _regular(settings.tls_key) or (
                os.name == "posix" and settings.tls_key.lstat().st_mode & 0o077
            ):
                raise ConfigError("TLS key must be a private regular file")
            context.load_cert_chain(str(settings.tls_cert), str(settings.tls_key))
            if settings.health_ca:
                ssl.create_default_context(cafile=settings.health_ca)
        except (OSError, ValueError):
            raise ConfigError("TLS material or health trust root is invalid") from None
    if settings.observe and profile.platform not in ("native", "raspberry-pi"):
        raise ConfigError("observation host profile is unsupported")
    return profile


def _simulated(profile):
    return bool(
        set(profile.sensors.values()) <= {"mock-event"}
        and profile.drivers.get("camera") in (None, "mock-camera", "synthetic-camera", "desktop-file-camera")
    )


def serve(settings, environ):
    import uvicorn
    from observation.dashboard.api import create_app
    from observation.dashboard.data import DashboardData
    from observation.dashboard.runtime import DashboardRuntime
    from observation.dashboard.seed import MARKER, demo_profile

    profile = validate(settings, environ)
    credentials = settings.credentials(environ)
    settings.prepare_data()
    marked = (settings.data_dir / MARKER).is_file()
    simulation = marked or _simulated(profile)
    if marked:
        profile = demo_profile(profile)
    with service_lock(settings.data_dir, "dashboard"):
        data = DashboardData(profile, simulation=simulation)
        if data.store:
            data.store.preserve_partials = True
        runtime, issue = None, None
        if data.outbox and data.outbox.settings.database.exists():
            try:
                data.outbox.check()
            except OutboxBusy:
                pass
            except OutboxError:
                issue = "OUTBOX_DEGRADED"
        if settings.observe:
            try:
                if marked:
                    raise ValueError("fixture directories remain snapshot-only")
                runtime = DashboardRuntime(profile, data.history, factory=PlatformFactory(
                    runtime="native" if simulation and profile.platform == "native" else None,
                ))
                storage = runtime.adapters.drivers.get("storage")
                if hasattr(storage, "store"):
                    storage.store.preserve_partials = True
                data.health_provider = lambda: runtime.health
                data.device_provider = lambda: runtime.devices
            except (AdapterError, ValueError):
                issue = "ADAPTERS_UNAVAILABLE"
        diagnostics = Diagnostics(settings, data, runtime_issue=issue)
        app = create_app(data, credentials=credentials, allowed_hosts=settings.allowed_hosts,
                         ui_directory=settings.ui_directory, diagnostics=diagnostics,
                         rate_limit=RateLimit(settings.requests_per_minute), interval=5)
        api_grace = max(1, settings.shutdown_seconds // 3)
        if runtime:
            runtime.start()
        try:
            config = uvicorn.Config(
                app, host=settings.bind, port=settings.port, access_log=False, proxy_headers=False,
                limit_concurrency=32, timeout_graceful_shutdown=api_grace, ssl_certfile=str(settings.tls_cert) if settings.tls_cert else None,
                ssl_keyfile=str(settings.tls_key) if settings.tls_key else None, ssl_version=ssl.PROTOCOL_TLS_SERVER,
            )
            config.load()
            if config.ssl is not None:
                config.ssl.minimum_version = ssl.TLSVersion.TLSv1_2
            uvicorn.Server(config).run()
        finally:
            if runtime and not runtime.close(settings.shutdown_seconds - api_grace):
                diagnostics.runtime_issue = "SHUTDOWN_TIMEOUT"
                diagnostics.sample()


def notification_worker(settings, environ):
    profile = settings.profile()
    outbox_settings = profile.notifications
    if outbox_settings is None:
        raise ConfigError("deployment profile has no durable outbox")
    settings.prepare_data()
    keys = {
        value for item in outbox_settings.providers for key, value in item.options.items() if key.endswith("_env")
    }
    with service_lock(settings.data_dir, "notifications"):
        store = RecordingStore(
            settings.data_dir, quota_bytes=profile.core["storage_capacity_bytes"],
            max_records=profile.core["storage_max_records"], preserve_partials=True,
        ) if profile.media else None
        try:
            secrets = load_secrets(environ, keys)
            providers = {item.provider_id: build_provider(item, environ=secrets) for item in outbox_settings.providers}
            outbox = SQLiteOutbox(outbox_settings)
            outbox.check()
            factory = PlatformFactory(runtime="native" if _simulated(profile) and profile.platform == "native" else None)
            if factory.runtime != profile.platform:
                raise ConfigError("notification worker profile does not match this host")
            link_spec = factory.registry.get("network", profile.drivers["network"])
            link = link_spec.build(BuildContext(profile))
            worker = DeliveryService(outbox, outbox_settings, providers, link)
            reconciler = Reconciler(store, outbox) if store else None

            health_path = settings.data_dir / "notification-health.json"
            finished = Signal()

            def enforce_deadline():
                if not finished.wait(settings.shutdown_seconds):
                    # A stuck I/O operation must not extend the shutdown deadline.
                    os._exit(70)

            def stop(*_):
                if not worker.stopping.is_set():
                    worker.stop()
                    Thread(target=enforce_deadline, daemon=True, name="notification-shutdown").start()

            signal.signal(signal.SIGINT, stop)
            signal.signal(signal.SIGTERM, stop)
            previous = None
            try:
                while not worker.stopping.is_set():
                    try:
                        if reconciler:
                            reconciler.tick()
                        worker.step()
                    except OutboxBusy:
                        pass
                    current = {"state": "running", "network": worker.network}
                    if current != previous:
                        write_worker_state(health_path, "running", worker.network)
                        previous = current
                    worker.stopping.wait(outbox_settings.poll_ms / 1000)
                write_worker_state(health_path, "stopped", worker.network)
            finally:
                finished.set()
        except (OutboxError, ProviderSetupError, ConfigError):
            write_worker_state(settings.data_dir / "notification-health.json", "degraded")
            raise


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def healthcheck(settings, environ, *, ready=False):
    credentials = settings.credentials(environ)
    scheme = "https" if settings.tls_cert else "http"
    options = [ProxyHandler({}), _NoRedirect()]
    if scheme == "https":
        options.append(HTTPSHandler(context=ssl.create_default_context(cafile=settings.health_ca)))
    encoded = base64.b64encode(":".join(credentials).encode()).decode("ascii")
    url = f"{scheme}://{settings.health_host}:{settings.port}/api/v1/health"
    request = Request(url, headers={"Authorization": "Basic " + encoded})
    with build_opener(*options).open(request, timeout=3) as response:
        raw = response.read(2049)
    if len(raw) > 2048:
        raise ConfigError("invalid health response")
    status = json.loads(raw)
    if status.get("status") not in ("ok", "degraded") or (ready and status["status"] != "ok"):
        raise ConfigError("service is not ready")
    return status
