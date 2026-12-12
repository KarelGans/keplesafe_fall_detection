"""Model 1 (simple): 34 hand-crafted micro-Doppler / range features per 4 s window + Random Forest.

  python train_simple.py --cache cache/maps.npz --out results/simple_rf --model models/simple_rf.joblib

Evaluated with leave-one-subject-out (train on one person, test on the other) and with a grouped 5-fold CV
(both people in training, whole clips / 30 s blocks held out). The final model is trained on all data.
"""
import argparse
import json
import time
from pathlib import Path

import joblib
import numpy as np
from sklearn.ensemble import RandomForestClassifier

import dataset as ds
import evaluate as ev
import radar_features as rf


def make_model(seed=0):
    return RandomForestClassifier(n_estimators=500, min_samples_leaf=3, max_features="sqrt",
                                  class_weight="balanced_subsample", n_jobs=-1, random_state=seed)


def load_features(cache, feat_cache):
    recs, info = rf.load_cache(cache)
    W = ds.make_windows(recs)
    fc = Path(feat_cache)
    if fc.exists() and fc.stat().st_mtime > Path(cache).stat().st_mtime:
        z = np.load(fc)
        if z["X"].shape == (len(W), len(ds.FEATURE_NAMES)) and list(z["names"]) == ds.FEATURE_NAMES:
            return recs, info, W, z["X"]
    t = time.time()
    X = ds.feature_matrix(recs, W, info["fd"], info["r"])
    np.savez(fc, X=X, names=np.array(ds.FEATURE_NAMES))
    print(f"features: {X.shape} in {time.time() - t:.1f}s")
    return recs, info, W, X


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--cache", default="cache/maps.npz")
    ap.add_argument("--out", default="results/simple_rf")
    ap.add_argument("--model", default="models/simple_rf.joblib")
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    Path(a.model).parent.mkdir(parents=True, exist_ok=True)

    recs, info, W, X = load_features(a.cache, Path(a.cache).with_name("features.npz"))
    print(f"windows: {len(W)}  fall {np.sum(W.label == 1)}  non-fall {np.sum(W.label == 0)}  ambiguous {np.sum(W.label == -1)}")

    results = {}
    for kind, splits in (("loso", ds.loso_splits(W)), ("grouped", ds.grouped_splits(W))):
        p = np.full(len(W), np.nan)
        per_fold = {}
        for name, tr, te in splits:
            trl = tr & (W.label >= 0)
            m = make_model().fit(X[trl], W.label[trl])
            p[te] = m.predict_proba(X[te])[:, 1]
            keys = ds.stream_keys(kind, W)
            q = np.where(te, p, np.nan)
            per_fold[name] = ev.summarize(recs, W, q, keys)
            print(ev.fmt_row(f"RF {kind} {name}", per_fold[name]))
        keys = ds.stream_keys(kind, W)
        results[kind] = {"pooled": ev.summarize(recs, W, p, keys), "folds": per_fold,
                         "curve": ev.operating_curve(recs, W, p, keys).tolist()}
        print(ev.fmt_row(f"RF {kind} POOLED", results[kind]["pooled"]))
        np.save(out / f"oof_{kind}.npy", p)

    final = make_model().fit(X[W.label >= 0], W.label[W.label >= 0])
    joblib.dump({"model": final, "features": ds.FEATURE_NAMES, "win_s": ds.WIN_S, "hop_steps": ds.HOP,
                 "rmin": info["rmin"], "rmax": info["rmax"]}, a.model)
    imp = sorted(zip(ds.FEATURE_NAMES, final.feature_importances_), key=lambda t: -t[1])
    results["feature_importance"] = [(n, float(v)) for n, v in imp]
    print("top features:", ", ".join(f"{n} {v:.3f}" for n, v in imp[:10]))
    (out / "metrics.json").write_text(json.dumps(results, indent=1, default=ev.to_json))
    print(f"saved {a.model} and {out / 'metrics.json'}")


if __name__ == "__main__":
    main()
