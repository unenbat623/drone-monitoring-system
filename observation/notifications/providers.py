"""Outbound transports with fixed destinations and sanitized outcomes."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import ssl
import time
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPSHandler, HTTPRedirectHandler, ProxyHandler, Request, build_opener

from observation.notifications.model import DELIVERED, MAX_RETRY_AFTER_MS, Failure, Outcome, Result

BODY_LIMIT = 16384
MAX_RETRY_SECONDS = MAX_RETRY_AFTER_MS // 1000


class ProviderSetupError(RuntimeError):
    pass


def transient(failure, retry_after_ms=0):
    return Result(Outcome.TRANSIENT, failure, retry_after_ms)


def permanent(failure):
    return Result(Outcome.PERMANENT, failure)


def _network_error(error):
    reason = error.reason if isinstance(error, URLError) else error
    if isinstance(reason, ssl.SSLCertVerificationError):
        return permanent(Failure.TLS)
    return transient(Failure.TIMEOUT if isinstance(reason, TimeoutError) else Failure.NETWORK)


def _secret(environ, name, maximum):
    value = environ.get(name)
    if not isinstance(value, str) or not 1 <= len(value) <= maximum or any(ord(char) < 32 for char in value):
        raise ProviderSetupError("missing or invalid provider environment value")
    return value


def _retry_after(value, *, now=None):
    if not isinstance(value, str) or len(value) > 128:
        return 0
    value = value.strip()
    if re.fullmatch(r"[0-9]{1,12}", value):
        return min(int(value), MAX_RETRY_SECONDS) * 1000
    try:
        parsed = parsedate_to_datetime(value)
        if parsed.tzinfo is None:
            return 0
        seconds = parsed.timestamp() - (time.time() if now is None else now)
        return int(max(0, min(seconds * 1000, MAX_RETRY_AFTER_MS)))
    except (TypeError, ValueError, OverflowError, OSError):
        return 0


def http_result(code, retry_ms=0):
    if 200 <= code <= 299:
        return DELIVERED
    if code == 429:
        return transient(Failure.RATE_LIMIT, retry_ms)
    if code in (408, 425) or 500 <= code <= 599:
        return transient(Failure.UNAVAILABLE, retry_ms)
    return permanent(Failure.AUTH if code in (401, 403) else Failure.REJECTED)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


@dataclass(frozen=True)
class Reply:
    status: int
    headers: object
    body: bytes


class HttpsClient:
    def __init__(self):
        self.opener = build_opener(
            ProxyHandler({}), HTTPSHandler(context=ssl.create_default_context()), NoRedirect(),
        )

    def post(self, url, body, headers, timeout):
        request = Request(url, data=body, headers=headers, method="POST")
        try:
            response = self.opener.open(request, timeout=timeout)
        except HTTPError as error:
            response = error
        with response:
            return Reply(response.code, response.headers, response.read(BODY_LIMIT + 1))


def _json_body(payload):
    return json.dumps(payload, separators=(",", ":"), sort_keys=True, ensure_ascii=True).encode("ascii")


def _utc_text(timestamp):
    if timestamp is None:
        return "unknown"
    try:
        epoch = datetime(1970, 1, 1, tzinfo=timezone.utc)
        return (epoch + timedelta(milliseconds=timestamp)).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    except OverflowError:
        return "unknown"


class TelegramProvider:
    def __init__(self, settings, environ, client):
        token = _secret(environ, settings.options["token_env"], 150)
        chat = _secret(environ, settings.options["chat_id_env"], 16)
        if re.fullmatch(r"[0-9]{1,20}:[A-Za-z0-9_-]{20,128}", token) is None:
            raise ProviderSetupError("invalid Telegram token format")
        if re.fullmatch(r"[1-9][0-9]{0,15}", chat) is None or int(chat) > 2**52 - 1:
            raise ProviderSetupError("Telegram destination must be a private numeric chat ID")
        self._url = f"https://api.telegram.org/bot{token}/sendMessage"
        self._chat_id = int(chat)
        self.template = settings.options["template"]
        self.timeout = settings.timeout_ms / 1000
        self.client = client

    def deliver(self, delivery):
        payload = delivery.payload()
        message = self.template.format(
            summary=payload["summary"], detected_at_utc=_utc_text(payload["detected_at_utc_ms"]),
            event_id=payload["event_id"], sensor_id=payload["sensor_id"],
            recording_status=payload["recording_status"], recording_id=payload["recording_id"] or "none",
        )
        if not 1 <= len(message) <= 4096:
            return permanent(Failure.CONFIGURATION)
        body = _json_body({"chat_id": self._chat_id, "text": message})
        try:
            reply = self.client.post(self._url, body, {"Content-Type": "application/json"}, self.timeout)
        except (OSError, URLError) as error:
            return _network_error(error)
        return classify_telegram(reply)


def classify_telegram(reply):
    retry = _retry_after(reply.headers.get("Retry-After"))
    data = None
    if len(reply.body) <= BODY_LIMIT:
        try:
            decoded = json.loads(reply.body)
            if isinstance(decoded, dict):
                data = decoded
        except (ValueError, RecursionError):
            pass
    if data is not None:
        parameters = data.get("parameters")
        seconds = parameters.get("retry_after") if isinstance(parameters, dict) else None
        if type(seconds) is int and seconds > 0:
            retry = max(retry, min(seconds, MAX_RETRY_SECONDS) * 1000)
        if 200 <= reply.status <= 299:
            if data.get("ok") is True:
                return DELIVERED
            code = data.get("error_code")
            if data.get("ok") is False and type(code) is int and 400 <= code <= 599:
                return http_result(code, retry)
    if 200 <= reply.status <= 299:
        return transient(Failure.BAD_RESPONSE)
    return http_result(reply.status, retry)


def _validate_url(url):
    try:
        parsed = urlsplit(url)
        port = parsed.port
        if (
            parsed.scheme == "https" and parsed.hostname and parsed.username is None
            and parsed.password is None and not parsed.fragment and (port is None or port > 0)
            and not any(char.isspace() for char in url) and "\\" not in url
        ):
            return
    except ValueError:
        pass
    raise ProviderSetupError("webhook endpoint must be an HTTPS URL without credentials or fragments")


class WebhookProvider:
    def __init__(self, settings, environ, client):
        self._url = _secret(environ, settings.options["url_env"], 4096)
        _validate_url(self._url)
        secret_env = settings.options.get("secret_env")
        self._key = _secret(environ, secret_env, 1024).encode("utf-8") if secret_env else None
        self.timeout = settings.timeout_ms / 1000
        self.client = client

    def deliver(self, delivery):
        body = _json_body(delivery.payload())
        headers = {
            "Content-Type": "application/json",
            "Idempotency-Key": delivery.notice.event.event_id,
            "X-Observation-Notification-Id": delivery.notification_id,
        }
        if self._key is not None:
            headers["X-Observation-Signature"] = "sha256=" + hmac.new(self._key, body, hashlib.sha256).hexdigest()
        try:
            result = self.client.post(self._url, body, headers, self.timeout)
        except (OSError, URLError) as error:
            return _network_error(error)
        return http_result(result.status, _retry_after(result.headers.get("Retry-After")))


class MqttProvider:
    def __init__(self, settings, environ, *, library=None):
        self.host = settings.options["host"]
        self.port = settings.options["port"]
        self.topic = settings.options["topic"]
        self.timeout = settings.timeout_ms / 1000
        self.library = library
        user_env = settings.options.get("username_env")
        self._credentials = (
            (_secret(environ, user_env, 1024), _secret(environ, settings.options["password_env"], 4096))
            if user_env else None
        )

    def deliver(self, delivery):
        mqtt = self.library
        if mqtt is None:
            try:
                import paho.mqtt.client as mqtt
            except ImportError:
                return permanent(Failure.CONFIGURATION)
        client = None
        try:
            client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, protocol=mqtt.MQTTv311,
                                 reconnect_on_failure=False)
            client.connect_timeout = self.timeout
            client.tls_set_context(ssl.create_default_context())
            if self._credentials:
                client.username_pw_set(*self._credentials)
            accepted = None

            def on_connect(_client, _data, _flags, reason, _properties):
                nonlocal accepted
                accepted = reason.value

            client.on_connect = on_connect
            if client.connect(self.host, self.port, keepalive=max(15, int(self.timeout) * 3 + 1)) != 0:
                return transient(Failure.NETWORK)
            result = self._wait(client, lambda: accepted is not None)
            if result is not None:
                return result
            if accepted != 0:
                if accepted in (0x86, 0x87):
                    return permanent(Failure.AUTH)
                if accepted in (0x88, 0x89, 0x9F):
                    return transient(Failure.UNAVAILABLE)
                return permanent(Failure.REJECTED)
            message = client.publish(self.topic, _json_body(delivery.payload()), qos=1, retain=False)
            if message.rc != 0:
                return transient(Failure.NETWORK)
            result = self._wait(client, message.is_published)
            return DELIVERED if result is None else result
        except OSError as error:
            return _network_error(error)
        except (RuntimeError, ValueError, AttributeError):
            return transient(Failure.NETWORK)
        finally:
            if client is not None:
                try:
                    client.disconnect()
                except (OSError, RuntimeError):
                    pass

    def _wait(self, client, ready):
        deadline = time.monotonic() + self.timeout
        while not ready():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return transient(Failure.TIMEOUT)
            if client.loop(timeout=min(0.1, remaining)) != 0 and not ready():
                return transient(Failure.NETWORK)
        return None


class MockProvider:
    def __init__(self):
        self.deliveries = deque(maxlen=128)

    def deliver(self, delivery):
        self.deliveries.append(delivery.payload())
        return DELIVERED


def build_provider(settings, *, environ=None):
    environ = os.environ if environ is None else environ
    if settings.kind == "mock":
        return MockProvider()
    if settings.kind == "mqtt":
        try:
            import paho.mqtt.client as mqtt
        except ImportError:
            raise ProviderSetupError("install the optional Paho MQTT 2.x dependency") from None
        return MqttProvider(settings, environ, library=mqtt)
    if settings.kind == "telegram":
        return TelegramProvider(settings, environ, HttpsClient())
    return WebhookProvider(settings, environ, HttpsClient())
