"""Compare the models on the same out-of-fold predictions and write results/summary.md + figures.

  python report.py
"""
import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

import dataset as ds
import evaluate as ev
import radar_features as rf

RES = Path("results")
# categorical slots 1-3 of the reference palette (validated all-pairs for three series)
MODELS = [("simple_rf", "Random Forest (34 features)", "#257de0"),
          ("deep_cnn", "2D CNN", "#f47230"),
          ("deep_cnnlstm", "CNN-LSTM", "#00b894")]
INK, INK2, GRID, AXIS = "#191919", "#666666", "#e7e7e7", "#c2c2c2"
SPLITS = {"loso": "New person (leave-one-subject-out)", "grouped": "Known people (grouped 5-fold)"}
FINE_THR = np.unique(np.concatenate([np.linspace(0, 1, 401), 1 - np.logspace(-5, -1, 40)]))


def style(ax):
    for s in ("top", "right"):
        ax.spines[s].set_visible(False)
    for s in ("left", "bottom"):
        ax.spines[s].set_color(AXIS)
    ax.tick_params(colors=INK2, labelsize=8)
    ax.grid(True, color=GRID, lw=0.8, ls="-")
    ax.set_axisbelow(True)


def oof_sets(name, kind):
    """{'label': probs} for a model: RF has one set, deep models one per seed (+ the seed mean)."""
    d = RES / name
    if name == "simple_rf":
        f = d / f"oof_{kind}.npy"
        return {"single": np.load(f)} if f.exists() else {}
    out = {f.stem.split("_")[-1]: np.load(f) for f in sorted(d.glob(f"oof_{kind}_seed*.npy"))}
    if (d / f"oof_{kind}_mean.npy").exists():
        out["mean"] = np.load(d / f"oof_{kind}_mean.npy")
    return out


def primary(d):
    """The prediction set used for curves: average of seeds if present, else the only / first one."""
    return d.get("mean", d.get("single", next(iter(d.values()))))


def curve_counts(recs, W, p, keys):
    rows = []
    for t in FINE_THR:
        e = ev.event_metrics(recs, W, p, keys, thr=t)
        rows.append((t, e["falls_detected"], e["falls"], e["false_alarms"], e["nonfall_hours"]))
    return np.array(rows, float)


def readouts(c):
    """From a threshold sweep: detection with 0 / <=2 false alarms, and false alarms needed for >=90% detection."""
    det = c[:, 1] / c[:, 2]

    def best_det(max_fa):
        ok = c[:, 3] <= max_fa
        return float(det[ok].max()) if ok.any() else 0.0

    ok90 = det >= 0.9
    fa90 = float(c[ok90, 3].min() / c[0, 4]) if ok90.any() else float("nan")
    return {"det_at_0fa": best_det(0), "det_at_2fa": best_det(2), "fa_per_h_at_90det": fa90}


def fmt_pm(vals, pct=False, nd=3):
    v = np.array(vals, float)
    if pct:
        return f"{100 * v.mean():.0f}%" + (f" ± {100 * v.std():.0f}" if len(v) > 1 else "")
    return f"{v.mean():.{nd}f}" + (f" ± {v.std():.{nd}f}" if len(v) > 1 else "")


