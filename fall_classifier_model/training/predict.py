"""Run a trained fall model over a recording (.npz written by x7_gui.py / record_dataset.py) and list the alarms.

  python predict.py ../data/UWB_Dataset/GD3/s02/bedroom/20261211_182720_1tx500.npz
  python predict.py <clip.npz> --model models/simple_rf.joblib --plot alarms.png

The model scores one 4 s window every 0.25 s (the same windows it was trained and evaluated on); an alarm is raised
when the fall probability crosses the threshold, and further crossings within 5 s count as the same alarm.
"""
import argparse
import json
from pathlib import Path

import numpy as np

import dataset as ds
import evaluate as ev
import radar_features as rf

HERE = Path(__file__).resolve().parent


def recording_maps(path, rmin=rf.RMIN, rmax=rf.RMAX):
    iq, r, lead = rf.load_iq(path)
    dt, rt, t, rr, fd = rf.stft_maps(iq, r, rmin, rmax)
    rec = rf.Recording(file=str(path), subject="", activity="", label=0, lead=lead, t=t,
                       dt_db=(10 * np.log10(dt + 1e-12)).astype(np.float32),
                       rt_db=(10 * np.log10(rt + 1e-12)).astype(np.float32))
    return rec, rr, fd


class FallModel:
    """Loads either the Random Forest (.joblib) or a deep model (.pt) and scores windows of one recording."""

    def __init__(self, path, device=None):
        self.path = Path(path)
        if self.path.suffix == ".joblib":
            import joblib
            b = joblib.load(self.path)          # our own file (sklearn models are stored with pickle)
            self.kind, self.model = "rf", b["model"]
            self.rmin, self.rmax = b["rmin"], b["rmax"]
        else:
            import torch
            import models
            b = torch.load(self.path, map_location="cpu", weights_only=True)
            self.kind = "deep"
            self.device = torch.device(device or ("cuda" if torch.cuda.is_available() else "cpu"))
            self.model = models.build(b["arch"], b["n_dop"], b["n_rng"])
            self.model.load_state_dict(b["state_dict"])
            self.model.to(self.device).eval()
            self.rmin, self.rmax = b["rmin"], b["rmax"]

    def score(self, rec, rr, fd):
        W = ds.make_windows([rec])
        if self.kind == "rf":
            return W, self.model.predict_proba(ds.feature_matrix([rec], W, fd, rr))[:, 1]
        import torch
        Xd, Xr = ds.map_arrays([rec], W, fd)
        out = []
        with torch.no_grad():
            for b in range(0, len(W), 256):
                d = torch.from_numpy(Xd[b:b + 256]).float().unsqueeze(1).to(self.device)
                r = torch.from_numpy(Xr[b:b + 256]).float().unsqueeze(1).to(self.device)
                out.append(torch.sigmoid(self.model(d, r)).cpu().numpy())
        return W, np.concatenate(out) if out else np.zeros(0, np.float32)


def default_threshold(model_path):
    f = HERE / "models" / "thresholds.json"
    if f.exists():
        th = json.loads(f.read_text())
        return th.get(Path(model_path).name, {}).get("threshold", 0.5)
    return 0.5


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("files", nargs="+")
    ap.add_argument("--model", default=str(HERE / "models" / "deep_cnnlstm.pt"))
    ap.add_argument("--threshold", type=float, help="default: models/thresholds.json, else 0.5")
    ap.add_argument("--plot", help="PNG with the fall probability over time (first file only)")
    a = ap.parse_args()
    m = FallModel(a.model)
    thr = a.threshold if a.threshold is not None else default_threshold(a.model)
    print(f"model {Path(a.model).name}, threshold {thr:.3f}")
    for i, f in enumerate(a.files):
        rec, rr, fd = recording_maps(f, m.rmin, m.rmax)
        W, p = m.score(rec, rr, fd)
        n, times = ev.count_alarms(W.t1, p >= thr)
        print(f"{f}: {rec.t[-1]:.1f} s, max fall probability {p.max():.3f}, "
              f"{n} alarm(s)" + (" at " + ", ".join(f"{t:.1f}s" for t in times) if n else ""))
        if a.plot and i == 0:
            import matplotlib
            matplotlib.use("Agg")
            import matplotlib.pyplot as plt
            fig, ax = plt.subplots(figsize=(9, 2.6))
            ax.plot(W.t1, p, color="#257de0", lw=1.5)
            ax.axhline(thr, color="#666666", lw=0.8)
            for t in times:
                ax.axvline(t, color="#ec4647", lw=1)
            ax.set(ylim=(0, 1.02), xlabel="time (s), end of each 4 s window", ylabel="fall probability",
                   title=f"{Path(f).name}: {n} alarm(s) at threshold {thr:.2f}")
            for s in ("top", "right"):
                ax.spines[s].set_visible(False)
            fig.tight_layout()
            fig.savefig(a.plot, dpi=130)
            print(f"plot: {a.plot}")


if __name__ == "__main__":
    main()
