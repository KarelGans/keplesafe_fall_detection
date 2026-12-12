"""Dirty probe for the Novelda X7F202: find out which radar data is usable as fall-detection model input.

Run inside the demos venv (no PYTHONPATH/PATH setup needed, the script does it):

  python x7_probe.py throughput                         # can the host keep up at 10/100/250/500 FPS per Tx?
  python x7_probe.py record --fps 500 --seconds 10 --label fall_front
  python x7_probe.py analyze data/<file>.npz            # maps + metrics + PNG
  python x7_probe.py analyze data/<file>.npz --calib    # estimate carrier from a slowly moved metal plate
"""
import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]  # default: SDK and novelda-uwb-demos sit next to this repo
SDK = Path(os.environ.get("X7_SDK_DIR", ROOT / "X7_SDK_0.6_x64-win"))
SDK_BIN = SDK / "bin"
DEMOS = Path(os.environ.get("NOVELDA_DEMOS_DIR", ROOT / "novelda-uwb-demos"))
NODES = DEMOS / "Nodes" / "Python" / "Novelda"
CALLBACK_DIR = DEMOS / "Demos" / "RadarDirect" / "X7RadarDirectCallback"
FIRMWARE = SDK / "firmware" / "X7_Application_BA22_IC004_RadarDirect_config_6.11.5.app"
PRESETS = {  # FPS per Tx -> Novelda preset whose RadarSource block is reused (known-valid chip configs)
    10: DEMOS / "Demos/RadarDirect/X7BasebandRaw/Presets/2d_mode_10fps.json",
    100: DEMOS / "Demos/RadarDirect/X7RangeDopplerRaw/Presets/default_preset.json",
    250: DEMOS / "Demos/RadarDirect/X7BasebandRaw/Presets/2d_mode_250fps.json",
    500: DEMOS / "Demos/RadarDirect/X7RangeDopplerRaw/Presets/rd_raw_setup_micro_doppler_example_4raw_channels.json",
}
OUT = Path(__file__).resolve().parent / "data"
C = 299_792_458.0


# ----------------------------------------------------------------------------- capture

def setup_sdk():
    for p in (SDK_BIN, NODES, CALLBACK_DIR):
        sys.path.insert(0, str(p))
    os.environ["PATH"] = str(SDK_BIN) + os.pathsep + os.environ.get("PATH", "")
    os.environ["PYTHONPATH"] = os.pathsep.join([str(SDK_BIN), str(NODES), os.environ.get("PYTHONPATH", "")])
    os.add_dll_directory(str(SDK_BIN))


SINGLE_TX = {"TxChannelSequence": "{0u16}", "RxMaskSequence": "{3u16}", "InterleavedFrames": "0"}


def radar_overrides(a):
    ov = dict(SINGLE_TX) if a.single_tx else {}
    for kv in a.set or []:
        k, v = kv.split("=", 1)
        ov[k] = v
    return ov


def make_preset(fps, overrides):
    src = json.loads(PRESETS[fps].read_text())
    stp = {
        "IsLive": True, "BA22FirmwarePath": FIRMWARE.as_posix(), "PlaybackFile": "",
        "DoRecording": False, "RecordingDirectory": "", "RecordingPrefix": "rec_",
        "DCRemoval": False,  # keep raw data, static removal is done offline
        "RadarSource": {**src["RadarSource"], **overrides},
    }
    f = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False)
    json.dump(stp, f)
    f.close()
    return f.name


def beep(freq, ms):
    """Non-blocking beep so the radar callback never stalls (Windows only, silently skipped elsewhere)."""
    try:
        import threading
        import winsound
        threading.Thread(target=winsound.Beep, args=(freq, ms), daemon=True).start()
    except Exception:
        pass


