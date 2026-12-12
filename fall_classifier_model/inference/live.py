"""Live fall detection from the X7 radar, or a recording replayed through exactly the same live path.

  python live.py                               # radar on USB (run it with the recorder's Python 3.10 environment)
  python live.py --record my_session.npz       # also save the raw frames, to re-score later with run_inference.py
  python live.py --replay clip.npz             # no radar needed: stream a recording in real time
  python live.py --replay clip.npz --speed 0   # ... as fast as possible

Every 0.25 s the detector scores the last 4 s. A status line shows the current fall probability; each alarm prints
a banner, beeps (Windows) and is appended to output/live_alarms.csv. Stop with Ctrl+C.
The radar is read by x7_probe.stream_worker from the recorder repo (the code x7_gui.py uses), in 1tx500 mode.
"""
import argparse
import csv
import json
import multiprocessing as mp
import os
import queue
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
RECORDER = Path(os.environ.get("X7_RECORDER_DIR", HERE.parent / "fall_classifier_based_on_uwb_sensor"))
SINGLE_TX = {"TxChannelSequence": "{0u16}", "RxMaskSequence": "{3u16}", "InterleavedFrames": "0"}  # = 1tx500
FS = 500


# ----------------------------------------------------------------------------- frame sources (child process)

def replay_worker(path, q, stop, speed):
    """Stands in for x7_probe.stream_worker: the same messages, with the frames read from a recording."""
    try:
        z = np.load(path)
        d, tx, seq, ts = z["data"], z["tx"], z["seq"], z["ts"]
        q.put(("info", {"range_offset": float(z["range_offset"]), "bin_length": float(z["bin_length"]),
                        "shape": list(d.shape[1:])}))
        n = 10 if speed > 0 else 500                        # 20 ms batches like the radar worker
        t0 = time.perf_counter()
        for i in range(0, len(d), n):
            if stop.is_set():
                break
            if speed > 0:
                wait = t0 + i / FS / speed - time.perf_counter()
                if wait > 0:
                    time.sleep(wait)
            q.put(("frames", d[i:i + n], tx[i:i + n], seq[i:i + n], ts[i:i + n]))
        q.put(("stopped", None))
    except KeyboardInterrupt:
        pass
    except Exception as e:
        q.put(("error", f"{type(e).__name__}: {e}"))


def drain(q, inbox, stop):
    """Windows multiprocessing pipes block the sender until each message is read, so read continuously."""
    while not stop.is_set():
        try:
            m = q.get(timeout=0.2)
        except queue.Empty:
            continue
        except (EOFError, OSError):
            break
        inbox.put(m)
        if m[0] in ("error", "stopped"):
            break


# ----------------------------------------------------------------------------- session recording

class SessionWriter:
    """Writes the raw frames to disk while running and turns them into a recorder-format .npz at the end."""

    def __init__(self, path):
        self.path = Path(path).with_suffix(".npz")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.tmp = self.path.with_suffix(".frames.tmp")
        self.f = open(self.tmp, "wb")
        self.tx, self.seq, self.ts, self.shape = [], [], [], None

    def write(self, d, tx, seq, ts):
        d = np.ascontiguousarray(d, dtype=np.float32)
        self.shape = d.shape[1:]
        self.f.write(d.tobytes())
        self.tx.append(np.asarray(tx, np.int8))
        self.seq.append(np.asarray(seq))
        self.ts.append(np.asarray(ts))

    def close(self, info, meta):
        self.f.close()
        if self.shape is None or info is None:
            self.tmp.unlink(missing_ok=True)
            return None
        data = np.fromfile(self.tmp, np.float32).reshape(-1, *self.shape)
        ts = np.concatenate(self.ts)
        np.savez(self.path, data=data, tx=np.concatenate(self.tx), seq=np.concatenate(self.seq), ts=ts,
                 host=ts / 1000.0, fps_cfg=FS, lead=0.0, label="live_session", overrides=json.dumps(SINGLE_TX),
                 meta=json.dumps(meta), range_offset=float(info["range_offset"]),
                 bin_length=float(info["bin_length"]))
        self.tmp.unlink()
        return self.path


# ----------------------------------------------------------------------------- alarms

def beep(quiet):
    if quiet:
        return
    try:
        import winsound

        def run():
            for _ in range(3):
                winsound.Beep(1500, 250)
                time.sleep(0.08)
        threading.Thread(target=run, daemon=True).start()
    except ImportError:
        print("\a", end="", flush=True)


def on_alarm(event, log_path, quiet):
    """Called once per alarm. Add your own notification here, e.g. send `event` to the fog node or a phone."""
    print("\n" + "=" * 64)
    print(f"  FALL DETECTED at {event['wall_time'][11:19]}   (stream time {event['stream_time_s']:.1f} s, "
          f"probability {event['prob']:.4f})")
    print("=" * 64, flush=True)
    beep(quiet)
    new = not log_path.exists()
    with open(log_path, "a", newline="") as f:
        w = csv.writer(f)
        if new:
            w.writerow(["wall_time", "stream_time_s", "fall_probability", "source", "model", "threshold"])
        w.writerow([event["wall_time"], f"{event['stream_time_s']:.2f}", f"{event['prob']:.6f}", event["source"],
                    event["model"], f"{event['threshold']:.4f}"])


# ----------------------------------------------------------------------------- main loop

