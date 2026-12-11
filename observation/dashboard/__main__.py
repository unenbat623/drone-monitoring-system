"""Serve the dashboard or seed an isolated simulation directory."""

import argparse
import ipaddress
import json
import os
from pathlib import Path

from observation.config import ConfigError
from platform_adapters.configuration import load_platform_config

from observation.dashboard.data import DashboardData
from observation.dashboard.seed import MARKER, demo_profile, seed, with_directory


def _loopback(host):
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def deployment(args, environ):
    user = environ.get("OBS_DASHBOARD_USER")
    password = environ.get("OBS_DASHBOARD_PASSWORD")
    external = not _loopback(args.host)
    auth = args.require_auth or external or user is not None or password is not None
    if auth and (
        not user or ":" in user or len(user) > 128 or not password or not 12 <= len(password) <= 256
        or any(ord(char) < 32 for char in user + password)
    ):
        raise ValueError("dashboard authentication requires a username and a password of at least 12 characters")
    if bool(args.tls_cert) != bool(args.tls_key) or (external and not args.tls_cert):
        raise ValueError("network binding requires both TLS certificate and key")
    hosts = tuple(args.allowed_host or ("127.0.0.1", "localhost"))
    if external and not args.allowed_host:
        raise ValueError("network binding requires an explicit allowed Host")
    if any("*" in host or "/" in host or not host for host in hosts):
        raise ValueError("allowed Host values must be explicit")
    if args.cors_origin and (external or args.cors_origin not in ("http://127.0.0.1:3000", "http://localhost:3000")):
        raise ValueError("CORS is available only for the loopback development frontend")
    return (user, password) if auth else None, hosts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("seed", "serve"))
    parser.add_argument("--config", default="config/notifications.example.json")
    parser.add_argument("--directory", type=Path)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--allowed-host", action="append")
    parser.add_argument("--require-auth", action="store_true")
    parser.add_argument("--tls-cert")
    parser.add_argument("--tls-key")
    parser.add_argument("--cors-origin")
    parser.add_argument("--ui", type=Path)
    parser.add_argument("--observe", action="store_true", help="run the configured engine alongside the API")
    args = parser.parse_args()
    try:
        profile = load_platform_config(args.config)
        if args.directory is not None:
            profile = with_directory(profile, args.directory)
        if args.mode == "seed":
            if args.directory is None:
                raise ValueError("select an isolated simulation --directory")
            print(json.dumps(seed(profile)))
            return
        credentials, hosts = deployment(args, os.environ)
        marked = bool(profile.media and (profile.media.directory / MARKER).is_file())
        simulation = marked or profile.drivers.get("camera") in ("synthetic-camera", "desktop-file-camera")
        if marked:
            profile = demo_profile(profile)
        from observation.dashboard.api import create_app
        import uvicorn

        data = DashboardData(profile, simulation=simulation)
        runtime = None
        if args.observe:
            if marked:
                raise ValueError("serve a seeded simulation as a read-only snapshot")
            from observation.dashboard.runtime import DashboardRuntime
            runtime = DashboardRuntime(profile, data.history)
            data.health_provider = lambda: runtime.health
            data.device_provider = lambda: runtime.devices
        app = create_app(data, credentials=credentials, allowed_hosts=hosts,
                         cors_origin=args.cors_origin, ui_directory=args.ui)
        if runtime:
            runtime.start()
        try:
            uvicorn.run(
                app, host=args.host, port=args.port, access_log=False, proxy_headers=False, limit_concurrency=32,
                ssl_certfile=args.tls_cert, ssl_keyfile=args.tls_key,
            )
        finally:
            if runtime:
                runtime.close()
    except (ConfigError, OSError, RuntimeError, ValueError) as error:
        parser.exit(1, f"dashboard failed: {error}\n")


if __name__ == "__main__":
    main()