def capture(fps, seconds, lead, label, save, overrides, out_file=None, meta=None, sound=False):
    setup_sdk()
    from radar_direct_callback import RadarDirectCallback

    frames, tx, seq, ts, host = [], [], [], [], []
    info = {}
    st = {"t0": None, "cued": False}

    def cb(trx_vec, radar_data, sequence_num, timestamp, range_offset, bin_length):
        now = time.perf_counter()
        if st["t0"] is None:
            st["t0"] = now
            if sound:
                beep(440, 150)
            print(f"streaming... {'keep still for %.0fs' % lead if lead else 'recording'}", flush=True)
        el = now - st["t0"]
        if lead and not st["cued"] and el >= lead:
            st["cued"] = True
            if sound:
                beep(1200, 400)
            print(">>>>>>>>>> ACT NOW <<<<<<<<<<", flush=True)
        frames.append(np.array(radar_data, dtype=np.float32, copy=True))  # (rx, IQ, bins)
        tx.append(int(trx_vec[1]))
        seq.append(sequence_num)
        ts.append(timestamp)
        host.append(now)
        info["range_offset"], info["bin_length"] = float(range_offset), float(bin_length)
        return el < seconds

    preset = make_preset(fps, overrides)
    err = None
    try:
        RadarDirectCallback().run_with_callback_preset(cb, preset)
    except Exception as e:  # e.g. FlowProcessError "input trxmask not in expected sequence" = host too slow
        err = f"{type(e).__name__}: {e}"
    finally:
        os.unlink(preset)
    if sound:
        beep(440, 600)
    print("stopped.", flush=True)

    n = len(frames)
    s = {"fps_cfg": fps, "overrides": overrides, "frames": n, "error": err}
    if n > 1:
        tx_a, seq_a, ts_a, host_a = np.array(tx), np.array(seq), np.array(ts, float), np.array(host)
        span = (ts_a[-1] - ts_a[0]) / 1000
        bins = frames[0].shape[-1]
        s.update(
            shape=list(frames[0].shape), bins=bins, **info,
            range_m=[info["range_offset"], info["range_offset"] + (bins - 1) * info["bin_length"]],
            seq_gaps=int(np.sum(np.diff(seq_a) != 1)),
            total_frames_per_s=(n - 1) / span,
            per_tx_fps={int(t): (np.sum(tx_a == t) - 1) / ((ts_a[tx_a == t][-1] - ts_a[tx_a == t][0]) / 1000)
                        for t in np.unique(tx_a)},
            # >0 means frames reached Python later and later than the sensor produced them (host falling behind)
            host_lag_growth_s=(host_a[-1] - host_a[0]) - span,
        )
    if save and n:
        fn = Path(out_file) if out_file else OUT / f"{datetime.now():%Y%m%d_%H%M%S}_{fps}fps_{label or 'rec'}.npz"
        fn.parent.mkdir(parents=True, exist_ok=True)
        np.savez(fn, data=np.stack(frames), tx=np.array(tx, np.int8), seq=np.array(seq), ts=np.array(ts),
                 host=np.array(host), fps_cfg=fps, lead=lead, label=label, overrides=json.dumps(overrides),
                 meta=json.dumps(meta or {}), **info)
        s["file"] = str(fn)
    print("SUMMARY " + json.dumps(s), flush=True)
    return s


def stream_worker(fps, overrides, q, stop):
    """Child process for the GUI: stream frames into a multiprocessing queue in ~20 ms batches until `stop` is set."""
    setup_sdk()
    from radar_direct_callback import RadarDirectCallback

    buf = {"data": [], "tx": [], "seq": [], "ts": []}
    st = {"last": time.perf_counter(), "info": False}

    def cb(trx_vec, radar_data, sequence_num, timestamp, range_offset, bin_length):
        if not st["info"]:
            q.put(("info", {"range_offset": float(range_offset), "bin_length": float(bin_length),
                            "shape": list(np.shape(radar_data))}))
            st["info"] = True
        buf["data"].append(np.array(radar_data, dtype=np.float32, copy=True))
        buf["tx"].append(int(trx_vec[1]))
        buf["seq"].append(sequence_num)
        buf["ts"].append(timestamp)
        now = time.perf_counter()
        if now - st["last"] >= 0.02:
            q.put(("frames", np.stack(buf["data"]), np.array(buf["tx"], np.int8), np.array(buf["seq"]),
                   np.array(buf["ts"])))
            for v in buf.values():
                v.clear()
            st["last"] = now
        return not stop.is_set()

    preset = make_preset(fps, overrides)
    try:
        RadarDirectCallback().run_with_callback_preset(cb, preset)
        q.put(("stopped", None))
    except Exception as e:
        q.put(("error", f"{type(e).__name__}: {e}"))
    finally:
        os.unlink(preset)


