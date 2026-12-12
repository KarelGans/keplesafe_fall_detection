"""Windows, labels, splits and the two kinds of model input (hand-crafted features / normalised maps).

Window = 4 s of the 20 Hz maps (80 steps), taken every 0.25 s.
  * non-fall recordings: every window is non-fall (0)
  * fall clips: a window is FALL (1) when the located fall moment lies 1..3 s into it; every other window of a fall
    clip is ambiguous (-1): it holds only part of the fall or only the stand-still / lie-still around it. Ambiguous
    windows are never trained on and never scored as window samples; they are still scored in the streaming
    (event-level) evaluation, where the question is just "was this fall detected".
"""
from dataclasses import dataclass

import numpy as np

import radar_features as rf

WIN_S = 4.0
WIN = int(round(WIN_S * rf.STEP_HZ))     # 80 steps
HOP = 5                                  # 0.25 s
POS_LO_S, POS_HI_S = 1.0, 3.0            # fall moment position inside a FALL window (s from window start)
SEG_S = 30.0                             # non-fall recordings are cut into 30 s blocks for the grouped CV
CLIP_DB = 45.0                           # map dB above noise floor mapped to [0, 1]
HF_NOISE_HZ = 200.0                      # |Doppler| above this is (nearly) only noise -> noise floor estimate


@dataclass
class Windows:
    rec: np.ndarray       # recording index into recs
    start: np.ndarray     # first step
    label: np.ndarray     # 1 fall, 0 non-fall, -1 ambiguous
    t0: np.ndarray        # window start (s)
    t1: np.ndarray        # window end (s) = decision time when streaming
    subject: np.ndarray
    group: np.ndarray     # grouped-CV unit: one fall clip, or one 30 s block of a non-fall recording
    crosses: np.ndarray   # window spans two 30 s blocks (left out of the grouped CV to avoid overlap leakage)

    def __len__(self):
        return len(self.rec)


