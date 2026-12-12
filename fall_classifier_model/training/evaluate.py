"""Metrics shared by both models.

window level : ROC-AUC, PR-AUC, sensitivity / specificity / precision / F1 at a threshold (ambiguous windows excluded)
event level  : the model is run as a detector over every test recording, one 4 s window every 0.25 s
  * fall detected  = some window that contains the fall moment scores >= threshold
  * false alarm    = an above-threshold window on a NON-FALL recording more than REFRACTORY_S after the previous
                     above-threshold window (so one continuous alarm counts once); reported per hour
"""
import numpy as np
from sklearn.metrics import average_precision_score, roc_auc_score

REFRACTORY_S = 5.0
THRESHOLDS = np.round(np.linspace(0.01, 0.99, 99), 2)


def window_metrics(y, p, thr=0.5):
    m = (y >= 0) & np.isfinite(p)
    y, p = y[m], p[m]
    pred = p >= thr
    tp = int((pred & (y == 1)).sum())
    fp = int((pred & (y == 0)).sum())
    fn = int((~pred & (y == 1)).sum())
    tn = int((~pred & (y == 0)).sum())
    sens = tp / max(1, tp + fn)
    spec = tn / max(1, tn + fp)
    prec = tp / (tp + fp) if tp + fp else float("nan")
    f1 = 2 * prec * sens / (prec + sens) if tp else 0.0
    return {"n_fall_windows": int((y == 1).sum()), "n_nonfall_windows": int((y == 0).sum()),
            "roc_auc": float(roc_auc_score(y, p)), "pr_auc": float(average_precision_score(y, p)),
            "sensitivity": sens, "specificity": spec, "precision": prec, "f1": f1,
            "balanced_acc": (sens + spec) / 2, "tp": tp, "fp": fp, "fn": fn, "tn": tn}


def _streams(recs, W, p, keys):
    """Yield (recording, window indices sorted by time) for every evaluated stream."""
    idx = np.flatnonzero(np.isfinite(p))
    for k in np.unique(keys[idx]):
        j = idx[keys[idx] == k]
        yield recs[W.rec[j[0]]], j[np.argsort(W.t0[j])]


def count_alarms(t, above, refractory=REFRACTORY_S):
    n, last, times = 0, -np.inf, []
    for tt, a in zip(t, above):
        if a:
            if tt - last > refractory:
                n += 1
                times.append(float(tt))
            last = tt
    return n, times


def event_metrics(recs, W, p, keys, thr=0.5, refractory=REFRACTORY_S, detail=False):
    det, lat, missed = [], [], []
    n_fa, hours, fa_list = 0, 0.0, []
    for x, j in _streams(recs, W, p, keys):
        if x.label == 1:
            c = j[(W.t0[j] <= x.event_t) & (W.t1[j] >= x.event_t)]
            hit = c[p[c] >= thr]
            det.append(len(hit) > 0)
            if len(hit):
                lat.append(float(W.t1[hit].min() - x.event_t))
            else:
                missed.append(x.file)
        else:
            hours += float(W.t1[j].max() - W.t0[j].min()) / 3600
            n, times = count_alarms(W.t1[j], p[j] >= thr, refractory)
            n_fa += n
            fa_list += [(x.file, t) for t in times]
    out = {"falls": len(det), "falls_detected": int(np.sum(det)), "detection_rate": float(np.mean(det)) if det else float("nan"),
           "nonfall_hours": hours, "false_alarms": n_fa, "false_alarms_per_hour": n_fa / hours if hours else float("nan"),
           "median_latency_s": float(np.median(lat)) if lat else float("nan")}
    if detail:
        out["missed_falls"] = missed
        out["false_alarm_at"] = fa_list
    return out


def operating_curve(recs, W, p, keys, thresholds=THRESHOLDS):
    rows = []
    for t in thresholds:
        e = event_metrics(recs, W, p, keys, thr=t)
        rows.append((float(t), e["detection_rate"], e["false_alarms_per_hour"]))
    return np.array(rows)


def summarize(recs, W, p, keys, thr=0.5):
    """Everything for one set of out-of-fold predictions."""
    return {"window": window_metrics(W.label, p, thr), "event": event_metrics(recs, W, p, keys, thr, detail=True)}


def to_json(obj):
    """json.dumps default= hook for numpy scalars / arrays."""
    if isinstance(obj, np.generic):
        return obj.item()
    if isinstance(obj, np.ndarray):
        return obj.tolist()
    raise TypeError(type(obj).__name__)


def fmt_row(name, s):
    w, e = s["window"], s["event"]
    return (f"{name:<28} ROC-AUC {w['roc_auc']:.3f}  PR-AUC {w['pr_auc']:.3f}  sens {w['sensitivity']:.3f}  "
            f"spec {w['specificity']:.3f}  F1 {w['f1']:.3f} | falls detected {e['falls_detected']}/{e['falls']} "
            f"({e['detection_rate']:.1%})  false alarms {e['false_alarms']} in {e['nonfall_hours'] * 60:.1f} min "
            f"= {e['false_alarms_per_hour']:.1f}/h")
