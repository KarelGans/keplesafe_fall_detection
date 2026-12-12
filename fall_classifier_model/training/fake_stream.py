"""'Fake inference' on one continuous recording.

Real daily-activity pieces and real fall clips of ONE person are spliced into a single recording; detectors that were
trained only on the OTHER person then run over it window by window, as they would run live.

  python fake_stream.py --subject s02            # s02's recordings, detectors trained on s01 only
  python fake_stream.py --subject s01 --falls 4 --seed 1

Writes ../data/synthetic/stream_<subject>_seed<k>.npz in the recorder's own format (predict.py and x7_viewer.py can
open it), results/fake_stream_<subject>_seed<k>.png and a printed summary.

Splicing: every piece has its own static background removed and neighbouring pieces are cross-faded over 0.5 s, so
a join does not look like a sudden movement. Joins are marked on the plot: an alarm right at a join would be an
artefact of the splice, not something the radar could see.
Do not score the final models (trained on all data) on these streams: they have seen every piece.
"""
import argparse
import json
from pathlib import Path

import numpy as np

import dataset as ds
import evaluate as ev
import predict
import radar_features as rf

HERE = Path(__file__).resolve().parent
DATA = HERE.parent / "data" / "UWB_Dataset"
SYN = HERE.parent / "data" / "synthetic"
CACHE = HERE / "cache" / "maps.npz"
XFADE = int(0.5 * rf.FS)
CHUNK_S = 45.0
INK, INK2, AXIS, GRID = "#191919", "#666666", "#c2c2c2", "#e7e7e7"
COLORS = {"rf": "#257de0", "cnn": "#f47230", "cnnlstm": "#00b894"}      # same slots as the comparison figure
DETECTORS = [("cnnlstm", "CNN-LSTM", "deep_cnnlstm.pt"), ("cnn", "2D CNN", "deep_cnn.pt"),
             ("rf", "Random Forest", "simple_rf.joblib")]


# ----------------------------------------------------------------------------- building the stream

def plan(recs, subject, n_falls, minutes, rng):
    mine = [x for x in recs if x.subject == subject]
    falls = [x for x in mine if x.label == 1]
    chunks = []
    for x in (x for x in mine if x.label == 0):
        dur = float(x.t[-1]) + 0.2
        n = max(1, int(np.ceil(dur / CHUNK_S)))
        edges = np.linspace(0, dur, n + 1)
        chunks += [(x, a, b) for a, b in zip(edges[:-1], edges[1:])]
    order = rng.permutation(len(chunks))
    picked, total = [], 0.0
    for i in order:
        if total >= minutes * 60:
            break
        picked.append(chunks[i])
        total += chunks[i][2] - chunks[i][1]
    n_falls = min(n_falls, len(falls), len(picked) - 1)
    fall_pick = [falls[i] for i in rng.choice(len(falls), n_falls, replace=False)]
    gaps = sorted(rng.choice(np.arange(1, len(picked)), n_falls, replace=False))   # fall goes before piece g
    seq, fi = [], 0
    for k, c in enumerate(picked):
        if fi < n_falls and k == gaps[fi]:
            seq.append((fall_pick[fi], None, None))
            fi += 1
        seq.append(c)
    return seq


def load_piece(rec, a_s, b_s):
    iq, r, _ = rf.load_iq(DATA / rec.file)
    a = 0 if a_s is None else int(round(a_s * rf.FS))
    b = len(iq) if b_s is None else min(len(iq), int(round(b_s * rf.FS)))
    p = iq[a:b]
    return p - p.mean(axis=0, keepdims=True), iq.mean(axis=0)


