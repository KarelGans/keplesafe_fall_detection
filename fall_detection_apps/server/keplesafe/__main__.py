"""Starts the Keplesafe server.

    uv run python -m keplesafe              real timers (60 s to answer)
    uv run python -m keplesafe --fast       short timers, for trying the flows quickly
    uv run python -m keplesafe --reset-db   start with an empty database (the seed is loaded again)

Two ports in one process: the public port (radar PC and phone, the only one to tunnel) and the
local port on 127.0.0.1 (dashboard API, simulator, "try it" pages)."""
from __future__ import annotations

import argparse
import asyncio
import contextlib
import logging
import signal
import socket
import sys
from dataclasses import dataclass

import uvicorn
from fastapi import FastAPI

from . import __version__, insights, simdata
from .analyst import Analyst
from .chat import ChatAgent
from .conversation import FOLLOW_UP, ConversationAgent
from .voice import Voice
from .clock import Clock, iso
from .config import Config, load_config
from .db import SchemaMismatch, connect
from .hub import Hub
from .local_api import create_local_app
from .public_api import create_public_app
from .seed import Seed, SeedError, apply_seed, ensure_seed_file, load_seed
from .simulator import Simulator
from .web import RequestLog

log = logging.getLogger("keplesafe")


@dataclass
class App:
    cfg: Config
    seed: Seed
    hub: Hub
    public: FastAPI
    local: FastAPI
    sim: Simulator
    analyst: Analyst
    seed_created: bool
    sim_made: bool = False


def build(cfg: Config, clock: Clock | None = None, caller=None, simulate: bool = False,
          regenerate: bool = False, analyst_transport=None, load_voice: bool = False) -> App:
    """Everything but the network. main() and the tests both use it. `simulate` makes the
    simulated elders when they are missing or from an earlier day."""
    clock = clock or Clock()
    created = ensure_seed_file(cfg.seed_path, cfg.seed_example_path)
    seed = load_seed(cfg.seed_path)
    conn = connect(cfg.db_path)
    apply_seed(conn, seed, iso(clock.now()))
    hub = Hub(conn, cfg, seed, clock=clock, caller=caller)
    made = simdata.ensure(hub, hub.now(), force=regenerate) if simulate else False
    for elder_id in seed.live_elder_ids:
        insights.compute_signals(hub, elder_id, hub.now())
    analyst = Analyst(hub, cfg, transport=analyst_transport)
    hub.conversation = ConversationAgent(cfg, transport=analyst_transport)
    hub.voice = Voice(cfg.voice_name, cfg.voice_speed)
    if load_voice and cfg.voice_enabled:
        hub.voice.load()

    def look_again(elder_id: str) -> None:  # AGT-8: after an incident is resolved
        try:
            asyncio.get_running_loop().create_task(analyst.check(elder_id, "resolved"))
        except RuntimeError:
            pass  # no event loop (some tests)

    hub.on_resolved.append(look_again)
    request_log = RequestLog(hub.clock)
    public = create_public_app(hub, cfg, request_log)
    sim = Simulator(hub, cfg, request_log)
    sim.analyst = analyst
    hub.chat = ChatAgent(cfg, hub, transport=analyst_transport)
    local = create_local_app(hub, cfg, sim, public, analyst)
    hub.chat.attach(local)
    return App(cfg, seed, hub, public, local, sim, analyst, created, made)


class _Server(uvicorn.Server):
    @contextlib.contextmanager
    def capture_signals(self):  # main() handles Ctrl+C for both servers at once
        yield