def make_windows(recs, hop=HOP):
    cols = {k: [] for k in ("rec", "start", "label", "t0", "t1", "subject", "group", "crosses")}
    for i, x in enumerate(recs):
        starts = np.arange(0, len(x.t) - WIN + 1, hop)
        t0, t1 = x.t[starts], x.t[starts + WIN - 1]
        if x.label == 1:
            rel = x.event_t - t0
            lab = np.where((rel >= POS_LO_S) & (rel <= POS_HI_S), 1, -1)
            grp = np.array([f"r{i}"] * len(starts))
            crosses = np.zeros(len(starts), bool)
        else:
            lab = np.zeros(len(starts), int)
            b0, b1 = (t0 // SEG_S).astype(int), (t1 // SEG_S).astype(int)
            grp = np.array([f"r{i}b{b}" for b in b0])
            crosses = b0 != b1
        for k, v in (("rec", np.full(len(starts), i)), ("start", starts), ("label", lab), ("t0", t0), ("t1", t1),
                     ("subject", np.array([x.subject] * len(starts))), ("group", grp), ("crosses", crosses)):
            cols[k].append(v)
    return Windows(**{k: np.concatenate(v) for k, v in cols.items()})


# ----------------------------------------------------------------------------- normalisation

def norm_window(x, s, fd):
    """Doppler-time and range-time of one window in dB above that window's own noise floor."""
    D = x.dt_db[s:s + WIN]
    R = x.rt_db[s:s + WIN]
    Dn = D - np.median(D[:, np.abs(fd) > HF_NOISE_HZ])
    Rn = R - np.median(R)
    return Dn, Rn


def map_arrays(recs, W, fd):
    """CNN input: (n, 128, 80) Doppler-time and (n, R, 80) range-time, 0..1 (= 0..45 dB above noise), float16."""
    nb = recs[0].rt_db.shape[1]
    Xd = np.empty((len(W), len(fd), WIN), np.float16)
    Xr = np.empty((len(W), nb, WIN), np.float16)
    for k in range(len(W)):
        Dn, Rn = norm_window(recs[W.rec[k]], W.start[k], fd)
        Xd[k] = np.clip(Dn.T, 0, CLIP_DB) / CLIP_DB
        Xr[k] = np.clip(Rn.T, 0, CLIP_DB) / CLIP_DB
    return Xd, Xr


# ----------------------------------------------------------------------------- hand-crafted features

FEATURE_NAMES = [
    # overall motion energy (dB above noise, per Doppler bin)
    "E_max", "E_mean", "E_std", "E_p90", "active_frac",
    # fast motion |f| >= 40 Hz (~0.8 m/s)
    "H_max", "H_mean", "H_p90", "H_dur",
    # Doppler envelope = fastest velocity with >10 dB, Hz
    "env_max", "env_mean", "env_p90", "env_pos_max", "env_neg_max", "env_jump_max", "env_rise",
    # power-weighted Doppler centroid / bandwidth, Hz
    "cent_absmax", "cent_std", "bw_max", "bw_mean", "asym_at_peak",
    # timing: where is the burst and what happens before / after it
    "peak_pos", "E_pre", "E_post", "drop_after", "rise_before", "H_post", "burst_len",
    # range: how much the moving target travels / spreads (no absolute position on purpose)
    "rng_spread_max", "rng_spread_mean", "rc_travel", "rc_std", "rc_speed_max", "R_max",
]


def _db_mean(p, axis):
    return 10 * np.log10(np.mean(p, axis=axis) + 1e-12)


def window_features(Dn, Rn, fd, r):
    T = Dn.shape[0]
    p = 10 ** (Dn / 10)                                   # noise ~ 1
    mv = np.abs(fd) > rf.DC_HALF_WIDTH * (fd[1] - fd[0]) + 1e-9
    hi = np.abs(fd) >= 40
    E = _db_mean(p[:, mv], 1)
    H = _db_mean(p[:, hi], 1)
    strong = (Dn > 10) & mv[None, :]
    absf = np.abs(fd)[None, :]
    env = np.where(strong, absf, 0).max(axis=1)
    env_pos = np.where(strong & (fd[None, :] > 0), fd[None, :], 0).max(axis=1)
    env_neg = np.where(strong & (fd[None, :] < 0), -fd[None, :], 0).max(axis=1)
    q = np.clip(p[:, mv] - 1, 0, None)
    qs = q.sum(axis=1) + 1e-9
    f = fd[mv]
    cent = (q * f).sum(axis=1) / qs
    bw = np.sqrt((q * (f[None, :] - cent[:, None]) ** 2).sum(axis=1) / qs)
    moving = E > 3
    cent = np.where(moving, cent, 0)
    bw = np.where(moving, bw, 0)

    k = 5                                                  # 0.25 s smoothing to find the burst
    Hs = np.convolve(H, np.ones(k) / k, mode="same")
    ip = int(np.argmax(Hs))
    s1 = int(rf.STEP_HZ)                                   # 1 s in steps
    pre = E[max(0, ip - 2 * s1):max(1, ip - s1 // 2)]
    post = E[min(T - 1, ip + 3 * s1 // 4):]
    E_pre = pre.mean() if len(pre) else E[0]
    E_post = post.mean() if len(post) else E[-1]
    pos_hi = p[ip, fd >= 40].sum()
    neg_hi = p[ip, fd <= -40].sum()
    burst = Hs > (Hs.max() - 6)
    # contiguous run of "burst" around the peak
    a = ip
    while a > 0 and burst[a - 1]:
        a -= 1
    b = ip
    while b < T - 1 and burst[b + 1]:
        b += 1

    # range: active bins and motion-weighted range centroid
    pr = np.clip(10 ** (Rn / 10) - 1, 0, None)
    act_r = (Rn > 10).sum(axis=1)
    rsum = pr.sum(axis=1)
    rc = (pr * r[None, :]).sum(axis=1) / (rsum + 1e-9)
    ok = act_r >= 2
    if ok.sum() >= 4:
        rcv = rc[ok]
        travel = float(np.abs(np.median(rcv[-max(2, len(rcv) // 4):]) - np.median(rcv[:max(2, len(rcv) // 4)])))
        rc_std = float(rcv.std())
        rc_speed = float(np.abs(np.diff(np.convolve(rcv, np.ones(3) / 3, mode="valid"))).max() * rf.STEP_HZ) if len(rcv) > 4 else 0.0
    else:
        travel = rc_std = rc_speed = 0.0

    return np.array([
        E.max(), E.mean(), E.std(), np.percentile(E, 90), moving.mean(),
        H.max(), H.mean(), np.percentile(H, 90), (H > 6).mean(),
        env.max(), env.mean(), np.percentile(env, 90), env_pos.max(), env_neg.max(),
        np.abs(np.diff(env)).max(), env[ip] - env[max(0, ip - s1)],
        np.abs(cent).max(), cent.std(), bw.max(), bw.mean(), abs(pos_hi - neg_hi) / (pos_hi + neg_hi + 1e-9),
        ip / (T - 1), E_pre, E_post, E[ip] - E_post, E[ip] - E_pre, H[-s1:].mean(), (b - a + 1) / rf.STEP_HZ,
        act_r.max(), act_r.mean(), travel, rc_std, rc_speed, Rn.max(),
    ], np.float32)


def feature_matrix(recs, W, fd, r):
    X = np.empty((len(W), len(FEATURE_NAMES)), np.float32)
    for k in range(len(W)):
        Dn, Rn = norm_window(recs[W.rec[k]], W.start[k], fd)
        X[k] = window_features(Dn, Rn, fd, r)
    return X


# ----------------------------------------------------------------------------- splits

def loso_splits(W):
    """Leave-one-subject-out: train on one person, test on the other (new-person generalisation)."""
    for s in np.unique(W.subject):
        yield f"test_{s}", W.subject != s, W.subject == s


def grouped_splits(W, k=5, seed=0):
    """Both subjects in training; whole fall clips / 30 s non-fall blocks held out (new-recording generalisation)."""
    from sklearn.model_selection import StratifiedGroupKFold
    keep = ~W.crosses
    y = (W.label != 0).astype(int)
    cv = StratifiedGroupKFold(n_splits=k, shuffle=True, random_state=seed)
    for f, (_, te) in enumerate(cv.split(np.zeros(len(W)), y, W.group)):
        test = np.zeros(len(W), bool)
        test[te] = True
        yield f"fold{f}", keep & ~test, keep & test


def stream_keys(split_kind, W):
    """Unit of continuous evaluation: whole recordings for LOSO, 30 s blocks / clips for the grouped CV."""
    return W.rec.astype(str) if split_kind == "loso" else W.group