def splice(pieces, k=XFADE):
    """Join pieces with a raised-cosine cross-fade. Each piece is first shifted by a constant so its static level at
    the join matches the end of the previous piece: a constant per range bin is invisible to the model (it removes
    the mean in every 0.256 s window), but a step at the join would look like a sudden movement."""
    w = (0.5 - 0.5 * np.cos(np.linspace(0, np.pi, k))).astype(np.float32)[:, None, None]
    out, starts, n = [], [], 0
    for i, p in enumerate(pieces):
        if i == 0:
            out, starts, n = [p], [0], len(p)
            continue
        prev = out.pop()
        p = p - p[:k].mean(axis=0, keepdims=True) + prev[-k:].mean(axis=0, keepdims=True)
        out += [prev[:-k], prev[-k:] * (1 - w) + p[:k] * w, p[k:]]
        starts.append(n - k)
        n += len(p) - k
    return np.concatenate(out), starts


def build(subject, n_falls, minutes, seed):
    recs, info = rf.load_cache(CACHE)
    seq = plan(recs, subject, n_falls, minutes, np.random.default_rng(seed))
    pieces, bg = [], None
    for rec, a, b in seq:
        p, mean = load_piece(rec, a, b)
        pieces.append(p)
        bg = mean if bg is None else bg
    x, starts = splice(pieces)
    x = x + bg[None]                                       # a normal-looking static background (removed again by the model)
    segs = []
    for (rec, a, b), s, p in zip(seq, starts, pieces):
        t0 = s / rf.FS
        seg = {"file": rec.file, "activity": rec.activity, "label": "fall" if rec.label == 1 else "non_fall",
               "start_s": round(t0, 3), "end_s": round(t0 + len(p) / rf.FS, 3)}
        if rec.label == 1:
            seg["fall_at_s"] = round(t0 + rec.event_t, 3)
            seg["fall_distance_m"] = round(rf.fall_distance(rec, info["r"]), 1)
        else:
            seg["source_from_s"], seg["source_to_s"] = round(a, 2), round(b, 2)
        segs.append(seg)
    return x, segs


def save_recording(path, x, segs, subject, seed):
    z = np.load(DATA / segs[0]["file"])
    n = len(x)
    data = np.stack([x.real, x.imag], axis=2).astype(np.float32)        # (frames, rx, IQ, bins) like the recorder
    meta = {"synthetic": True, "subject": subject, "seed": seed, "note": "spliced from real clips by fake_stream.py",
            "falls_at_s": [s["fall_at_s"] for s in segs if "fall_at_s" in s], "segments": segs}
    path.parent.mkdir(parents=True, exist_ok=True)
    np.savez(path, data=data, tx=np.zeros(n, np.int8), seq=np.arange(n), ts=np.arange(n) * 2, host=np.arange(n) * 0.002,
             fps_cfg=500, lead=0.0, label="synthetic", overrides="{}", meta=json.dumps(meta),
             range_offset=float(z["range_offset"]), bin_length=float(z["bin_length"]))


# ----------------------------------------------------------------------------- detectors trained on the other person

def other_person_models(other):
    """{key: path} of the three detectors trained with the usual recipe on `other` only (cached in models/loso/)."""
    mdir = HERE / "models" / "loso"
    mdir.mkdir(parents=True, exist_ok=True)
    paths = {key: mdir / (f"simple_rf_trained_on_{other}.joblib" if key == "rf" else f"deep_{key}_trained_on_{other}.pt")
             for key, _, _ in DETECTORS}
    if all(p.exists() for p in paths.values()):
        return paths
    recs, info = rf.load_cache(CACHE)
    W = ds.make_windows(recs)
    tr = (W.subject == other) & (W.label >= 0)
    if not paths["rf"].exists():
        import joblib
        import train_simple as tsim
        _, _, _, X = tsim.load_features(CACHE, CACHE.with_name("features.npz"))
        m = tsim.make_model().fit(X[tr], W.label[tr])
        joblib.dump({"model": m, "features": ds.FEATURE_NAMES, "win_s": ds.WIN_S, "hop_steps": ds.HOP,
                     "rmin": info["rmin"], "rmax": info["rmax"], "trained_on": other}, paths["rf"])
    for arch in ("cnnlstm", "cnn"):
        if paths[arch].exists():
            continue
        import torch
        import train_deep as td
        dev = torch.device("cuda" if torch.cuda.is_available() else "cpu")
        Xd, Xr = td.load_maps(CACHE, W, recs, info["fd"])
        m = td.fit(arch, Xd[tr], Xr[tr], W.label[tr], seed=0, epochs=40, bs=64, lr=2e-3, wd=1e-2, dev=dev)
        torch.save({"state_dict": m.state_dict(), "arch": arch, "n_dop": Xd.shape[1], "n_rng": Xr.shape[1],
                    "win_s": ds.WIN_S, "hop_steps": ds.HOP, "clip_db": ds.CLIP_DB, "rmin": info["rmin"],
                    "rmax": info["rmax"], "trained_on": other}, paths[arch])
        print(f"trained {arch} on {other} only -> {paths[arch]}", flush=True)
    return paths


