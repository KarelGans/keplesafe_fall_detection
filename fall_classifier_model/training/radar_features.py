"""Shared preprocessing for the X7 UWB fall classifier.

Raw clip (.npz from x7_gui.py / record_dataset.py): data (frames, rx=2, IQ=2, range_bins) at 500 frames/s, 1 Tx.

Per recording we compute, on a 20 Hz time grid (one step = 50 ms):
  * doppler-time  (T, 128): micro-Doppler power, STFT over slow time (0.256 s Hann window), summed over Rx and range bins
  * range-time    (T, R)  : moving-target power per range bin (same STFT, near-zero Doppler bins removed)
Static clutter is removed by subtracting the mean inside every STFT window, so furniture and a person standing/lying
perfectly still do not show up; only motion does.

Everything here is numpy-only so the same code can run next to the radar SDK (Python 3.10, numpy 1.26) for live use.
"""
import csv
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

FS = 500.0                 # frames/s per channel in 1tx500 mode
STFT_WIN = 128             # 0.256 s -> Doppler resolution 3.9 Hz (~0.08 m/s at 7.3 GHz)
STFT_HOP = 25              # 50 ms
STEP_HZ = FS / STFT_HOP    # 20 time steps per second
RMIN, RMAX = 0.8, 6.6      # m; below ~0.8 m the Tx->Rx leakage dominates; falls in the data reach ~6 m
DC_HALF_WIDTH = 2          # Doppler bins either side of 0 treated as "static" for the range-time map / energies
CACHE_VERSION = 2


def doppler_axis(win=STFT_WIN, fs=FS):
    return np.fft.fftshift(np.fft.fftfreq(win, 1 / fs))


def load_iq(path):
    """-> complex64 (N, rx, bins), range axis (m), lead (s). Frames are treated as evenly spaced (seq has no gaps)."""
    z = np.load(path)  # allow_pickle stays False: the files only hold arrays and plain strings
    d = z["data"]
    iq = (d[:, :, 0, :] + 1j * d[:, :, 1, :]).astype(np.complex64)
    r = float(z["range_offset"]) + np.arange(d.shape[-1]) * float(z["bin_length"])
    return iq, r, float(z["lead"])