def cmd_record(a):
    s = capture(a.fps, a.seconds, a.lead, a.label, save=not a.no_save, overrides=radar_overrides(a),
                out_file=a.out, meta=json.loads(a.meta) if a.meta else None, sound=a.beep)
    if "file" in s:
        print(f"\nsaved {s['file']}\nnext: python {Path(__file__).name} analyze \"{s['file']}\"")


def cmd_throughput(a):
    rows = []
    for fps in a.fps:
        print(f"=== {fps} FPS per Tx for {a.seconds}s ...", flush=True)
        try:  # separate process per config so a crashed flow can't poison the next one
            extra = (["--single-tx"] if a.single_tx else []) + [x for kv in a.set or [] for x in ("--set", kv)]
            p = subprocess.run([sys.executable, __file__, "record", "--fps", str(fps), "--seconds", str(a.seconds),
                                "--lead", "0", "--no-save", *extra], capture_output=True, text=True, timeout=a.seconds + 120)
            line = next((l for l in p.stdout.splitlines() if l.startswith("SUMMARY ")), None)
            s = json.loads(line[8:]) if line else {"fps_cfg": fps, "error": (p.stderr or p.stdout)[-300:]}
        except subprocess.TimeoutExpired:
            s = {"fps_cfg": fps, "error": "timeout"}
        rows.append(s)
    print(f"\n{'cfg':>5} {'total/s':>8} {'per-Tx/s':>14} {'gaps':>5} {'lag s':>6} {'bins':>5} {'bin cm':>7} {'range m':>14}  host / radar")
    for s in rows:
        if "per_tx_fps" not in s:
            print(f"{s['fps_cfg']:>5}  FAILED: {s.get('error')}")
            continue
        ptx = "/".join(f"{v:.0f}" for v in s["per_tx_fps"].values())
        host_ok = s["error"] is None and s["seq_gaps"] == 0 and s["host_lag_growth_s"] < 0.2
        radar_ok = all(abs(v - s["fps_cfg"]) / s["fps_cfg"] < 0.05 for v in s["per_tx_fps"].values())
        print(f"{s['fps_cfg']:>5} {s['total_frames_per_s']:>8.0f} {ptx:>14} {s['seq_gaps']:>5} {s['host_lag_growth_s']:>6.2f} "
              f"{s['bins']:>5} {s['bin_length'] * 100:>7.2f} {s['range_m'][0]:>6.2f}..{s['range_m'][1]:<6.2f}  "
              f"{'keeps up' if host_ok else 'FALLS BEHIND'} / {'as configured' if radar_ok else 'DELIVERS LESS'}"
              f"{'  (' + s['error'] + ')' if s['error'] else ''}")


# ----------------------------------------------------------------------------- analysis

def load(fn):
    z = np.load(fn)
    d = z["data"]                                      # (N, rx, IQ, bins), same layout Novelda's plotter uses
    iq = d[:, :, 0, :] + 1j * d[:, :, 1, :]            # (N, rx, bins)
    tx = z["tx"]
    chans, times = [], []
    for t in np.unique(tx):
        for r in range(iq.shape[1]):
            chans.append(iq[tx == t][:, r, :])
            times.append(z["ts"][tx == t])
    n = min(len(c) for c in chans)
    X = np.stack([c[:n] for c in chans])               # (4 virtual channels, slow time, bins)
    t_ms = times[0][:n].astype(float)
    fs = (n - 1) / ((t_ms[-1] - t_ms[0]) / 1000)        # measured per-channel frame rate
    r = float(z["range_offset"]) + np.arange(X.shape[-1]) * float(z["bin_length"])
    return X, fs, r, z


