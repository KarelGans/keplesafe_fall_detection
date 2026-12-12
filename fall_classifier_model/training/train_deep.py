"""Model 2 (deep): small CNN (or CNN-LSTM) on 4 s micro-Doppler + range-time maps.

  python train_deep.py --arch cnn     --out results/deep_cnn     --model models/deep_cnn.pt
  python train_deep.py --arch cnnlstm --out results/deep_cnnlstm --model models/deep_cnnlstm.pt

Same windows, splits and metrics as train_simple.py. No early stopping / epoch picking on the test fold: a fixed
one-cycle schedule is used and the last epoch is kept. Several seeds per split show how much results move with
initialisation (small data).
"""
import argparse
import json
import math
import time
from pathlib import Path

import numpy as np
import torch
import torch.nn.functional as F

import dataset as ds
import evaluate as ev
import models
import radar_features as rf


def load_maps(cache, W, recs, fd):
    fc = Path(cache).with_name("window_maps.npz")
    if fc.exists() and fc.stat().st_mtime > Path(cache).stat().st_mtime:
        z = np.load(fc)
        if len(z["Xd"]) == len(W):
            return z["Xd"], z["Xr"]
    t = time.time()
    Xd, Xr = ds.map_arrays(recs, W, fd)
    np.savez(fc, Xd=Xd, Xr=Xr)
    print(f"window maps: {Xd.shape} {Xr.shape} in {time.time() - t:.1f}s")
    return Xd, Xr


def augment(d, r, max_rshift=10):
    """d (B,1,128,T), r (B,1,R,T) in 0..1 (= 0..45 dB above noise)."""
    B, dev = d.shape[0], d.device
    # mirror the Doppler axis: falling towards vs away from the radar (bin 64 = 0 Hz stays in place)
    flip = (torch.rand(B, device=dev) < 0.5).view(B, 1, 1, 1)
    d = torch.where(flip, torch.roll(torch.flip(d, [2]), 1, 2), d)
    # signal-to-noise change: same motion closer / farther from the radar (-6..+3 dB)
    g = torch.empty(B, 1, 1, 1, device=dev).uniform_(-6, 3) / ds.CLIP_DB
    d = torch.where(d > 0, (d + g).clamp(0, 1), d)
    r = torch.where(r > 0, (r + g).clamp(0, 1), r)
    # shift along range (+-0.7 m) so the absolute position of the mats is not learnt
    R, T = r.shape[2], r.shape[3]
    sh = torch.randint(-max_rshift, max_rshift + 1, (B,), device=dev)
    src = torch.arange(R, device=dev)[None, :] - sh[:, None]
    valid = ((src >= 0) & (src < R)).float()[:, None, :, None]
    r = torch.gather(r, 2, src.clamp(0, R - 1)[:, None, :, None].expand(B, 1, R, T)) * valid
    # light SpecAugment: one Doppler band (<= 12 bins) and one short time span (<= 0.3 s) zeroed, half the time
    m = torch.rand(B, device=dev) < 0.5
    f0 = torch.randint(0, d.shape[2] - 12, (B,), device=dev)
    fw = torch.randint(0, 13, (B,), device=dev)
    fi = torch.arange(d.shape[2], device=dev)[None, :]
    fmask = ((fi >= f0[:, None]) & (fi < (f0 + fw)[:, None]) & m[:, None]).float()[:, None, :, None]
    t0 = torch.randint(0, T - 6, (B,), device=dev)
    tw = torch.randint(0, 7, (B,), device=dev)
    ti = torch.arange(T, device=dev)[None, :]
    tmask = ((ti >= t0[:, None]) & (ti < (t0 + tw)[:, None]) & m[:, None]).float()[:, None, None, :]
    d = d * (1 - fmask) * (1 - tmask)
    r = r * (1 - tmask)
    return d, r