def stft_maps(iq, r, rmin=RMIN, rmax=RMAX, win=STFT_WIN, hop=STFT_HOP, chunk=256):
    """Doppler-time (T, win) and range-time (T, B) power maps (linear), plus step-centre times (s)."""
    m = (r >= rmin) & (r <= rmax)
    x = iq[:, :, m]
    n, nrx, nb = x.shape
    starts = np.arange(0, n - win + 1, hop)
    w = np.hanning(win).astype(np.float32)[None, :, None, None]
    fd = doppler_axis(win)
    moving = np.abs(np.arange(win) - win // 2) > DC_HALF_WIDTH   # fftshifted: bin win//2 is 0 Hz
    dt = np.empty((len(starts), win), np.float32)
    rt = np.empty((len(starts), nb), np.float32)
    ar = np.arange(win)
    for c in range(0, len(starts), chunk):
        s = starts[c:c + chunk]
        seg = x[s[:, None] + ar[None, :]]                         # (k, win, rx, B)
        seg = seg - seg.mean(axis=1, keepdims=True)               # static clutter removal
        F = np.fft.fftshift(np.fft.fft(seg * w, axis=1), axes=1)
        P = (F.real ** 2 + F.imag ** 2).sum(axis=2)               # (k, win, B), non-coherent over Rx
        dt[c:c + len(s)] = P.sum(axis=2)
        rt[c:c + len(s)] = P[:, moving, :].sum(axis=1)
    t = (starts + win / 2) / FS
    return dt, rt, t, r[m], fd


@dataclass
class Recording:
    file: str
    subject: str
    activity: str
    label: int                 # 1 fall, 0 non-fall
    lead: float
    t: np.ndarray              # (T,) step centre times, s
    dt_db: np.ndarray          # (T, 128) doppler-time, dB
    rt_db: np.ndarray          # (T, R) range-time, dB
    event_t: float = np.nan    # fall clips: time of the fall (s), found from the Doppler energy after the cue
    extra: dict = field(default_factory=dict)


def read_manifest(root):
    with open(Path(root) / "manifest.csv", newline="") as f:
        return list(csv.DictReader(f))


def is_fall(label):
    return label.strip().lower() == "fall"


def motion_energy_db(dt_db, fd=None):
    """Total moving (non-DC) Doppler power per step, dB."""
    fd = doppler_axis() if fd is None else fd
    mv = np.abs(fd) > DC_HALF_WIDTH * (fd[1] - fd[0]) + 1e-9
    return 10 * np.log10((10 ** (dt_db[:, mv] / 10)).sum(axis=1) + 1e-12)


def high_doppler_energy_db(dt_db, fd=None, fmin=40.0):
    """Power above |fmin| Hz (~0.8 m/s): fast body motion such as a fall, per step, dB."""
    fd = doppler_axis() if fd is None else fd
    hi = np.abs(fd) >= fmin
    return 10 * np.log10((10 ** (dt_db[:, hi] / 10)).sum(axis=1) + 1e-12)


def locate_fall(t, dt_db, lead, search_s=5.0, smooth_s=0.25):
    """Fall moment in a fall clip: peak of fast-motion (high-Doppler) energy within `search_s` after the cue."""
    e = high_doppler_energy_db(dt_db)
    k = max(1, int(round(smooth_s * STEP_HZ)))
    e = np.convolve(e, np.ones(k) / k, mode="same")
    sel = (t >= lead - 0.25) & (t <= lead + search_s)
    if not sel.any():
        return np.nan
    i = np.flatnonzero(sel)[np.argmax(e[sel])]
    return float(t[i])


def fall_distance(rec, r):
    """Distance (m) of the moving target around the located fall moment (+-0.5 s), motion-weighted mean range."""
    m = np.abs(rec.t - rec.event_t) <= 0.5
    p = np.clip(10 ** ((rec.rt_db[m] - np.median(rec.rt_db)) / 10) - 1, 0, None).sum(axis=0)
    return float((p * r).sum() / (p.sum() + 1e-9))


def build_cache(dataset_root, cache_file, rmin=RMIN, rmax=RMAX, only_ok=True, verbose=True):
    """Compute maps for every manifest row (ok=1) once and store them in one .npz."""
    dataset_root = Path(dataset_root)
    rows = [r for r in read_manifest(dataset_root) if (r["ok"] == "1" or not only_ok)]
    out = {}
    meta = []
    for i, row in enumerate(rows):
        iq, r, lead = load_iq(dataset_root / row["file"])
        dt, rt, t, rr, fd = stft_maps(iq, r, rmin, rmax)
        dt_db = 10 * np.log10(dt + 1e-12).astype(np.float32)
        rt_db = 10 * np.log10(rt + 1e-12).astype(np.float32)
        fall = is_fall(row["label"])
        ev = locate_fall(t, dt_db, lead) if fall else np.nan
        out[f"dt_{i}"], out[f"rt_{i}"], out[f"t_{i}"] = dt_db, rt_db, t.astype(np.float32)
        meta.append([row["file"], row["subject"], row["activity"], int(fall), lead, ev])
        if verbose:
            print(f"[{i + 1:>2}/{len(rows)}] {row['file']:<60} {'FALL' if fall else 'non ':<4} "
                  f"{t[-1]:6.1f}s  T={len(t)}" + (f"  fall@{ev:.2f}s" if fall else ""), flush=True)
    np.savez_compressed(cache_file, version=CACHE_VERSION, rmin=rmin, rmax=rmax, r=rr, fd=fd,
                        meta_file=np.array([m[0] for m in meta]), meta_subject=np.array([m[1] for m in meta]),
                        meta_activity=np.array([m[2] for m in meta]), meta_label=np.array([m[3] for m in meta]),
                        meta_lead=np.array([m[4] for m in meta]), meta_event=np.array([m[5] for m in meta]), **out)


def load_cache(cache_file):
    z = np.load(cache_file)
    recs = []
    for i in range(len(z["meta_file"])):
        recs.append(Recording(file=str(z["meta_file"][i]), subject=str(z["meta_subject"][i]),
                              activity=str(z["meta_activity"][i]), label=int(z["meta_label"][i]),
                              lead=float(z["meta_lead"][i]), t=z[f"t_{i}"], dt_db=z[f"dt_{i}"], rt_db=z[f"rt_{i}"],
                              event_t=float(z["meta_event"][i])))
    return recs, {"r": z["r"], "fd": z["fd"], "rmin": float(z["rmin"]), "rmax": float(z["rmax"])}