def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--replay", help="recording (.npz) to stream instead of the radar")
    ap.add_argument("--speed", type=float, default=1.0, help="replay speed: 1 = real time (default), 0 = flat out")
    ap.add_argument("--model", help="default: models/deep_cnnlstm.pt")
    ap.add_argument("--threshold", type=float, help="default: the model's threshold in models/thresholds.json")
    ap.add_argument("--device", default="cpu")
    ap.add_argument("--threads", type=int, help="CPU threads for the network (default: torch's choice)")
    ap.add_argument("--record", help="also save the session's raw frames to this .npz")
    ap.add_argument("--log", default=str(HERE / "output" / "live_alarms.csv"), help="CSV that alarms are appended to")
    ap.add_argument("--radar-repo", default=str(RECORDER),
                    help="folder with x7_probe.py (default: ../fall_classifier_based_on_uwb_sensor or $X7_RECORDER_DIR)")
    ap.add_argument("--quiet", action="store_true", help="no beeps")
    a = ap.parse_args()

    sys.path.insert(0, str(HERE))
    import fall_detector as fdet                    # torch is imported here, never in the radar process
    if a.threads:
        fdet.torch.set_num_threads(a.threads)
    det = fdet.FallDetector(a.model or fdet.DEFAULT_MODEL, a.threshold, a.device)
    log = Path(a.log)
    log.parent.mkdir(parents=True, exist_ok=True)

    ctx = mp.get_context("spawn")
    q, stop = ctx.Queue(), ctx.Event()
    if a.replay:
        target, args = replay_worker, (str(Path(a.replay).resolve()), q, stop, a.speed)
        source = f"replay of {Path(a.replay).name}"
    else:
        repo = Path(a.radar_repo)
        if not (repo / "x7_probe.py").exists():
            sys.exit(f"x7_probe.py not found in {repo}; pass --radar-repo <folder of the recorder repo>")
        sys.path.insert(0, str(repo))
        import x7_probe as xp
        target, args, source = xp.stream_worker, (FS, dict(xp.SINGLE_TX), q, stop), "radar"
    proc = ctx.Process(target=target, args=args, daemon=True)
    proc.start()
    inbox, reader_stop = queue.Queue(), threading.Event()
    threading.Thread(target=drain, args=(q, inbox, reader_stop), daemon=True).start()
    writer = SessionWriter(a.record) if a.record else None
    started = datetime.now().isoformat(timespec="seconds")
    print(f"model {det.model_path.name}, threshold {det.threshold:.4f}, source: {source}.  Ctrl+C to stop.")
    if not a.replay:
        print("starting the radar (the firmware upload takes a few seconds)...")

    info, t_first, last_status, last_seq, gaps, prob = None, None, 0.0, None, 0, float("nan")
    reason = "stopped"
    try:
        while True:
            try:
                msg = inbox.get(timeout=1.0)
            except queue.Empty:
                if not proc.is_alive():
                    reason = "the radar process exited"
                    break
                continue
            if msg[0] == "info":
                info = msg[1]
                bins = info["shape"][-1]
                det.reset()
                det.set_range_axis(info["range_offset"] + np.arange(bins) * info["bin_length"])
                print(f"streaming: {bins} range bins of {info['bin_length'] * 100:.2f} cm; the model uses "
                      f"{int(det.mask.sum())} of them ({det.rmin:.1f}-{det.rmax:.1f} m)")
            elif msg[0] == "frames" and info is not None:
                d, tx, seq, ts = msg[1:]
                if len(np.unique(tx)) > 1:
                    reason = "the radar sends 2 Tx channels (2tx250 mode); the model needs 1tx500"
                    break
                seq = np.asarray(seq, np.int64)
                gaps += int(last_seq is not None and seq[0] != last_seq + 1) + int(np.sum(np.diff(seq) != 1))
                last_seq = int(seq[-1])
                t_first = t_first or time.perf_counter()
                if writer:
                    writer.write(d, tx, seq, ts)
                for dec in det.push(d):
                    prob = dec.prob
                    if dec.alarm:
                        on_alarm({"wall_time": datetime.now().isoformat(timespec="seconds"),
                                  "stream_time_s": dec.t_end, "prob": dec.prob, "source": source,
                                  "model": det.model_path.name, "threshold": det.threshold}, log, a.quiet)
                now = time.perf_counter()
                if now - last_status >= 1.0:
                    last_status = now
                    stream_s = det.n_frames / FS
                    behind = ""
                    if not a.replay or a.speed > 0:
                        lag = max(0.0, (now - t_first) * (a.speed if a.replay else 1.0) - stream_s)
                        behind = f" | behind {lag:4.1f} s" + ("  (computer too slow!)" if lag > 2 else "")
                    p_txt = f"{prob:.4f}" if prob == prob else "-- (first 4 s)"
                    print(f"\r  stream {stream_s:7.1f} s | fall probability {p_txt} | alarms {len(det.alarms)}"
                          f" | frame gaps {gaps}{behind}   ", end="", flush=True)
            elif msg[0] == "error":
                reason = f"radar error: {msg[1]}"
                break
            elif msg[0] == "stopped":
                reason = "stream ended"
                break
    except KeyboardInterrupt:
        reason = "stopped with Ctrl+C"
    finally:
        stop.set()
        proc.join(3)
        if proc.is_alive():
            proc.terminate()
            proc.join(2)
        reader_stop.set()
        print(f"\n{reason}: {det.n_frames / FS:.1f} s of radar data, {len(det.alarms)} alarm(s)"
              + (" at " + ", ".join(f"{t:.1f} s" for t, _ in det.alarms) if det.alarms else "")
              + (f"; alarms logged to {log}" if det.alarms else ""))
        if writer:
            meta = {"recorder": "inference/live.py", "source": source, "started": started, "label": "",
                    "model": det.model_path.name, "threshold": det.threshold,
                    "alarms_at_s": [round(t, 2) for t, _ in det.alarms], "frame_gaps": gaps}
            saved = writer.close(info, meta)
            if saved:
                print(f"session saved: {saved}  (re-score with: python run_inference.py \"{saved}\")")


if __name__ == "__main__":
    main()
