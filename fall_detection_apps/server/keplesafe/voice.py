"""A human-sounding voice for the phone: Kokoro, a small open text-to-speech model (Apache 2.0), running
on this laptop. Free, private (no text leaves the laptop) and works offline. On this laptop's CPU a
sentence takes about 0.7 s while the CPU runs at full speed and about 2 s once Windows slows a long-running
background process down (measured 11 Dec); a sentence the phone waits for is always made first.

The phone asks GET /api/v1/phone/speech?text=... and plays the WAV it gets. If the model files are
missing or anything fails, the phone falls back to its own built-in voice.

    uv run python -m keplesafe.voice --download     fetches the model files (120 MB) into server/models/
"""
from __future__ import annotations

import asyncio
import io
import itertools
import logging
import queue
import sys
import threading
import wave
from collections import OrderedDict
from pathlib import Path

log = logging.getLogger("keplesafe.voice")
MODELS_DIR = Path(__file__).resolve().parent.parent / "models"
MODEL_FILE = "kokoro-v1.0.int8.onnx"
VOICES_FILE = "voices-v1.0.bin"
DOWNLOAD = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/"


class Voice:
    def __init__(self, voice: str = "af_heart", speed: float = 0.95, models_dir: Path = MODELS_DIR, threads: int = 4):
        self.voice, self.speed, self.models_dir, self.threads = voice, speed, models_dir, threads
        self._kokoro = None
        self._lock = threading.Lock()  # one synthesis at a time; ONNX sessions aren't meant for parallel runs
        self._cache: OrderedDict[str, bytes] = OrderedDict()
        self._pending: dict[str, asyncio.Future] = {}
        self._urgent: set[str] = set()  # pending sentences a phone is waiting for
        # One worker makes the sentences, most urgent first: a sentence the phone is waiting for never
        # queues behind the fixed sentences prepared at startup (that queue made the phone give up
        # and use its own, different voice).
        self._jobs: queue.PriorityQueue = queue.PriorityQueue()
        self._order = itertools.count()
        self._worker: threading.Thread | None = None
        self.error: str | None = None

    @property
    def files_present(self) -> bool:
        return (self.models_dir / MODEL_FILE).exists() and (self.models_dir / VOICES_FILE).exists()

    def load(self) -> bool:
        if self._kokoro is not None:
            return True
        if not self.files_present:
            self.error = f"the model files are not in {self.models_dir} (uv run python -m keplesafe.voice --download)"
            return False
        try:
            import onnxruntime as ort
            from kokoro_onnx import Kokoro

            options = ort.SessionOptions()
            # This CPU mixes fast and slow cores, and Windows moves a busy background process onto the slow
            # ones. Measured on 11 Dec: 4 threads that don't spin while idle are the fastest there (about 2 s
            # per sentence, against 3 s with 6 threads and 4-5 s with ONNX Runtime's default).
            options.intra_op_num_threads = self.threads
            options.inter_op_num_threads = 1
            options.add_session_config_entry("session.intra_op.allow_spinning", "0")
            session = ort.InferenceSession(str(self.models_dir / MODEL_FILE), sess_options=options,
                                           providers=["CPUExecutionProvider"])
            kokoro = Kokoro.from_session(session, str(self.models_dir / VOICES_FILE))
            if self.voice not in kokoro.get_voices():
                self.error = f"no voice called {self.voice}"
                return False
            self._kokoro = kokoro
            self.error = None
            return True
        except Exception as e:  # noqa: BLE001  no voice is never fatal: the phone uses its own
            self.error = f"{type(e).__name__}: {e}"
            log.warning("The voice model could not load (%s); phones use their own voice", self.error)
            return False

    @property
    def available(self) -> bool:
        return self._kokoro is not None

    def synthesize(self, text: str) -> bytes:
        """The sentence as a 16-bit mono WAV file. Blocking: call it from a worker thread."""
        key = text.strip()
        cached = self._cache.get(key)
        if cached is not None:
            self._cache.move_to_end(key)
            return cached
        import numpy as np

        with self._lock:
            samples, rate = self._kokoro.create(key, voice=self.voice, speed=self.speed, lang="en-us")
        pcm = (np.clip(samples, -1.0, 1.0) * 32767).astype("<i2").tobytes()
        buf = io.BytesIO()
        with wave.open(buf, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(rate)
            w.writeframes(pcm)
        data = buf.getvalue()
        self._cache[key] = data
        while len(self._cache) > 300:
            self._cache.popitem(last=False)
        return data

    async def wav(self, text: str, urgent: bool = True) -> bytes:
        """The WAV for a sentence, made by the worker thread; one synthesis per sentence even if asked twice.
        urgent: a phone is waiting for it, so it goes before any sentence that is only being prepared."""
        key = text.strip()
        if key in self._cache:
            return self.synthesize(key)
        loop = asyncio.get_running_loop()
        pending = self._pending.get(key)
        if pending is None:
            pending = loop.create_future()
            self._pending[key] = pending
            self._submit(key, urgent, loop, pending)
        elif urgent and key not in self._urgent:
            self._submit(key, True, loop, pending)  # asked again, now urgent: queue it again at the front
        return await asyncio.shield(pending)

    def _submit(self, key: str, urgent: bool, loop: asyncio.AbstractEventLoop, future: asyncio.Future) -> None:
        if urgent:
            self._urgent.add(key)
        self._jobs.put((0 if urgent else 1, next(self._order), key, loop, future))
        if self._worker is None or not self._worker.is_alive():
            self._worker = threading.Thread(target=self._work, name="keplesafe-voice", daemon=True)
            self._worker.start()

    def _work(self) -> None:
        while True:
            _, _, key, loop, future = self._jobs.get()
            if future.done():
                continue  # already made at a higher priority
            try:
                data, error = self.synthesize(key), None
            except Exception as e:  # noqa: BLE001  reported to whoever waits for it
                data, error = None, e
            try:
                loop.call_soon_threadsafe(self._settle, key, future, data, error)
            except RuntimeError:
                pass  # the event loop has closed (shutting down)

    def _settle(self, key: str, future: asyncio.Future, data: bytes | None, error: Exception | None) -> None:
        self._pending.pop(key, None)
        self._urgent.discard(key)
        if future.done():
            return
        if error is not None:
            future.set_exception(error)
        else:
            future.set_result(data)

    def prefetch(self, text: str, urgent: bool = False) -> None:
        """Starts making a sentence before anyone asks for it. Needs a running event loop.
        urgent: the phone is about to ask for it (it was just sent to the phone)."""
        if not self.available or not text or text.strip() in self._cache:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        loop.create_task(self._quiet(text, urgent))

    async def _quiet(self, text: str, urgent: bool) -> None:
        try:
            await self.wav(text, urgent=urgent)
        except Exception:  # noqa: BLE001
            log.exception("Could not make speech for %r", text[:60])


def download(models_dir: Path = MODELS_DIR) -> None:
    import httpx

    models_dir.mkdir(parents=True, exist_ok=True)
    for name in (MODEL_FILE, VOICES_FILE):
        target = models_dir / name
        if target.exists():
            print(f"  {name}: already there")
            continue
        print(f"  downloading {name} ...", flush=True)
        with httpx.stream("GET", DOWNLOAD + name, follow_redirects=True, timeout=120) as r:
            r.raise_for_status()
            with open(target.with_suffix(".part"), "wb") as f:
                for chunk in r.iter_bytes(1 << 20):
                    f.write(chunk)
        target.with_suffix(".part").rename(target)
    print(f"  done: {models_dir}")


if __name__ == "__main__":
    if "--download" in sys.argv:
        download()
    else:
        print(__doc__)