def stft_doppler(X, fs, W, hop):
    win = np.hanning(W)[None, :, None]
    starts = np.arange(0, X.shape[1] - W + 1, hop)
    S = np.empty((len(starts), W))
    for i, s0 in enumerate(starts):
        F = np.fft.fftshift(np.fft.fft(X[:, s0:s0 + W, :] * win, axis=1), axes=1)
        S[i] = (np.abs(F) ** 2).sum(axis=(0, 2))       # non-coherent sum over channels and range bins
    fd = np.fft.fftshift(np.fft.fftfreq(W, 1 / fs))
    return S, fd, (starts + W / 2) / fs


def calib_carrier(X, r):
    """Metal plate moved slowly along the beam: baseband phase = -4*pi*R/lambda, R from envelope peak."""
    x = X[0]
    amp = np.abs(x)
    k = np.argmax(amp, axis=1)
    pk = amp[np.arange(len(k)), k]
    valid = pk > 10 * np.median(amp)
    # longest contiguous run of frames with a clear target
    best, cur, start = (0, 0), 0, 0
    for i, v in enumerate(valid):
        cur = cur + 1 if v else 0
        if cur == 1:
            start = i
        if cur > best[1] - best[0]:
            best = (start, i + 1)
    a, b = best
    if b - a < 50:
        return None
    k = np.clip(k[a:b], 1, x.shape[1] - 2)
    idx = np.arange(a, b)
    y0, y1, y2 = amp[idx, k - 1], amp[idx, k], amp[idx, k + 1]
    delta = 0.5 * (y0 - y2) / np.where(y0 - 2 * y1 + y2 == 0, -1e-9, y0 - 2 * y1 + y2)
    R = r[k] + delta * (r[1] - r[0])
    ph = np.unwrap(np.angle(x[idx, k]))
    if np.ptp(R) < 0.3:
        return {"error": f"target only moved {np.ptp(R):.2f} m, need > 0.3 m"}
    slope, icpt = np.polyfit(R, ph, 1)
    resid = ph - (slope * R + icpt)
    r2 = 1 - resid.var() / ph.var()
    lam = 4 * np.pi / abs(slope)
    return {"frames": int(b - a), "moved_m": float(np.ptp(R)), "lambda_cm": lam * 100, "fc_ghz": C / lam / 1e9, "r2": float(r2)}


