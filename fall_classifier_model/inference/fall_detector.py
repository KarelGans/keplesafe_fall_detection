"""Fall detector for the X7 UWB radar: raw frames in, a fall probability every 0.25 s and alarms out.

This is a self-contained copy of the training pipeline (training/radar_features.py, dataset.py, models.py), so this
folder can be copied to another machine on its own. Needs numpy + torch, Python 3.10+ (the radar SDK needs 3.10).

    import fall_detector as fd
    rec = fd.load_recording("clip.npz")
    det = fd.FallDetector()                 # models/deep_cnnlstm.pt and its threshold from models/thresholds.json
    det.set_range_axis(rec.r)
    for d in det.push(rec.frames):          # frames in any chunk size: same windows as in training, also live
        print(d.t_end, d.prob, d.alarm)

Pipeline (must stay identical to training):
  frames (500/s, 2 Rx) -> range bins 0.8-6.6 m -> STFT over slow time (0.256 s Hann window, every 50 ms) with the
  mean of every STFT window removed (static clutter) -> Doppler-time (128 bins) and range-time maps in dB ->
  4 s windows (80 columns) every 0.25 s, each in dB above its own noise floor, clipped to 0..45 dB -> network ->
  fall probability. An alarm is raised when the probability reaches the threshold; above-threshold windows less
  than 5 s after the previous one belong to the same alarm.
"""
import json
import warnings
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import torch
import torch.nn as nn

HERE = Path(__file__).resolve().parent
MODEL_DIR = HERE / "models"
DEFAULT_MODEL = MODEL_DIR / "deep_cnnlstm.pt"

# ----------------------------------------------------------------------------- constants (= training)
FS = 500.0              # frames/s in 1tx500 mode (1 Tx x 2 Rx)
STFT_WIN = 128          # 0.256 s
STFT_HOP = 25           # 50 ms -> 20 map columns per second
DC_HALF_WIDTH = 2       # Doppler bins either side of 0 Hz left out of the range-time map
WIN = 80                # model window: 80 columns = 4 s
HOP = 5                 # a new window every 5 columns = 0.25 s
CLIP_DB = 45.0          # dB above the window's noise floor, clipped to 0..45 and scaled to 0..1
HF_NOISE_HZ = 200.0     # |Doppler| above this is (nearly) pure noise: used as the noise floor
REFRACTORY_S = 5.0      # above-threshold windows less than 5 s apart are one alarm


# ----------------------------------------------------------------------------- networks (= training/models.py)

def conv_bn(cin, cout):
    return [nn.Conv2d(cin, cout, 3, padding=1, bias=False), nn.BatchNorm2d(cout), nn.ReLU(inplace=True)]


class Branch2D(nn.Module):
    def __init__(self, cin, chans):
        super().__init__()
        layers = []
        for c in chans:
            layers += conv_bn(cin, c) + conv_bn(c, c) + [nn.MaxPool2d(2)]
            cin = c
        self.net = nn.Sequential(*layers)
        self.out_dim = 2 * cin

    def forward(self, x):
        h = self.net(x)
        return torch.cat([h.mean((2, 3)), h.amax((2, 3))], 1)


