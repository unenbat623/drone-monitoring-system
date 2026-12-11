"""Same-origin read-only FastAPI dashboard, with an optional local development CORS origin."""

import asyncio
import base64
import binascii
import hashlib
import hmac
import re
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Literal, Optional

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi import Path as RoutePath
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from observation.dashboard.models import (
    ConfigView, DetectionView, DeviceView, HealthView, NotificationView, Page,
    PreviewView, RecordingView, StatusView, VerificationView,
)

PREFIX = "/api/v1"
PUBLIC_PAGES = ("detections", "recordings", "notifications", "devices", "settings")
EventId = Annotated[str, RoutePath(pattern=r"^[A-Za-z0-9_-]{1,32}$")]
RecordingId = Annotated[str, RoutePath(pattern=r"^[0-9a-f]{32}$")]
Limit = Annotated[int, Query(ge=1, le=100)]
Offset = Annotated[int, Query(ge=0, le=20000)]
Search = Annotated[str, Query(max_length=64)]
BASE_CSP = (
    "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
    "connect-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'; "
)
INLINE_SCRIPTS = re.compile(rb"<script(?:\s[^>]*)?>(.*?)</script>", re.DOTALL)


def _authorized(header, expected):
    if not header.startswith("Basic ") or len(header) > 2048:
        return False
    try:
        supplied = base64.b64decode(header[6:], validate=True)
    except (ValueError, binascii.Error):
        return False
    return hmac.compare_digest(supplied, expected)


def _page(rows, limit, offset):
    return {"items": rows[offset:offset + limit], "total": len(rows), "limit": limit, "offset": offset}