def _port_free(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.bind((host, port))
        except OSError:
            return False
    return True


async def serve(app: App, stop: asyncio.Event | None = None, banner: bool = True, daily: bool = True) -> None:
    """Runs both servers until Ctrl+C, or until `stop` is set (the tests pass their own)."""
    cfg = app.cfg
    app.hub.start()

    def server(asgi: FastAPI, host: str, port: int) -> _Server:
        return _Server(uvicorn.Config(asgi, host=host, port=port, log_level="warning", access_log=False,
                                      lifespan="off", timeout_graceful_shutdown=2))

    public = server(app.public, cfg.public_host, cfg.public_port)
    local = server(app.local, "127.0.0.1", cfg.local_port)  # never on the network (DSH-1)

    if stop is None:
        stop = asyncio.Event()
        loop = asyncio.get_running_loop()

        def on_signal(*_):
            loop.call_soon_threadsafe(stop.set)

        for name in ("SIGINT", "SIGTERM", "SIGBREAK"):
            if hasattr(signal, name):
                signal.signal(getattr(signal, name), on_signal)

    clock_task = asyncio.create_task(app.hub.run_forever())
    daily_task = asyncio.create_task(app.analyst.daily_loop()) if daily else None
    servers = [asyncio.create_task(public.serve()), asyncio.create_task(local.serve())]
    for _ in range(100):
        if public.started and local.started:
            break
        await asyncio.sleep(0.05)
    if banner:
        _banner(app)
    if app.hub.voice is not None and app.hub.voice.available:  # the fixed sentences, ready before they're needed
        from . import messages as msg
        from .controller_sentences import PHONE_SENTENCES
        for sentence in [*msg.SAY.values(), *FOLLOW_UP.values(), app.hub.FILLER, *PHONE_SENTENCES]:
            app.hub.voice.prefetch(sentence)
    for what in app.sim.restore_switches():
        print(f"  Simulator: {what} (it was on before the restart; switch it off on the simulator page).", flush=True)

    stopper = asyncio.create_task(stop.wait())
    await asyncio.wait([*servers, stopper], return_when=asyncio.FIRST_COMPLETED)
    print("\n  Stopping...")
    public.should_exit = local.should_exit = True
    app.hub.drop_phone_streams()
    for queue in [*app.hub.dashboard_queues, *app.sim.subscribers]:
        queue.put_nowait(None)
    await app.sim.close()
    await asyncio.gather(*servers, return_exceptions=True)
    clock_task.cancel()
    if daily_task:
        daily_task.cancel()
    stopper.cancel()
    await app.analyst.close()
    await app.hub.chat.close()
    if app.hub.conversation:
        await app.hub.conversation.close()
    app.hub.conn.close()


_awake: bool | None = None  # None: not Windows


def _keep_awake() -> bool | None:
    """A fall alarm must not doze off: while the server runs, Windows doesn't put this computer to sleep
    (found on 11 Dec: it slept for 31 minutes in the middle of a test). The screen may still turn off.
    The request is Windows' own per-program one (SetThreadExecutionState) and ends when the server stops;
    no setting is changed. Call it from the thread that runs the server."""
    if sys.platform != "win32":
        return None
    import ctypes

    ES_CONTINUOUS, ES_SYSTEM_REQUIRED = 0x80000000, 0x00000001
    return bool(ctypes.windll.kernel32.SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED))


