"""The local port (docs/API.md §4): the dashboard API and the API call simulator. It listens on
127.0.0.1 only and has no login (D9, DSH-1), so it must never be tunneled.

The rest of §4 (elders, movement, statistics, analytics, reports, visits) comes with the
simulated elders (CP4)."""
from __future__ import annotations

import asyncio
import copy

from fastapi import FastAPI
from fastapi.openapi.docs import get_swagger_ui_html
from fastapi.responses import FileResponse, RedirectResponse, StreamingResponse

from . import __version__, views
from .analyst import Analyst
from .config import Config
from .dashboard_api import create_dashboard_router
from .errors import ApiError, install_error_handlers
from .hub import Hub
from .schemas import ChatIn, EscalateIn, IncidentView, OpenIncidentRow, ResolveIn
from .simulator import Simulator
from .web import NO_TELEMETRY, SSE_HEADERS, sse_events


def create_local_app(hub: Hub, cfg: Config, sim: Simulator, public_app: FastAPI, analyst: Analyst) -> FastAPI:
    app = FastAPI(
        title="Keplesafe local API",
        summary="The dashboard API (docs/API.md §4) and the API call simulator. Localhost only, no login.",
        version=__version__,
        telemetry=NO_TELEMETRY,
    )
    install_error_handlers(app)

    @app.get("/api/v1/incidents/open", response_model=list[OpenIncidentRow], tags=["incidents"])
    async def incidents_open():
        """Every incident still in progress, most urgent first (§4.7b): the alert banner."""
        return views.open_incidents(hub)

    @app.get("/api/v1/incidents/{incident_id}", response_model=IncidentView, tags=["incidents"],
             responses={404: {"description": "No such incident"}})
    async def incident(incident_id: str):
        """One incident with its timeline and calls (§4.7): the Incident page."""
        view = views.incident_view(hub, incident_id)
        if view is None:
            raise ApiError(404, "not_found", f"No incident {incident_id}.")
        return view

    @app.post("/api/v1/incidents/{incident_id}/resolve", response_model=IncidentView, tags=["incidents"],
              responses={404: {"description": "No such incident"},
                         409: {"description": "The incident is already closed or resolved"}})
    async def resolve(incident_id: str, body: ResolveIn):
        """Staff close an incident with what they found (§4.8). The phone goes back to idle."""
        by = body.resolved_by.strip()
        if not by:
            raise ApiError(422, "invalid_body", "resolved_by: type the name of the person resolving it")
        status = hub.resolve(incident_id, body.resolution, body.note.strip(), by)
        if status == 404:
            raise ApiError(404, "not_found", f"No incident {incident_id}.")
        if status == 409:
            raise ApiError(409, "not_open", "It has already been resolved.")
        return views.incident_view(hub, incident_id)

    @app.post("/api/v1/incidents/{incident_id}/escalate", response_model=IncidentView, tags=["incidents"],
              responses={404: {"description": "No such incident"},
                         409: {"description": "Already escalated or resolved, simulated, or another incident is open"}})
    async def escalate(incident_id: str, body: EscalateIn):
        """Staff listened to the recordings and call the hospital and the family now (§4.8b). Works while the
        phone is still asking, and on an incident the system closed by itself (it opens again)."""
        by = body.escalated_by.strip()
        if not by:
            raise ApiError(422, "invalid_body", "escalated_by: type the name of the person escalating it")
        status, message = hub.escalate_by_staff(incident_id, by, body.note.strip())
        if status != 200:
            raise ApiError(status, "not_found" if status == 404 else "not_escalatable", message)
        return views.incident_view(hub, incident_id)

    @app.get("/api/v1/recordings/{recording_id}", tags=["incidents"], response_class=FileResponse,
             responses={200: {"content": {"audio/wav": {}}, "description": "The recorded answer (WAV)"},
                        404: {"description": "No such recording, or it was deleted"}})
    async def recording(recording_id: int):
        """A recorded answer, for the Incident page to play (§4.7). Local port only."""
        path = hub.recording_file(recording_id)
        if path is None:
            raise ApiError(404, "not_found", f"No recording {recording_id}; it may have been deleted (not a fall).")
        return FileResponse(path, media_type="audio/wav", headers={"Cache-Control": "no-store"})

    @app.get("/api/v1/stream/dashboard", tags=["live updates"], response_class=StreamingResponse,
             responses={200: {"content": {"text/event-stream": {}},
                              "description": "Server-Sent Events: incident, elder, device, visit_suggestion, ping"}})
    async def dashboard_stream():
        """Live updates for the dashboard (§4.11)."""
        queue: asyncio.Queue = asyncio.Queue()
        hub.dashboard_queues.add(queue)
        return StreamingResponse(sse_events(queue, on_close=lambda: hub.dashboard_queues.discard(queue)),
                                 media_type="text/event-stream", headers=SSE_HEADERS)

    @app.post("/api/v1/chat", tags=["dashboard"],
              responses={502: {"description": "OpenRouter failed"}, 503: {"description": "The assistant is off"}})
    async def chat(body: ChatIn):
        """The data assistant (decided 18 Dec): answers the last question with read-only lookups of this API.
        It can take up to a minute or two. Answer: {reply, used: [{tool, args}], model, ms}."""
        if hub.chat is None or not hub.chat.enabled:
            raise ApiError(503, "assistant_off", "The data assistant is off: it needs OPENROUTER_API_KEY and a free "
                                                 "OPENROUTER_MODEL_CHAT in .env, and CHAT_ENABLED not false.")
        history = [m.model_dump() for m in body.messages]
        if not history or history[-1]["role"] != "user":
            raise ApiError(422, "invalid_body", "messages: the last one must be the question (role user)")
        try:
            return await hub.chat.ask(history)
        except RuntimeError as e:
            raise ApiError(502, "assistant_failed", f"The assistant could not answer: {e}") from None

    app.include_router(create_dashboard_router(hub, analyst))
    app.include_router(sim.router)

    # "Try it" for the public port's endpoints too: the page lives here, the calls go to port 8000.
    @app.get("/openapi-public.json", include_in_schema=False)
    async def public_openapi():
        schema = copy.deepcopy(public_app.openapi())
        schema["servers"] = [{"url": f"http://127.0.0.1:{cfg.public_port}", "description": "Public port, this laptop"}]
        if cfg.public_url:
            schema["servers"].append({"url": cfg.public_url, "description": "Through the tunnel"})
        return schema

    @app.get("/docs/public", include_in_schema=False)
    async def public_docs():
        return get_swagger_ui_html(openapi_url="/openapi-public.json", title="Keplesafe public API - try it")

    # The dashboard (`npm run build` in dashboard/). Its pages are routed in the browser, so any
    # other path gets index.html. Until it is built, the root opens the simulator.
    dist = cfg.dashboard_dir.resolve()

    @app.get("/{path:path}", include_in_schema=False)
    async def dashboard(path: str):
        if path.startswith(("api/", "sim/", "docs", "openapi")):
            raise ApiError(404, "not_found", f"No route for /{path}.")
        index = dist / "index.html"
        if not index.exists():
            return RedirectResponse("/sim/")
        if path:
            target = (dist / path).resolve()
            if target.is_file() and dist in target.parents:
                return FileResponse(target)
        return FileResponse(index, headers={"Cache-Control": "no-store"})

    return app
