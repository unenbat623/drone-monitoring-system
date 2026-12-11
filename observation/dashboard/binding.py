"""Local-first bind and authentication validation."""

import ipaddress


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