def _banner(app: App) -> None:
    cfg, hub = app.cfg, app.hub
    from .simulator import _lan_addresses

    lan = [f"http://{ip}:{cfg.public_port}" for ip in _lan_addresses()]
    t = hub.timers
    if hub.caller.real:
        calls = "Twilio: real phone calls"
    elif cfg.twilio_configured:
        calls = "pretend calls (the Twilio keys are set, but real calls come with CP3); nothing is dialed"
    else:
        calls = "pretend calls (no Twilio keys in .env); nothing is dialed"
    lines = [
        "",
        f"  Keplesafe server {__version__}",
        "",
        f"  Simulator (this laptop only):  http://127.0.0.1:{cfg.local_port}/sim/",
        f"  Try every endpoint:            http://127.0.0.1:{cfg.local_port}/docs   and   /docs/public",
        "",
        "  Public port, for the radar PC and the phone:",
        f"    on this laptop:   http://127.0.0.1:{cfg.public_port}",
        f"    on the same Wi-Fi: {'   or   '.join(lan) if lan else '(no network address found)'}",
        f"    through the tunnel: {cfg.public_url or '(not set: put PUBLIC_URL in .env)'}",
        f"  Phone web page:    http://127.0.0.1:{cfg.public_port}/phone/"
        + ("" if (cfg.phone_web_dir / "index.html").exists() else "   (not built yet: npm run export:web in phone-app)"),
        "",
    ]
    for elder in app.seed.elders:
        lines.append(f"  Live elder {elder['id']}: {elder['name']}")
        for d in app.seed.devices.values():
            if d.elder_id != elder["id"]:
                continue
            what = f"radar in the {hub.devices[d.id].room_name}, key" if d.kind == "radar" else "phone, token"
            lines.append(f"    {d.id:<10} {what}:  {d.secret}")
    lines += [
        "",
        f"  Timers:    {hub.speed} ({int(t.ask_timeout_s)} s to answer, asked again at {int(t.ask_reminder_s)} s)",
        f"  Calls:     {calls}" + ("   DRILL MODE" if cfg.drill_mode else ""),
        f"  Analyst:   {cfg.openrouter_model_analyst + ' through OpenRouter' if cfg.analyst_configured else 'fixed rules and templates (no free model and key in .env)'}"
        f"; reviews every elder daily at {cfg.analyst_daily_run_at}",
        "  Assistant: " + (f"the data assistant on the dashboard ({cfg.openrouter_model_chat})" if cfg.chat_configured
                           else "off (CHAT_ENABLED is not true, or no free model and key)"),
        "  Family:    " + ("called when the elder fell but is fine, and put through to the room phone" if cfg.family_calls
                           else "never called (FAMILY_CALLS=false): only the hospital line"),
        "  Talking:   " + (f"the conversation agent ({cfg.openrouter_model_conversation}) talks with the elder and decides"
                           if cfg.conversation_configured else
                           "the fixed rules ask and decide (CONVERSATION_AGENT_ENABLED is not true, or no free model and key)"),
        f"  Simulated: {len(insights.all_elder_ids(hub)) - len(app.seed.elders)} elders"
        + ("   (made just now)" if app.sim_made else ""),
        f"  Dashboard: http://127.0.0.1:{cfg.local_port}/"
        + ("" if (cfg.dashboard_dir / "index.html").exists() else "   (not built yet: npm run build in dashboard)"),
        "  Voice:     " + (f"Kokoro ({hub.voice.voice}), a human-sounding voice made on this laptop"
                           if hub.voice is not None and hub.voice.available else
                           f"the phone's own voice ({hub.voice.error if hub.voice is not None and hub.voice.error else 'VOICE_ENABLED is false'})"),
        "  Sleep:     " + ("this computer stays awake while the server runs (the screen may still turn off)" if _awake
                           else "WARNING: could not keep this computer awake; turn sleep off in the power settings"
                           if _awake is False else "not handled on this system: make sure the computer doesn't sleep"),
        f"  Database:  {cfg.db_path}",
        f"  Seed file: {cfg.seed_path}" + ("   (made just now, with new keys)" if app.seed_created else ""),
        "",
        "  Stop with Ctrl+C.",
        "",
    ]
    print("\n".join(lines), flush=True)


def main(argv: list[str] | None = None) -> int:
    with contextlib.suppress(Exception):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
    parser = argparse.ArgumentParser(prog="python -m keplesafe", description="Keplesafe server")
    parser.add_argument("--fast", action="store_true", help="short timers, for trying the flows quickly")
    parser.add_argument("--reset-db", action="store_true", help="delete the database and start empty")
    parser.add_argument("--public-port", type=int, help="default 8000 (PUBLIC_PORT in .env)")
    parser.add_argument("--local-port", type=int, help="default 8001 (LOCAL_PORT in .env)")
    parser.add_argument("--new-sim-data", action="store_true", help="make the simulated elders again")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s  %(message)s", datefmt="%H:%M:%S")
    logging.getLogger("httpx").setLevel(logging.WARNING)  # not a line per simulator call
    # The voice's word-to-sound step warns "words count mismatch" on almost every sentence (punctuation,
    # "I'm"); the speech is fine, so only its real errors are shown.
    logging.getLogger("phonemizer").setLevel(logging.ERROR)

    cfg = load_config()
    if args.public_port:
        cfg.public_port = args.public_port
    if args.local_port:
        cfg.local_port = args.local_port
    for host, port, what in ((cfg.public_host, cfg.public_port, "public"), ("127.0.0.1", cfg.local_port, "local")):
        if not _port_free(host, port):
            print(f"\n  Port {port} ({what}) is already in use. Is another server running, for example the phone "
                  f"test server or an earlier copy of this one? Stop it first, or pick another port with "
                  f"--{what}-port.\n", file=sys.stderr)
            return 1
    if args.reset_db:
        for suffix in ("", "-wal", "-shm"):
            p = cfg.db_path.with_name(cfg.db_path.name + suffix)
            if p.exists():
                p.unlink()
        print(f"  Deleted the database {cfg.db_path}")
    try:
        app = build(cfg, simulate=True, regenerate=args.new_sim_data, load_voice=True)
    except (SeedError, SchemaMismatch) as e:
        print(f"\n  Can't start: {e}\n", file=sys.stderr)
        return 2
    if args.fast:
        app.hub.set_speed("fast")
    global _awake
    _awake = _keep_awake()
    try:
        asyncio.run(serve(app))
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