def create_app(data, *, credentials=None, allowed_hosts=("localhost", "127.0.0.1"), cors_origin=None,
               ui_directory=None, interval=2.0, stream_events=30, diagnostics=None, rate_limit=None):
    if diagnostics is not None and not credentials:
        raise ValueError("operational diagnostics require authentication")

    @asynccontextmanager
    async def lifespan(_app):
        await asyncio.to_thread(data.refresh)
        if diagnostics is not None:
            await asyncio.to_thread(diagnostics.sample)

        async def refresh():
            while True:
                if data.reconciler:
                    await asyncio.to_thread(data.reconciler.tick)
                await asyncio.to_thread(data.refresh)
                if diagnostics is not None:
                    await asyncio.to_thread(diagnostics.sample)
                await asyncio.sleep(interval)

        task = asyncio.create_task(refresh())
        try:
            yield
        finally:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass

    app = FastAPI(title="Observation monitoring API", version="1", docs_url=None, redoc_url=None, openapi_url=None,
                  lifespan=lifespan)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=list(allowed_hosts))
    expected = f"{credentials[0]}:{credentials[1]}".encode() if credentials else None

    @app.middleware("http")
    async def protect(request, call_next):
        length = request.headers.get("content-length", "0")
        authenticated = expected is None or _authorized(request.headers.get("authorization", ""), expected)
        if (
            not length.isascii() or not length.isdecimal() or len(length) > 6 or int(length) > 0
            or request.headers.get("transfer-encoding") or len(request.scope["query_string"]) > 1024
            or len(request.url.path) > 512
        ):
            response = JSONResponse({"detail": "Request exceeds dashboard limits"}, status_code=413)
        elif request.method not in {"GET", "HEAD", "OPTIONS"}:
            response = JSONResponse({"detail": "Dashboard is read-only"}, status_code=405)
        elif rate_limit is not None and not rate_limit(request, authenticated):
            response = JSONResponse({"detail": "Rate limit reached"}, status_code=429, headers={"Retry-After": "8"})
        elif not authenticated:
            response = JSONResponse({"detail": "Authentication required"}, status_code=401,
                                    headers={"WWW-Authenticate": 'Basic realm="Observation", charset="UTF-8"'})
        else:
            response = await call_next(request)
        response.headers.setdefault("Content-Security-Policy", BASE_CSP + "script-src 'self'")
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
        response.headers["Cache-Control"] = "no-store"
        if request.url.scheme == "https":
            response.headers["Strict-Transport-Security"] = "max-age=31536000"
        return response

    if cors_origin:
        app.add_middleware(CORSMiddleware, allow_origins=[cors_origin], allow_methods=["GET"],
                           allow_headers=["Authorization"], allow_credentials=True)

    @app.exception_handler(RequestValidationError)
    async def invalid(_request, _exc):
        return JSONResponse({"detail": "Invalid dashboard query"}, status_code=422)

    @app.get(PREFIX + "/health", response_model=HealthView)
    def health():
        issues = diagnostics.current.get("issues", []) if diagnostics is not None else []
        degraded = data.snapshot.degraded or any(issue != "BACKUP_STALE" for issue in issues)
        return HealthView(status="degraded" if degraded else "ok", simulation=data.simulation)

    @app.get(PREFIX + "/status", response_model=StatusView)
    def status():
        return data.snapshot.status

    @app.get(PREFIX + "/detections", response_model=Page[DetectionView])
    def detections(limit: Limit = 25, offset: Offset = 0, q: Search = "",
                   sensor: Annotated[Optional[str], Query(pattern=r"^[A-Za-z0-9_-]{1,32}$")] = None,
                   recorded: Optional[bool] = None):
        term = q.strip().lower()
        rows = [item for item in data.snapshot.detections
                if (sensor is None or item.sensor_id == sensor)
                and (recorded is None or (item.recording_id is not None) == recorded)
                and (term in item.event_id.lower() or term in item.sensor_id.lower())]
        return _page(rows, limit, offset)

    @app.get(PREFIX + "/detections/{id}", response_model=DetectionView)
    def detection(id: EventId):
        result = next((row for row in data.snapshot.detections if row.event_id == id), None)
        if result is None:
            raise HTTPException(404, "Detection unavailable")
        return result

    @app.get(PREFIX + "/recordings", response_model=Page[RecordingView])
    def recordings(limit: Limit = 25, offset: Offset = 0, q: Search = ""):
        term = q.strip().lower()
        return _page([item for item in data.snapshot.recordings
                      if any(term in value.lower() for value in (item.recording_id, item.event_id, item.sensor_id))],
                     limit, offset)

    @app.get(PREFIX + "/recordings/{id}", response_model=RecordingView)
    def recording(id: RecordingId):
        result = data.recording(id)
        if result is None:
            raise HTTPException(404, "Recording unavailable")
        return result

    def checked(id, *, preview=False):
        try:
            result = data.verify(id, preview=preview)
        except OSError:
            raise HTTPException(503, "Recording storage temporarily unavailable") from None
        if result is None:
            raise HTTPException(404, "Recording unavailable")
        return result

    @app.get(PREFIX + "/recordings/{id}/verify", response_model=VerificationView)
    def verify(id: RecordingId):
        return checked(id)

    @app.get(PREFIX + "/recordings/{id}/preview", response_model=PreviewView)
    def preview(id: RecordingId):
        result = checked(id, preview=True)
        if isinstance(result, VerificationView):
            raise HTTPException(409, "Recording failed integrity verification")
        if result is False:
            raise HTTPException(415, "Playback unavailable for this recording")
        return result

    @app.get(PREFIX + "/notifications", response_model=Page[NotificationView])
    def notifications(limit: Limit = 25, offset: Offset = 0, q: Search = "",
                      state: Optional[Literal["pending", "sending", "delivered", "dead"]] = None):
        term = q.strip().lower()
        return _page([item for item in data.snapshot.notifications if (state is None or state == item.state)
                      and any(term in value.lower() for value in (item.event_id, item.provider, item.notification_id))],
                     limit, offset)

    @app.get(PREFIX + "/devices", response_model=list[DeviceView])
    def devices():
        return data.snapshot.devices

    @app.get(PREFIX + "/config", response_model=ConfigView)
    def config():
        return data.config()

    @app.get(PREFIX + "/stream")
    async def stream(request: Request):
        async def events():
            for index in range(stream_events):
                if await request.is_disconnected():
                    break
                if index:
                    await asyncio.sleep(interval)
                yield "event: status\ndata: " + data.snapshot.status.model_dump_json() + "\n\n"

        return StreamingResponse(events(), media_type="text/event-stream", headers={"X-Accel-Buffering": "no"})

    if diagnostics is not None:
        @app.get(PREFIX + "/diagnostics")
        def operational_diagnostics():
            return diagnostics.snapshot()

    if ui_directory is not None:
        root = Path(ui_directory).resolve()
        if not (root / "index.html").is_file():
            raise ValueError("build the Next.js dashboard before serving its export")
        app.mount("/_next", StaticFiles(directory=root / "_next"), name="next-assets")

        def page(section=""):
            file = root / section / "index.html"
            if not file.is_file():
                raise HTTPException(404, "Dashboard page unavailable")
            raw = file.read_bytes()
            hashes = " ".join(
                "'sha256-" + base64.b64encode(hashlib.sha256(body).digest()).decode("ascii") + "'"
                for body in INLINE_SCRIPTS.findall(raw) if body
            )
            return HTMLResponse(raw, headers={"Content-Security-Policy": BASE_CSP + "script-src 'self' " + hashes})

        @app.get("/", include_in_schema=False)
        def index():
            return page()

        @app.get("/{section}/", include_in_schema=False)
        def section_page(section: str):
            if section not in PUBLIC_PAGES:
                raise HTTPException(404)
            return page(section)

        @app.get("/favicon.ico", include_in_schema=False)
        def icon():
            file = root / "favicon.ico"
            if not file.is_file():
                raise HTTPException(404)
            return FileResponse(file)

    return app