class FallCNN(nn.Module):
    def __init__(self, n_dop=128, n_rng=81):
        super().__init__()
        coord = torch.abs(torch.arange(n_dop) - n_dop // 2).float() / (n_dop // 2)
        self.register_buffer("coord", coord.view(1, 1, n_dop, 1))
        self.dop = Branch2D(2, (16, 32, 64))
        self.rng = Branch2D(1, (8, 16, 32))
        self.head = nn.Sequential(nn.Dropout(0.3), nn.Linear(self.dop.out_dim + self.rng.out_dim, 64),
                                  nn.ReLU(inplace=True), nn.Dropout(0.3), nn.Linear(64, 1))

    def forward(self, d, r):
        d = torch.cat([d, self.coord.expand(d.shape[0], 1, -1, d.shape[3])], 1)
        return self.head(torch.cat([self.dop(d), self.rng(r)], 1)).squeeze(1)


class SpecEncoder(nn.Module):
    def __init__(self, cin, chans, n_freq, flatten):
        super().__init__()
        layers = []
        for i, c in enumerate(chans):
            layers += conv_bn(cin, c) + [nn.MaxPool2d((2, 2) if i == len(chans) - 1 else (2, 1))]
            cin = c
            n_freq //= 2
        self.net = nn.Sequential(*layers)
        self.flatten = flatten
        self.out_dim = cin * n_freq if flatten else 2 * cin

    def forward(self, x):
        h = self.net(x)
        if self.flatten:
            return h.permute(0, 3, 1, 2).flatten(2)
        return torch.cat([h.mean(2), h.amax(2)], 1).transpose(1, 2)


class FallCNNLSTM(nn.Module):
    def __init__(self, n_dop=128, n_rng=81, hidden=64):
        super().__init__()
        self.dop = SpecEncoder(1, (16, 32, 32), n_dop, flatten=True)
        self.rng = SpecEncoder(1, (8, 16, 16), n_rng, flatten=False)
        self.proj = nn.Sequential(nn.Linear(self.dop.out_dim + self.rng.out_dim, 96), nn.ReLU(inplace=True),
                                  nn.Dropout(0.2))
        self.lstm = nn.LSTM(96, hidden, batch_first=True, bidirectional=True)
        self.head = nn.Sequential(nn.Dropout(0.3), nn.Linear(4 * hidden, 1))

    def forward(self, d, r):
        z = torch.cat([self.dop(d), self.rng(r)], 2)
        h, _ = self.lstm(self.proj(z))
        return self.head(torch.cat([h.mean(1), h.amax(1)], 1)).squeeze(1)


ARCHS = {"cnn": FallCNN, "cnnlstm": FallCNNLSTM}


def load_model(path=DEFAULT_MODEL, device="cpu"):
    """-> (network in eval mode, checkpoint info: arch, n_dop, n_rng, rmin, rmax, ...)."""
    b = torch.load(path, map_location="cpu", weights_only=True)
    model = ARCHS[b["arch"]](n_dop=b["n_dop"], n_rng=b["n_rng"])
    model.load_state_dict(b["state_dict"])
    return model.to(device).eval(), {k: v for k, v in b.items() if k != "state_dict"}


def default_threshold(model_path):
    """Threshold saved next to the model (models/thresholds.json), chosen on cross-validation during training."""
    f = Path(model_path).with_name("thresholds.json")
    th = json.loads(f.read_text()).get(Path(model_path).name, {}).get("threshold") if f.exists() else None
    if th is None:
        warnings.warn(f"no threshold for {Path(model_path).name} in {f}; using 0.5")
        return 0.5
    return float(th)


# ----------------------------------------------------------------------------- recordings

@dataclass
class Recording:
    path: Path
    frames: np.ndarray        # (N, rx=2, IQ=2, bins) float32, as written by the recorder
    r: np.ndarray             # range of every bin (m)
    lead: float               # seconds of standing still before the cue (0 = no cue)
    activity: str             # the file's 'label' field (the recorders store the activity name there)
    meta: dict = field(default_factory=dict)
    seq_gaps: int = 0         # lost frames: timing is slightly off after a gap

    @property
    def duration(self):
        return len(self.frames) / FS


def load_recording(path):
    """Read a .npz from x7_gui.py / record_dataset.py / x7_probe.py / live.py --record."""
    z = np.load(path)          # allow_pickle stays False: the files hold only arrays and strings
    d = z["data"]
    fps = int(z["fps_cfg"]) if "fps_cfg" in z.files else int(FS)
    n_tx = len(np.unique(z["tx"])) if "tx" in z.files else 1
    if fps != int(FS) or n_tx != 1 or d.ndim != 4 or d.shape[2] != 2:
        raise ValueError(f"the model needs 1tx500 recordings (500 frames/s, one Tx); this one has {fps} frames/s, "
                         f"{n_tx} Tx, data shape {d.shape}")
    gaps = int(np.sum(np.diff(z["seq"].astype(np.int64)) != 1)) if "seq" in z.files else 0
    meta = json.loads(str(z["meta"])) if "meta" in z.files else {}
    r = float(z["range_offset"]) + np.arange(d.shape[-1]) * float(z["bin_length"])
    return Recording(Path(path), d, r, float(z["lead"]) if "lead" in z.files else 0.0,
                     str(z["label"]) if "label" in z.files else "", meta, gaps)


# ----------------------------------------------------------------------------- streaming detector

def doppler_axis():
    return np.fft.fftshift(np.fft.fftfreq(STFT_WIN, 1 / FS))


def column_time(k):
    """Centre time (s from the first frame) of map column k, whose STFT window starts at frame 25 * k."""
    return (np.asarray(k) * STFT_HOP + STFT_WIN / 2) / FS


@dataclass
class Decision:
    t_start: float            # window start (s from the first frame)
    t_end: float              # window end = the moment the decision is available
    prob: float               # fall probability
    alarm: bool               # this window raised a new alarm


class FallDetector:
    """Feed raw radar frames in order, in chunks of any size; get one Decision per completed 4 s window.

    The windows are exactly those of the training pipeline (window k covers map columns 5k..5k+79 counted from the
    first frame pushed), so a recording gives the same probabilities offline as it would have given live.
    keep_maps=True keeps every map column (for plots); otherwise only what the next window needs stays in memory.
    """

    def __init__(self, model_path=DEFAULT_MODEL, threshold=None, device="cpu", refractory_s=REFRACTORY_S,
                 keep_maps=False):
        self.model_path = Path(model_path)
        self.device = torch.device(device)
        self.model, self.info = load_model(self.model_path, self.device)
        self.arch = self.info["arch"]
        self.rmin, self.rmax = float(self.info["rmin"]), float(self.info["rmax"])
        self.n_rng = int(self.info["n_rng"])
        self.threshold = float(threshold) if threshold is not None else default_threshold(self.model_path)
        self.refractory_s = float(refractory_s)
        self.keep_maps = keep_maps
        self.fd = doppler_axis()
        self._hf = np.abs(self.fd) > HF_NOISE_HZ
        self._moving = np.abs(np.arange(STFT_WIN) - STFT_WIN // 2) > DC_HALF_WIDTH
        self._hann = np.hanning(STFT_WIN).astype(np.float32)[None, :, None, None]
        self._ar = np.arange(STFT_WIN)
        self.mask, self.r = None, None
        self.reset()

    def reset(self):
        """Start a new stream (the range axis is kept)."""
        self.n_frames = 0             # frames pushed so far
        self.n_cols = 0               # map columns computed so far
        self.alarms = []              # (t_end, prob) of every alarm
        self._buf, self._buf0 = None, 0                       # frames a future STFT window still needs
        self._next_frame = 0                                  # first frame of the next STFT window
        self._D = np.zeros((0, STFT_WIN), np.float32)         # Doppler-time columns (dB) from column _col0 on
        self._R = np.zeros((0, self.n_rng if self.mask is None else int(self.mask.sum())), np.float32)
        self._col0 = 0
        self._next_win = 0                                    # first column of the next window
        self._last_above = -np.inf

    def set_range_axis(self, r):
        """Range (m) of every bin delivered by the radar: range_offset + k * bin_length."""
        r = np.asarray(r, float)
        self.mask = (r >= self.rmin) & (r <= self.rmax)
        if int(self.mask.sum()) != self.n_rng:
            warnings.warn(f"{int(self.mask.sum())} range bins in {self.rmin}-{self.rmax} m, the model was trained "
                          f"with {self.n_rng}: is the radar configured as for the training data?")
        self.r = r[self.mask]
        self._R = np.zeros((0, int(self.mask.sum())), np.float32)

    def push(self, frames):
        """frames: (n, rx, IQ=2, bins) float as the recorder stores them, or complex (n, rx, bins)."""
        if self.mask is None:
            raise RuntimeError("call set_range_axis() before push()")
        f = np.asarray(frames)
        if f.ndim == 4:
            x = (f[:, :, 0, :] + 1j * f[:, :, 1, :]).astype(np.complex64)[:, :, self.mask]
        else:
            x = f.astype(np.complex64)[:, :, self.mask]
        self._buf = x if self._buf is None else np.concatenate([self._buf, x])
        self.n_frames += len(x)
        starts = np.arange(self._next_frame, self.n_frames - STFT_WIN + 1, STFT_HOP)
        if len(starts):
            D, R = self._stft(starts - self._buf0)
            self._D, self._R = np.concatenate([self._D, D]), np.concatenate([self._R, R])
            self.n_cols += len(starts)
            self._next_frame = int(starts[-1]) + STFT_HOP
            self._buf = self._buf[self._next_frame - self._buf0:]     # older frames are never needed again
            self._buf0 = self._next_frame
        return self._windows()

    def maps(self):
        """(column times, Doppler-time dB (T, 128), range-time dB (T, R)) of the kept columns."""
        return column_time(np.arange(self._col0, self.n_cols)), self._D, self._R

    # -- internals
    def _stft(self, starts, chunk=256):
        D = np.empty((len(starts), STFT_WIN), np.float32)
        R = np.empty((len(starts), self._R.shape[1]), np.float32)
        for c in range(0, len(starts), chunk):
            s = starts[c:c + chunk]
            seg = self._buf[s[:, None] + self._ar[None, :]]               # (k, win, rx, bins)
            seg = seg - seg.mean(axis=1, keepdims=True)                   # static clutter removal
            F = np.fft.fftshift(np.fft.fft(seg * self._hann, axis=1), axes=1)
            P = (F.real ** 2 + F.imag ** 2).sum(axis=2)                   # (k, win, bins), summed over Rx
            D[c:c + len(s)] = P.sum(axis=2)
            R[c:c + len(s)] = P[:, self._moving, :].sum(axis=1)
        return (10 * np.log10(D + 1e-12)).astype(np.float32), (10 * np.log10(R + 1e-12)).astype(np.float32)

    def _windows(self):
        ws = np.arange(self._next_win, self.n_cols - WIN + 1, HOP)
        if not len(ws):
            return []
        Xd = np.empty((len(ws), STFT_WIN, WIN), np.float16)
        Xr = np.empty((len(ws), self._R.shape[1], WIN), np.float16)
        for i, s in enumerate(ws - self._col0):
            D, R = self._D[s:s + WIN], self._R[s:s + WIN]
            Xd[i] = np.clip((D - np.median(D[:, self._hf])).T, 0, CLIP_DB) / CLIP_DB
            Xr[i] = np.clip((R - np.median(R)).T, 0, CLIP_DB) / CLIP_DB
        p = self._predict(Xd, Xr)
        out = []
        for s, pi in zip(ws, p):
            t1 = float(column_time(s + WIN - 1))
            alarm = False
            if pi >= self.threshold:
                if t1 - self._last_above > self.refractory_s:
                    alarm = True
                    self.alarms.append((t1, float(pi)))
                self._last_above = t1
            out.append(Decision(float(column_time(s)), t1, float(pi), alarm))
        self._next_win = int(ws[-1]) + HOP
        if not self.keep_maps:
            cut = self._next_win - self._col0
            self._D, self._R, self._col0 = self._D[cut:], self._R[cut:], self._next_win
        return out

    @torch.no_grad()
    def _predict(self, Xd, Xr, bs=256):
        out = []
        for b in range(0, len(Xd), bs):
            d = torch.from_numpy(Xd[b:b + bs]).float().unsqueeze(1).to(self.device)
            r = torch.from_numpy(Xr[b:b + bs]).float().unsqueeze(1).to(self.device)
            out.append(torch.sigmoid(self.model(d, r)).cpu().numpy())
        return np.concatenate(out)


def run_recording(rec, detector, chunk_s=60.0):
    """Push a whole recording through the detector (in chunks, so long files need little extra memory)."""
    detector.reset()
    detector.set_range_axis(rec.r)
    step = max(1, int(chunk_s * FS))
    out = []
    for i in range(0, len(rec.frames), step):
        out += detector.push(rec.frames[i:i + step])
    return out
