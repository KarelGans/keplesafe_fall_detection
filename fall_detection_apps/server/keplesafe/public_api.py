"""The public port (docs/API.md §2, §3): the radar PC and the phone. Cloudflare Tunnel forwards
only this port. The dashboard routes are not here, so they can't be reached from the internet."""
# No `from __future__ import annotations` here: FastAPI must see the parameter types declared
# inside create_public_app.
import base64
import binascii
import hmac
from typing import Annotated

from fastapi import Depends, FastAPI, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response, StreamingResponse
from fastapi.security import APIKeyHeader, APIKeyQuery, HTTPAuthorizationCredentials, HTTPBearer
from fastapi.staticfiles import StaticFiles

from . import __version__
from .clock import iso
from .config import Config
from .errors import ApiError, install_error_handlers
from .hub import Device, Hub
from .schemas import (ActivityBatchIn, ActivityBatchOut, ActivityIn, ActivityOut, AnswerIn, AnswerOut, AudioAnswerIn,
                      AudioAnswerOut, FallEventIn, FallEventOut, Health, PushTokenIn)
from .seed import hash_secret
from .web import NO_TELEMETRY, SSE_HEADERS, RequestLog, RequestLogMiddleware, sse_events

device_key = APIKeyHeader(name="X-Device-Key", auto_error=False, description="The radar PC's device key")
bearer = HTTPBearer(auto_error=False, description="The phone token (the app)")
query_token = APIKeyQuery(name="token", auto_error=False, description="The phone token (the web page)")

NOT_BUILT = """<!doctype html><meta charset="utf-8"><title>Keplesafe phone page</title>
<body style="font-family:system-ui;margin:2rem;max-width:40rem">
<h1>The phone page isn't built yet</h1>
<p>On the server laptop, in <code>phone-app</code>, run <code>npm run export:web</code>, then open this page again.</p>
</body>"""

HOME = """<!doctype html><meta charset="utf-8"><title>Keplesafe server</title>
<body style="font-family:system-ui;margin:2rem;max-width:40rem;color:#10201A">
<h1 style="color:#047857">Keplesafe server is running</h1>
<p>This is the public port, for the radar PC and the phone.</p>
<ul><li>Phone web page: <a href="/phone/">/phone/</a> (add <code>?token=</code> and the phone token)</li>
<li>Health check: <a href="/api/v1/health">/api/v1/health</a></li></ul>
<p>The dashboard and the simulator are only on the server laptop itself.</p>
</body>"""