def main():
    recs, info = rf.load_cache("cache/maps.npz")
    W = ds.make_windows(recs)
    lines = ["# Fall classifier: model comparison", ""]

    # dataset summary
    lines += ["## Data", "", "| subject | fall clips | non-fall recordings | non-fall minutes | fall windows | non-fall windows |",
              "|---|---|---|---|---|---|"]
    for s in sorted({x.subject for x in recs}):
        fc = [x for x in recs if x.subject == s and x.label == 1]
        nf = [x for x in recs if x.subject == s and x.label == 0]
        m = W.subject == s
        lines.append(f"| {s} | {len(fc)} | {len(nf)} | {sum(x.t[-1] for x in nf) / 60:.1f} | "
                     f"{np.sum(m & (W.label == 1))} | {np.sum(m & (W.label == 0))} |")
    lines += ["", f"Windows: {ds.WIN_S:.0f} s, every {ds.HOP / rf.STEP_HZ:.2f} s. Fall windows contain the fall moment "
              f"{ds.POS_LO_S:.0f}-{ds.POS_HI_S:.0f} s after their start; other windows of fall clips are not trained on.", ""]

    curves, table = {}, {}
    for kind in ("loso", "grouped"):
        keys = ds.stream_keys(kind, W)
        lines += [f"## {SPLITS[kind]}", "",
                  "| model | ROC-AUC | PR-AUC | falls detected, 0 false alarms | falls detected, ≤2 false alarms | "
                  "false alarms/h for ≥90% of falls | at threshold 0.5: falls detected / false alarms per h |",
                  "|---|---|---|---|---|---|---|"]
        for name, label, _ in MODELS:
            sets = oof_sets(name, kind)
            if not sets:
                continue
            per = {k: v for k, v in sets.items() if k != "mean"}
            wm = [ev.window_metrics(W.label, p) for p in per.values()]
            em = [ev.event_metrics(recs, W, p, keys, 0.5) for p in per.values()]
            cs = {k: curve_counts(recs, W, p, keys) for k, p in sets.items()}
            ro = [readouts(cs[k]) for k in per]
            table[(kind, name)] = {"window": wm, "event05": em, "readouts": ro}
            seeds = f" ({len(per)} seeds)" if len(per) > 1 else ""
            lines.append(
                f"| {label}{seeds} | {fmt_pm([m['roc_auc'] for m in wm])} | {fmt_pm([m['pr_auc'] for m in wm])} | "
                f"{fmt_pm([r['det_at_0fa'] for r in ro], pct=True)} | {fmt_pm([r['det_at_2fa'] for r in ro], pct=True)} | "
                f"{fmt_pm([r['fa_per_h_at_90det'] for r in ro], nd=1)} | "
                f"{fmt_pm([e['detection_rate'] for e in em], pct=True)} / {fmt_pm([e['false_alarms_per_hour'] for e in em], nd=1)} |")
            curves[(kind, name)] = primary(cs)
            if "mean" in sets:
                r = readouts(cs["mean"])
                wmm = ev.window_metrics(W.label, sets["mean"])
                lines.append(f"| {label}, average of the seeds' probabilities | {wmm['roc_auc']:.3f} | {wmm['pr_auc']:.3f} | "
                             f"{100 * r['det_at_0fa']:.0f}% | {100 * r['det_at_2fa']:.0f}% | {r['fa_per_h_at_90det']:.1f} | |")
        hrs = curves[(kind, "simple_rf")][0, 4] if (kind, "simple_rf") in curves else float("nan")
        lines += ["", f"Non-fall test data: {hrs * 60:.1f} min in total, so one false alarm = {1 / hrs:.1f} per hour. "
                  "The 0 / ≤2 false-alarm columns pick the best threshold on the test predictions (a ceiling, "
                  "fine for comparing models, not a deployment promise).", ""]

    # figure: operating curves
    fig, axs = plt.subplots(1, 2, figsize=(9, 3.9), sharey=True)
    for ax, kind in zip(axs, ("loso", "grouped")):
        style(ax)
        for name, label, col in MODELS:
            c = curves.get((kind, name))
            if c is None:
                continue
            fa_h = c[:, 3] / c[:, 4]
            det = 100 * c[:, 1] / c[:, 2]
            o = np.lexsort((-det, fa_h))
            x, y = fa_h[o], det[o]
            # upper envelope: best detection reachable at each false-alarm rate
            y = np.maximum.accumulate(y)
            ax.step(np.r_[0, x], np.r_[y[0] if x[0] == 0 else 0, y], where="post", color=col, lw=1.8, label=label)
        ax.set_xlim(0, 60)
        ax.set_ylim(0, 102)
        ax.set_title(SPLITS[kind], fontsize=9.5, color=INK, loc="left")
        ax.set_xlabel("false alarms per hour on non-fall recordings", fontsize=8.5, color=INK2)
    axs[0].set_ylabel("falls detected (%)", fontsize=8.5, color=INK2)
    axs[1].legend(loc="lower right", fontsize=8, frameon=False, labelcolor=INK)
    hrs = curves[("loso", "simple_rf")][0, 4]
    fig.suptitle("Falls detected vs false alarms, out-of-fold predictions, 59 fall clips", fontsize=10.5,
                 color=INK, x=0.01, ha="left")
    fig.text(0.01, 0.005, f"Only {hrs * 60:.0f} min of non-fall data: one false alarm ≈ {1 / hrs:.0f}/h. "
             "Deep models: average of 3 training seeds.", fontsize=7.5, color=INK2)
    fig.tight_layout(rect=(0, 0.04, 1, 0.97))
    fig.savefig(RES / "fig_operating_curves.png", dpi=150)
    plt.close(fig)

    # which activities trigger false alarms (LOSO, each model at the threshold where it catches >= 90% of falls)
    keys = ds.stream_keys("loso", W)
    lines += ["## What the false alarms are (new person, threshold set so each model catches ≥90% of falls)", "",
              "| model | threshold | falls detected | false alarms by activity |", "|---|---|---|---|"]
    for name, label, _ in MODELS:
        sets = oof_sets(name, "loso")
        if not sets:
            continue
        p = primary(sets)
        c = curves[("loso", name)]
        ok = c[:, 1] / c[:, 2] >= 0.9
        if not ok.any():
            continue
        thr = c[ok, 0].max()
        e = ev.event_metrics(recs, W, p, keys, thr=thr, detail=True)
        act = {}
        for f, _ in e["false_alarm_at"]:
            a = next(x.activity for x in recs if x.file == f)
            subj = next(x.subject for x in recs if x.file == f)
            act[f"{subj} {a}"] = act.get(f"{subj} {a}", 0) + 1
        lines.append(f"| {label} | {thr:.3f} | {e['falls_detected']}/{e['falls']} | "
                     + (", ".join(f"{k}: {v}" for k, v in sorted(act.items(), key=lambda t: -t[1])) or "none") + " |")
    lines.append("")

    # does detection depend on how far from the radar the fall happened? (new person, each model at <=2 false alarms)
    r = info["r"]
    dist = {i: rf.fall_distance(x, r) for i, x in enumerate(recs) if x.label == 1}
    bins = [(0, 3.0, "< 3 m"), (3.0, 4.5, "3–4.5 m"), (4.5, 99, "> 4.5 m")]
    missed = {}
    lines += ["## Falls detected by distance from the radar (new person, each model at its ≤2-false-alarm threshold)", "",
              "| model | " + " | ".join(f"{b[2]} ({sum(b[0] <= d < b[1] for d in dist.values())} falls)" for b in bins) + " |",
              "|---|" + "---|" * len(bins)]
    for name, label, _ in MODELS:
        sets = oof_sets(name, "loso")
        if not sets:
            continue
        p = primary(sets)
        c = curves[("loso", name)]
        ok = c[:, 3] <= 2
        thr = c[ok][np.argmax(c[ok, 1]), 0]
        hit = {}
        for i in dist:
            j = np.flatnonzero((W.rec == i) & (W.t0 <= recs[i].event_t) & (W.t1 >= recs[i].event_t))
            hit[i] = bool((p[j] >= thr).any())
        cells = []
        for lo, hi, _ in bins:
            ids = [i for i, d in dist.items() if lo <= d < hi]
            cells.append(f"{sum(hit[i] for i in ids)}/{len(ids)}")
        lines.append(f"| {label} | " + " | ".join(cells) + " |")
        missed[label] = [f"`{recs[i].file}` ({dist[i]:.1f} m)" for i in dist if not hit[i]]
    lines.append("")
    for label, ms in missed.items():
        if len(ms) <= 8:
            lines.append(f"Missed by {label}: " + (", ".join(ms) if ms else "none") + "  ")
    lines.append("")

    # ablation: the same CNN-LSTM recipe trained without data augmentation (new person)
    abl = RES / "ablation_cnnlstm_noaug"
    if list(abl.glob("oof_loso_seed*.npy")):
        keys = ds.stream_keys("loso", W)
        far = [i for i, d in dist.items() if d >= 4.5]
        lines += ["## Effect of data augmentation (CNN-LSTM, new person, mean ± sd over seeds)", "",
                  "| training | ROC-AUC | PR-AUC | falls detected, 0 false alarms | falls detected, ≤2 false alarms | "
                  "falls > 4.5 m detected, ≤2 false alarms |", "|---|---|---|---|---|---|"]
        for tag, d in (("with augmentation", RES / "deep_cnnlstm"), ("without augmentation", abl)):
            ps = [np.load(f) for f in sorted(d.glob("oof_loso_seed*.npy"))]
            wm = [ev.window_metrics(W.label, p) for p in ps]
            ro, farhit = [], []
            for p in ps:
                c = curve_counts(recs, W, p, keys)
                ro.append(readouts(c))
                ok = c[:, 3] <= 2
                thr = c[ok][np.argmax(c[ok, 1]), 0]
                farhit.append(np.mean([(p[(W.rec == i) & (W.t0 <= recs[i].event_t) & (W.t1 >= recs[i].event_t)] >= thr).any()
                                       for i in far]))
            lines.append(f"| {tag} ({len(ps)} seeds) | {fmt_pm([m['roc_auc'] for m in wm])} | {fmt_pm([m['pr_auc'] for m in wm])} | "
                         f"{fmt_pm([x['det_at_0fa'] for x in ro], pct=True)} | {fmt_pm([x['det_at_2fa'] for x in ro], pct=True)} | "
                         f"{fmt_pm(farhit, pct=True)} |")
        lines.append("")

    # default thresholds for the final models: chosen on grouped-CV out-of-fold predictions (both people in
    # training, like the final model): best detection with at most 1 false alarm, middle of that threshold range
    th_out, rows = {}, []
    for name, label, _ in MODELS:
        sets = oof_sets(name, "grouped")
        if not sets:
            continue
        p = sets.get("single", sets.get("seed0", primary(sets)))
        c = curve_counts(recs, W, p, ds.stream_keys("grouped", W))
        ok = c[:, 3] <= 1
        best = c[ok, 1].max()
        cand = c[ok & (c[:, 1] == best), 0]
        thr = float(np.median(cand))
        e = ev.event_metrics(recs, W, p, ds.stream_keys("grouped", W), thr=thr)
        fname = "simple_rf.joblib" if name == "simple_rf" else f"{name}.pt"
        trade = []
        for t in (0.3, 0.5, 0.7, 0.9, 0.95, 0.99):
            et = ev.event_metrics(recs, W, p, ds.stream_keys("grouped", W), thr=t)
            trade.append({"threshold": t, "detection_rate": et["detection_rate"], "false_alarms_per_hour": et["false_alarms_per_hour"]})
        th_out[fname] = {"threshold": thr, "grouped_cv_detection_rate": e["detection_rate"],
                         "grouped_cv_false_alarms_per_hour": e["false_alarms_per_hour"], "tradeoff": trade}
        rows.append(f"| {label} (`{fname}`) | {thr:.3f} | {e['falls_detected']}/{e['falls']} | {e['false_alarms_per_hour']:.1f} | "
                    + " · ".join(f"{t['threshold']}: {100 * t['detection_rate']:.0f}% / {t['false_alarms_per_hour']:.0f}" for t in trade) + " |")
    Path("models").mkdir(exist_ok=True)
    (Path("models") / "thresholds.json").write_text(json.dumps(th_out, indent=1, default=ev.to_json))
    lines += ["## Default thresholds saved for the final models (`models/thresholds.json`)", "",
              "Picked on the grouped-CV out-of-fold predictions (training seed 0 for the deep models): best detection "
              "with at most 1 false alarm in ~15 min of non-fall data.", "",
              "| model | threshold | grouped-CV falls detected | grouped-CV false alarms/h | other thresholds: detected / false alarms per h |",
              "|---|---|---|---|---|"] + rows + [""]

    rfm = json.loads((RES / "simple_rf" / "metrics.json").read_text())
    lines += ["## Random Forest: most used features", "",
              ", ".join(f"{n} ({v:.3f})" for n, v in rfm["feature_importance"][:10]), ""]

    (RES / "summary.md").write_text("\n".join(lines), encoding="utf-8")
    (RES / "summary_tables.json").write_text(json.dumps({f"{k[0]}|{k[1]}": v for k, v in table.items()}, indent=1,
                                                       default=ev.to_json))
    print("\n".join(lines))


if __name__ == "__main__":
    main()