def cmd_analyze(a):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    X, fs, r, z = load(a.file)
    lead = float(z["lead"])
    m = (r >= a.rmin) & (r <= a.rmax)
    X, r = X[:, :, m], r[m]
    X = X - X.mean(axis=1, keepdims=True)              # static (clutter) removal
    nch, T, B = X.shape
    lam = C / (a.fc_ghz * 1e9)

    # range-time map, block-averaged to ~50 Hz
    k = max(1, int(round(fs / 50)))
    P = (np.abs(X) ** 2).sum(axis=0)[: T // k * k].reshape(T // k, k, B).mean(axis=1)
    t_rt = (np.arange(P.shape[0]) + 0.5) * k / fs

    # Doppler-time (micro-Doppler) spectrogram
    W = int(2 ** np.ceil(np.log2(max(16, fs * a.win))))
    hop = max(1, W // 8)
    S, fd, t_s = stft_doppler(X, fs, W, hop)
    Sdb = 10 * np.log10(S + 1e-12)
    dc = np.abs(fd) < 1.5 * fs / W
    E = S[:, ~dc].sum(axis=1)
    Edb = 10 * np.log10(E + 1e-12)
    base = t_s < max(lead, 1.0) if lead else np.ones_like(t_s, bool)
    noise_db = np.median(Sdb[base][:, ~dc], axis=0).mean() if base.any() else np.median(Sdb[:, ~dc])
    thr = noise_db + a.snr
    ext = np.array([np.abs(fd[(row > thr) & ~dc]).max() if np.any((row > thr) & ~dc) else 0.0 for row in Sdb])
    nyq = fs / 2
    edge = np.abs(fd) > 0.9 * nyq
    edge_hits = int(np.sum((Sdb[:, edge] > thr).any(axis=1)))
    ipk = int(np.argmax(E))

    # where is the moving thing (range) before vs after the action?
    Pm = P.sum(axis=1)
    act = Pm > np.median(Pm) * 10 ** (a.snr / 10)
    cen = (P * r).sum(axis=1) / (P.sum(axis=1) + 1e-12)
    rng = {}
    if act.sum() > 4:
        ia = np.flatnonzero(act)
        n_half = max(2, int(0.5 * 50))
        rng = {"active_s": [float(t_rt[ia[0]]), float(t_rt[ia[-1]])],
               "range_start_m": float(np.median(cen[ia[:n_half]])),
               "range_end_m": float(np.median(cen[ia[-n_half:]]))}

    # range-Doppler at the moment of strongest motion
    s0 = int(np.clip(round(t_s[ipk] * fs - W / 2), 0, T - W))
    F = np.fft.fftshift(np.fft.fft(X[:, s0:s0 + W, :] * np.hanning(W)[None, :, None], axis=1), axes=1)
    RD = 10 * np.log10((np.abs(F) ** 2).sum(axis=0) + 1e-12)   # (Doppler, range)

    met = {
        "file": str(a.file), "label": str(z["label"]), "fps_cfg": int(z["fps_cfg"]), "fs_per_channel_measured": fs,
        "channels": nch, "frames_per_channel": T, "range_bins_used": B, "bin_cm": float(r[1] - r[0]) * 100,
        "range_used_m": [float(r[0]), float(r[-1])],
        "stft_window_frames": W, "stft_window_s": W / fs, "doppler_res_hz": fs / W, "nyquist_hz": nyq,
        "assumed_fc_ghz": a.fc_ghz, "v_max_unambiguous_mps": nyq * lam / 2, "v_res_mps": fs / W * lam / 2,
        "noise_floor_db": float(noise_db), "peak_motion_db": float(Edb.max()), "motion_snr_db": float(Edb.max() - np.median(Edb)),
        "peak_motion_t_s": float(t_s[ipk]),
        "doppler_extent_max_hz": float(ext.max()), "doppler_extent_max_frac_nyquist": float(ext.max() / nyq),
        "v_extent_max_mps": float(ext.max() * lam / 2),
        "windows_with_energy_near_nyquist": edge_hits,
        "aliasing_suspect": bool(edge_hits > 0),
        **rng,
        "model_input_shapes_per_3s": {
            "doppler_time": [W, int(3 * fs / hop)],
            "range_time": [B, int(3 * fs / k)],
            "range_doppler_seq": [int(3 * fs / hop), W, B],
        },
    }
    if a.calib:
        met["calib"] = calib_carrier(X, r)

    print(json.dumps(met, indent=2))
    base_fn = Path(a.file).with_suffix("")
    Path(str(base_fn) + "_metrics.json").write_text(json.dumps(met, indent=2))
    np.savez(str(base_fn) + "_maps.npz", doppler_time=Sdb, fd=fd, t_doppler=t_s, range_time=10 * np.log10(P + 1e-12),
             t_range=t_rt, r=r, rd_peak=RD)

    fig, ax = plt.subplots(2, 2, figsize=(14, 9))
    vmax = Sdb[:, ~dc].max()
    im = ax[0, 0].imshow(10 * np.log10(P.T + 1e-12), aspect="auto", origin="lower", cmap="viridis",
                         extent=[t_rt[0], t_rt[-1], r[0], r[-1]])
    ax[0, 0].set(title="range-time (static removed)", xlabel="s", ylabel="range m")
    fig.colorbar(im, ax=ax[0, 0])
    im = ax[0, 1].imshow(Sdb.T, aspect="auto", origin="lower", cmap="jet", vmin=vmax - 50, vmax=vmax,
                         extent=[t_s[0], t_s[-1], fd[0], fd[-1]])
    ax[0, 1].set(title=f"Doppler-time  (Nyquist ±{nyq:.0f} Hz ≈ ±{nyq * lam / 2:.1f} m/s @ {a.fc_ghz} GHz)",
                 xlabel="s", ylabel="Doppler Hz")
    fig.colorbar(im, ax=ax[0, 1])
    im = ax[1, 0].imshow(RD, aspect="auto", origin="lower", cmap="jet", vmin=RD.max() - 50, vmax=RD.max(),
                         extent=[r[0], r[-1], fd[0], fd[-1]])
    ax[1, 0].set(title=f"range-Doppler at t={t_s[ipk]:.2f}s (peak motion)", xlabel="range m", ylabel="Doppler Hz")
    fig.colorbar(im, ax=ax[1, 0])
    ax[1, 1].plot(t_s, Edb, label="motion energy")
    ax[1, 1].axhline(np.median(Edb), ls=":", c="gray", label="median")
    if lead:
        ax[1, 1].axvline(lead, c="r", ls="--", label="ACT NOW cue")
    ax2 = ax[1, 1].twinx()
    ax2.plot(t_s, ext, c="tab:orange", alpha=0.7, label="Doppler extent Hz")
    ax2.axhline(0.9 * nyq, c="tab:orange", ls="--", lw=0.8)
    ax2.set_ylabel("Doppler extent Hz")
    ax[1, 1].set(title="motion energy + Doppler extent", xlabel="s", ylabel="dB")
    ax[1, 1].legend(loc="upper left")
    fig.suptitle(f"{Path(a.file).name}  |  {fs:.0f} fr/s per channel, {nch} channels, {B} bins")
    fig.tight_layout()
    png = str(base_fn) + ".png"
    fig.savefig(png, dpi=110)
    print(f"\nplot: {png}")


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = p.add_subparsers(dest="cmd", required=True)
    t = sp.add_parser("throughput")
    t.add_argument("--fps", type=int, nargs="+", default=[10, 100, 250, 500], choices=sorted(PRESETS))
    t.add_argument("--seconds", type=float, default=8)
    t.set_defaults(func=cmd_throughput)
    for q in (t, r := sp.add_parser("record")):
        q.add_argument("--single-tx", action="store_true", help="Tx0 only (2 channels instead of 4)")
        q.add_argument("--set", action="append", metavar="KEY=VAL", help='override RadarSource, e.g. --set IterationsPerFrame=37')
    r.add_argument("--fps", type=int, default=500, choices=sorted(PRESETS))
    r.add_argument("--seconds", type=float, default=10, help="total duration incl. lead")
    r.add_argument("--lead", type=float, default=3, help="still baseline before the ACT NOW cue")
    r.add_argument("--label", default="")
    r.add_argument("--no-save", action="store_true")
    r.add_argument("--out", help="exact .npz path (default: data/<time>_<fps>fps_<label>.npz)")
    r.add_argument("--meta", help="JSON string stored in the .npz as 'meta'")
    r.add_argument("--beep", action="store_true", help="audible start / ACT NOW / stop cues")
    r.set_defaults(func=cmd_record)
    an = sp.add_parser("analyze")
    an.add_argument("file")
    an.add_argument("--rmin", type=float, default=0.8, help="below ~0.8 m the Tx->Rx leakage fakes wideband Doppler")
    an.add_argument("--rmax", type=float, default=6.0)
    an.add_argument("--win", type=float, default=0.25, help="STFT window in seconds")
    an.add_argument("--snr", type=float, default=10, help="dB above noise counted as signal")
    an.add_argument("--fc-ghz", type=float, default=7.3, help="carrier for m/s conversion (unverified, see --calib)")
    an.add_argument("--calib", action="store_true")
    an.set_defaults(func=cmd_analyze)
    a = p.parse_args()
    a.func(a)


if __name__ == "__main__":
    main()