def fit(arch, Xd, Xr, y, seed, epochs, bs, lr, wd, dev, verbose=False, aug=True):
    torch.manual_seed(seed)
    np.random.seed(seed)
    model = models.build(arch, Xd.shape[1], Xr.shape[1]).to(dev)
    xd, xr = torch.from_numpy(Xd).to(dev), torch.from_numpy(Xr).to(dev)       # float16 on the GPU (~150 MB)
    yt = torch.from_numpy(y.astype(np.float32)).to(dev)
    n, npos = len(y), int(y.sum())
    pos_weight = torch.tensor((n - npos) / max(1, npos), device=dev)
    opt = torch.optim.AdamW(model.parameters(), lr=lr, weight_decay=wd)
    spe = max(1, n // bs)                                   # full batches only: fixed shapes, no BN on tiny batches
    sched = torch.optim.lr_scheduler.OneCycleLR(opt, max_lr=lr, total_steps=epochs * spe, pct_start=0.2)
    amp = dict(device_type=dev.type, dtype=torch.bfloat16, enabled=dev.type == "cuda")
    for ep in range(epochs):
        model.train()
        perm = torch.randperm(n, device=dev)
        tot = torch.zeros((), device=dev)
        for b in range(spe):
            i = perm[b * bs:(b + 1) * bs]
            d, r = xd[i].float().unsqueeze(1), xr[i].float().unsqueeze(1)
            if aug:
                d, r = augment(d, r)
            with torch.autocast(**amp):
                logit = model(d, r)
            loss = F.binary_cross_entropy_with_logits(logit.float(), yt[i], pos_weight=pos_weight)
            opt.zero_grad(set_to_none=True)
            loss.backward()
            opt.step()
            sched.step()
            tot += loss.detach()
        if verbose and (ep % 10 == 9 or ep == epochs - 1):
            print(f"    epoch {ep + 1:>3}/{epochs}  loss {float(tot) / spe:.4f}", flush=True)
    return model


@torch.no_grad()
def predict(model, Xd, Xr, dev, bs=256):
    """Batches of 256: the 2D CNN's first layers need ~0.5 GB at this size (2 GB at 1024), which matters on a 6 GB
    card shared with the desktop; cached blocks are handed back afterwards so the next fold starts clean."""
    model.eval()
    out = []
    amp = dict(device_type=dev.type, dtype=torch.bfloat16, enabled=dev.type == "cuda")
    for b in range(0, len(Xd), bs):
        d = torch.from_numpy(Xd[b:b + bs]).to(dev).float().unsqueeze(1)
        r = torch.from_numpy(Xr[b:b + bs]).to(dev).float().unsqueeze(1)
        with torch.autocast(**amp):
            logit = model(d, r)
        out.append(torch.sigmoid(logit.float()).cpu().numpy())
    if dev.type == "cuda":
        torch.cuda.empty_cache()
    return np.concatenate(out) if out else np.zeros(0, np.float32)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--arch", default="cnn", choices=sorted(models.ARCHS))
    ap.add_argument("--cache", default="cache/maps.npz")
    ap.add_argument("--out", default=None)
    ap.add_argument("--model", default=None)
    ap.add_argument("--epochs", type=int, default=40)
    ap.add_argument("--bs", type=int, default=64)
    ap.add_argument("--lr", type=float, default=2e-3)
    ap.add_argument("--wd", type=float, default=1e-2)
    ap.add_argument("--seeds", type=int, nargs="+", default=[0, 1, 2])
    ap.add_argument("--splits", nargs="+", default=["loso", "grouped"])
    ap.add_argument("--no-final", action="store_true")
    ap.add_argument("--no-aug", action="store_true", help="train without data augmentation (ablation)")
    a = ap.parse_args()
    out = Path(a.out or f"results/deep_{a.arch}")
    out.mkdir(parents=True, exist_ok=True)
    model_path = Path(a.model or f"models/deep_{a.arch}.pt")
    model_path.parent.mkdir(parents=True, exist_ok=True)
    dev = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    torch.backends.cudnn.benchmark = True

    recs, info = rf.load_cache(a.cache)
    W = ds.make_windows(recs)
    Xd, Xr = load_maps(a.cache, W, recs, info["fd"])
    print(f"{a.arch}: {models.n_params(models.build(a.arch, Xd.shape[1], Xr.shape[1])):,} parameters, device {dev}"
          + (f" ({torch.cuda.get_device_name(0)})" if dev.type == "cuda" else ""))
    hp = {k: getattr(a, k) for k in ("arch", "epochs", "bs", "lr", "wd", "seeds", "no_aug")}

    results = {"hparams": hp}
    split_fns = {"loso": ds.loso_splits, "grouped": ds.grouped_splits}
    for kind in a.splits:
        splits = list(split_fns[kind](W))
        keys = ds.stream_keys(kind, W)
        per_seed, ps = {}, []
        for seed in a.seeds:
            p = np.full(len(W), np.nan)
            t = time.time()
            for name, tr, te in splits:
                trl = tr & (W.label >= 0)
                m = fit(a.arch, Xd[trl], Xr[trl], W.label[trl], seed, a.epochs, a.bs, a.lr, a.wd, dev, aug=not a.no_aug)
                p[te] = predict(m, Xd[te], Xr[te], dev)
            np.save(out / f"oof_{kind}_seed{seed}.npy", p)
            per_seed[seed] = ev.summarize(recs, W, p, keys)
            ps.append(p)
            print(ev.fmt_row(f"{a.arch} {kind} seed{seed}", per_seed[seed]) + f"  [{time.time() - t:.0f}s]", flush=True)
        pm = np.mean(ps, axis=0)
        np.save(out / f"oof_{kind}_mean.npy", pm)
        results[kind] = {"per_seed": per_seed, "seed_mean_prob": ev.summarize(recs, W, pm, keys),
                         "curve_seed0": ev.operating_curve(recs, W, ps[0], keys).tolist(),
                         "curve_seed_mean": ev.operating_curve(recs, W, pm, keys).tolist()}
        print(ev.fmt_row(f"{a.arch} {kind} avg-of-seeds prob", results[kind]["seed_mean_prob"]), flush=True)
        (out / "metrics.json").write_text(json.dumps(results, indent=1, default=ev.to_json))

    if not a.no_final:
        lab = W.label >= 0
        t = time.time()
        m = fit(a.arch, Xd[lab], Xr[lab], W.label[lab], a.seeds[0], a.epochs, a.bs, a.lr, a.wd, dev, verbose=True,
                aug=not a.no_aug)
        torch.save({"state_dict": m.state_dict(), "arch": a.arch, "n_dop": Xd.shape[1], "n_rng": Xr.shape[1],
                    "win_s": ds.WIN_S, "hop_steps": ds.HOP, "clip_db": ds.CLIP_DB, "rmin": info["rmin"],
                    "rmax": info["rmax"], "hparams": hp}, model_path)
        print(f"final model on all data [{time.time() - t:.0f}s] -> {model_path}")
    (out / "metrics.json").write_text(json.dumps(results, indent=1, default=ev.to_json))


if __name__ == "__main__":
    main()