# ----------------------------------------------------------------------------- scoring + plot

def score_stream(W, p, thr, segs):
    falls = [s for s in segs if "fall_at_s" in s]
    det = [bool((p[(W.t0 <= f["fall_at_s"]) & (W.t1 >= f["fall_at_s"])] >= thr).any()) for f in falls]
    _, onsets = ev.count_alarms(W.t1, p >= thr)
    joins = [s["start_s"] + XFADE / rf.FS / 2 for s in segs[1:]]
    fa = []
    for t in onsets:
        if any(f["fall_at_s"] <= t <= f["end_s"] + 1.0 for f in falls):
            continue                                       # alarm raised by the fall (or the lying-still after it)
        where = next((s for s in segs if s["start_s"] <= t - ds.WIN_S / 2 <= s["end_s"]), segs[-1])
        crosses = any(t - ds.WIN_S <= j <= t for j in joins)   # window contains a splice: may be partly artificial
        fa.append((t, where["activity"] + (" (window crosses a join)" if crosses else "")))
    return det, fa


def style(ax):
    for s in ("top", "right"):
        ax.spines[s].set_visible(False)
    for s in ("left", "bottom"):
        ax.spines[s].set_color(AXIS)
    ax.tick_params(colors=INK2, labelsize=8)


def plot(path, rec, fd, segs, runs, subject, other):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.colors import LinearSegmentedColormap

    blues = LinearSegmentedColormap.from_list("blues", ["#ffffff", "#cce3fd", "#6aabf1", "#2370cd", "#0e3d7e"])
    fig, axs = plt.subplots(1 + len(runs), 1, figsize=(13, 2.4 + 1.5 * len(runs)), sharex=True,
                            gridspec_kw={"height_ratios": [2.2] + [1] * len(runs)})
    D = rec.dt_db - np.median(rec.dt_db[:, np.abs(fd) > ds.HF_NOISE_HZ])
    ax = axs[0]
    ax.imshow(np.clip(D, 0, 40).T, aspect="auto", origin="lower", cmap=blues, vmin=0, vmax=40,
              extent=[rec.t[0], rec.t[-1], fd[0], fd[-1]], interpolation="nearest")
    ax.set_ylim(-220, 220)
    ax.set_ylabel("Doppler (Hz)", fontsize=8.5, color=INK2)
    falls = [s for s in segs if "fall_at_s" in s]
    for s in segs:
        if "fall_at_s" not in s:
            ax.text((s["start_s"] + s["end_s"]) / 2, 205, s["activity"].replace("_", " "), ha="center", va="top",
                    fontsize=7, color=INK2)
    for a in axs:
        for s in segs[1:]:
            a.axvline(s["start_s"] + XFADE / rf.FS / 2, color=AXIS, lw=0.8)
        for f in falls:
            a.axvspan(f["fall_at_s"] - 0.5, f["fall_at_s"] + 1.0, color="#191919", alpha=0.12, lw=0)
    for f in falls:
        ax.text(f["fall_at_s"] + 0.25, -205, "FALL", ha="center", va="bottom", fontsize=7, color=INK, weight="bold")
    style(ax)
    ax.set_title(f"Micro-Doppler of the spliced stream: {subject}'s daily activity with {len(falls)} of {subject}'s "
                 f"falls inserted (grey bands = true falls, thin lines = joins)", fontsize=9.5, color=INK, loc="left")
    for ax, (key, label, W, p, thr, det, fa) in zip(axs[1:], runs):
        style(ax)
        ax.grid(True, axis="y", color=GRID, lw=0.8)
        ax.plot(W.t1, p, color=COLORS[key], lw=1.4)
        ax.axhline(thr, color=INK2, lw=0.9)
        _, onsets = ev.count_alarms(W.t1, p >= thr)
        ax.plot(onsets, [1.06] * len(onsets), "v", color=COLORS[key], ms=7, mec="white", mew=1.5, clip_on=False)
        ax.set_ylim(0, 1.12)
        ax.set_yticks([0, 0.5, 1])
        ax.set_ylabel("fall prob.", fontsize=8.5, color=INK2)
        ax.set_title(f"{label}, trained on {other} only: {sum(det)}/{len(det)} falls detected, {len(fa)} false "
                     f"alarm{'s' if len(fa) != 1 else ''} (threshold {thr:.3f}, ▼ = alarm)", fontsize=9.5,
                     color=INK, loc="left")
    axs[-1].set_xlabel("time (s); probabilities are plotted at the end of each 4 s window", fontsize=8.5, color=INK2)
    fig.text(0.01, 0.003, "Synthetic: real recordings of one person spliced together; the detectors never saw this "
             "person. Thresholds were fixed beforehand from cross-validation.", fontsize=7.5, color=INK2)
    fig.tight_layout(rect=(0, 0.02, 1, 1))
    fig.savefig(path, dpi=130)
    plt.close(fig)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--subject", default="s02", help="person whose recordings make up the stream")
    ap.add_argument("--falls", type=int, default=5)
    ap.add_argument("--minutes", type=float, default=6.0, help="minutes of daily activity in the stream")
    ap.add_argument("--seed", type=int, default=0)
    a = ap.parse_args()
    recs, _ = rf.load_cache(CACHE)
    subjects = sorted({x.subject for x in recs})
    other = next(s for s in subjects if s != a.subject)

    x, segs = build(a.subject, a.falls, a.minutes, a.seed)
    out = SYN / f"stream_{a.subject}_seed{a.seed}.npz"
    save_recording(out, x, segs, a.subject, a.seed)
    del x
    falls = [s for s in segs if "fall_at_s" in s]
    print(f"stream: {out}  ({segs[-1]['end_s'] / 60:.1f} min, {len(segs) - len(falls)} daily-activity pieces, "
          f"{len(falls)} falls at " + ", ".join(f"{f['fall_at_s']:.1f}s" for f in falls) + ")")

    paths = other_person_models(other)
    rec, rr, fd = predict.recording_maps(out)
    runs = []
    for key, label, th_name in DETECTORS:
        m = predict.FallModel(paths[key])
        W, p = m.score(rec, rr, fd)
        thr = predict.default_threshold(th_name)
        det, fa = score_stream(W, p, thr, segs)
        runs.append((key, label, W, p, thr, det, fa))
        print(f"\n{label} (trained on {other} only, threshold {thr:.3f}): {sum(det)}/{len(det)} falls detected, "
              f"{len(fa)} false alarm(s)")
        for f, d in zip(falls, det):
            j = (W.t0 <= f["fall_at_s"]) & (W.t1 >= f["fall_at_s"])
            print(f"   fall at {f['fall_at_s']:7.1f}s  {Path(f['file']).parent.name:<10} {f['fall_distance_m']:.1f} m "
                  f"from radar  max prob {p[j].max():.3f}  {'DETECTED' if d else 'missed'}")
        for t, act in fa:
            print(f"   false alarm at {t:7.1f}s during '{act}'")
    png = HERE / "results" / f"fake_stream_{a.subject}_seed{a.seed}.png"
    plot(png, rec, fd, segs, runs, a.subject, other)
    print(f"\nplot: {png}")


if __name__ == "__main__":
    main()