def create_public_app(hub: Hub, cfg: Config, request_log: RequestLog) -> FastAPI:
    app = FastAPI(
        title="Keplesafe public API",
        summary="The radar PC and the phone (docs/API.md §2 and §3). The only port the tunnel forwards.",
        version=__version__,
        docs_url=None, redoc_url=None, openapi_url=None,  # the "try it" page lives on the local port
        telemetry=NO_TELEMETRY,
    )
    install_error_handlers(app)
    app.add_middleware(
        CORSMiddleware, allow_origins=["*"], allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "Cache-Control", "Last-Event-ID", "X-Requested-With",
                       "Accept", "X-Device-Key"],
        max_age=600,
    )
    app.add_middleware(RequestLogMiddleware, log=request_log)

    def radar(request: Request, device_id: str, key: str | None) -> Device:
        dev = hub.devices.get(device_id)
        if dev is None or dev.kind != "radar" or not key or not hmac.compare_digest(hash_secret(key), dev.secret_hash):
            raise ApiError(401, "unauthorized", "Unknown radar device_id, or a wrong or missing X-Device-Key.")
        request.state.device_id = dev.id
        return dev

    async def phone(request: Request,
                    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
                    token: Annotated[str | None, Depends(query_token)]) -> Device:
        secret = credentials.credentials if credentials else token
        dev = hub.device_for_secret(hash_secret(secret)) if secret else None
        if dev is None or dev.kind != "phone":
            raise ApiError(401, "unauthorized", "Wrong or missing phone token.")
        request.state.device_id = dev.id
        return dev

    Phone = Annotated[Device, Depends(phone)]
    Key = Annotated[str | None, Depends(device_key)]

    # ------------------------------------------------------------ radar PC (§2)

    @app.post("/api/v1/fall-events", status_code=202, response_model=FallEventOut, tags=["radar PC"])
    async def fall_event(body: FallEventIn, request: Request, key: Key):
        """A fall the radar PC detected (§2.1). An open incident of the same elder absorbs it (HUB-3)."""
        dev = radar(request, body.device_id, key)
        return hub.fall(dev, body.event_id, body.at)

    @app.post("/api/v1/activity", status_code=202, response_model=ActivityOut, tags=["radar PC"])
    async def activity(body: ActivityIn, request: Request, key: Key):
        """Whether there is movement, every 2 s (§2.2). It is also the radar's heartbeat."""
        dev = radar(request, body.device_id, key)
        hub.activity(dev, [(body.at, body.moving)])
        return {"accepted": True}

    @app.post("/api/v1/activity/batch", status_code=202, response_model=ActivityBatchOut, tags=["radar PC"])
    async def activity_batch(body: ActivityBatchIn, request: Request, key: Key):
        """Catching up after an outage: up to 500 samples, oldest first (§2.3)."""
        dev = radar(request, body.device_id, key)
        return {"accepted": hub.activity(dev, [(s.at, s.moving) for s in body.samples])}

    # ------------------------------------------------------------ phone (§3)

    @app.get("/api/v1/phone/stream", tags=["phone"], response_class=StreamingResponse,
             responses={200: {"content": {"text/event-stream": {}},
                              "description": "Server-Sent Events: prompt, say, state, alarm, clear, ping"}})
    async def phone_stream(dev: Phone):
        """The phone's event stream (§3.1). A phone that (re)connects first gets the open incident's
        state and current question."""
        queue = hub.connect_phone(dev)
        first = hub.catch_up(dev.elder_id)
        return StreamingResponse(
            sse_events(queue, first, on_close=lambda: hub.disconnect_phone(dev, queue)),
            media_type="text/event-stream", headers=SSE_HEADERS,
        )

    @app.post("/api/v1/incidents/{incident_id}/answer", response_model=AnswerOut, tags=["phone"],
              responses={404: {"description": "No such incident for this phone"},
                         409: {"description": "The question is no longer current, or the incident is closed"}})
    async def answer(incident_id: str, body: AnswerIn, dev: Phone):
        """What the elder answered (§3.2). Send text "" when nothing was heard."""
        confidence = body.confidence if body.confidence is not None and body.confidence > 0 else None
        status, result = hub.answer(dev, incident_id, body.prompt_id, body.text, confidence, body.alternatives, body.source)
        if status != 200:
            return JSONResponse(result, status_code=status)
        return result

    @app.post("/api/v1/incidents/{incident_id}/audio", status_code=202, response_model=AudioAnswerOut, tags=["phone"],
              responses={404: {"description": "No such incident for this phone"},
                         409: {"description": "The question is no longer current"}})
    async def audio_answer(incident_id: str, body: AudioAnswerIn, dev: Phone):
        """The recorded answer to a question that asked for one (`answer_with: "audio"`), as a WAV file.
        The conversation agent hears it (§3.2b)."""
        try:
            wav = base64.b64decode(body.wav_base64, validate=True)
        except (binascii.Error, ValueError):
            raise ApiError(422, "invalid_body", "wav_base64: not valid base64") from None
        if len(wav) < 44 or wav[:4] != b"RIFF" or wav[8:12] != b"WAVE":
            raise ApiError(422, "invalid_body", "wav_base64: not a WAV file")
        status, result = hub.audio_answer(dev, incident_id, body.prompt_id, wav, body.seconds, body.source,
                                          speech=body.speech, waited_s=body.waited_s)
        if status != 202:
            return JSONResponse(result, status_code=status)
        return result

    @app.get("/api/v1/phone/speech", tags=["phone"], response_class=Response,
             responses={200: {"content": {"audio/wav": {}}, "description": "The sentence, spoken (WAV)"},
                        503: {"description": "The server has no voice model: the phone uses its own voice"}})
    async def speech(dev: Phone, text: str = Query(min_length=1, max_length=400)):
        """What the phone should say, spoken by the server's human-sounding voice (Kokoro, on the laptop)."""
        voice = hub.voice
        if voice is None or not voice.available:
            raise ApiError(503, "no_voice", "The server has no voice model; the phone uses its own voice.")
        try:
            wav = await voice.wav(text)
        except Exception as e:  # noqa: BLE001
            raise ApiError(503, "no_voice", f"The voice failed ({type(e).__name__}); the phone uses its own voice.") from None
        return Response(wav, media_type="audio/wav", headers={"Cache-Control": "private, max-age=86400"})

    @app.post("/api/v1/phone/heartbeat", status_code=204, response_class=Response, tags=["phone"])
    async def heartbeat(dev: Phone):
        """Every 30 s, with an empty body (§3.3)."""
        hub.heartbeat(dev)
        return Response(status_code=204)

    @app.post("/api/v1/phone/push-token", status_code=204, response_class=Response, tags=["phone"])
    async def push_token(body: PushTokenIn, dev: Phone):
        """Registers the Expo push token (§3.4). Sending the push itself is not built (APP-5)."""
        hub.set_push_token(dev, body.expo_push_token)
        return Response(status_code=204)

    # ------------------------------------------------------------ checks and the phone web page

    @app.get("/api/v1/health", response_model=Health, tags=["checks"])
    async def health():
        """Is the server reachable? The radar PC and the tunnel can be checked with it. No key needed."""
        return {"ok": True, "server_time": iso(hub.now()), "version": __version__}

    @app.get("/", include_in_schema=False)
    async def home():
        return HTMLResponse(HOME)

    web = cfg.phone_web_dir

    @app.get("/phone", include_in_schema=False)
    async def phone_redirect(request: Request):
        query = f"?{request.url.query}" if request.url.query else ""
        return RedirectResponse(f"/phone/{query}")

    @app.get("/phone/", include_in_schema=False)
    async def phone_page():
        """The phone app, built for the browser (APP-7: the fallback if the APK isn't ready)."""
        index = web / "index.html"
        if not index.exists():
            return HTMLResponse(NOT_BUILT, status_code=503)
        return FileResponse(index, headers={"Cache-Control": "no-store"})

    @app.get("/favicon.ico", include_in_schema=False)
    async def favicon():
        icon = web / "favicon.ico"
        return FileResponse(icon) if icon.exists() else Response(status_code=404)

    app.mount("/_expo", StaticFiles(directory=web / "_expo", check_dir=False), name="phone-code")
    app.mount("/assets", StaticFiles(directory=web / "assets", check_dir=False), name="phone-assets")
    return app
