"""Run the fall detector on recordings and, where the truth is known, score it.

  python run_inference.py E:/UWB_Dataset/my_session                 # every .npz below a folder
  python run_inference.py clip1.npz clip2.npz --no-plot
  python run_inference.py long_session.npz --falls-csv falls.csv    # continuous recording with noted fall times

Input: .npz recordings from x7_gui.py, record_dataset.py, x7_probe.py record or live.py --record (1tx500 mode).

Ground truth, first match wins:
  1. --falls-csv: rows "file,fall_at_s", one row per fall (an empty fall_at_s = a recording without falls);
     file paths are relative to the CSV's folder
  2. the recorder's manifest.csv in a parent folder (label fall / non_fall, lead_s; clips with ok=0 are skipped)
  3. the label stored in the .npz itself (meta "label", or "falls_at_s")
  otherwise the recording is unlabelled: alarms are listed, not scored.
Scoring (fixed threshold, as it would run in a home):
  * a fall clip is detected if an alarm fires after its cue (from lead - 0.5 s to the end of the clip)
  * a fall noted in falls.csv is detected if an alarm fires from 1 s before to 6 s after the noted time
  * every other alarm in a labelled recording is a false alarm

Writes to --out (default output/<date_time>/): results.csv (one row per recording), alarms.csv,
probabilities/<recording>.csv (every 4 s window), plots/<recording>.png and summary.txt.
"""
import argparse
import csv
import os
import sys
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import fall_detector as fdet  # noqa: E402

CUE_SLACK_S = 0.5               # a fall clip's fall can start just before the cue
NOTED_FALL = (-1.0, 6.0)        # alarm accepted from 1 s before to 6 s after a fall time noted in falls.csv
FALL_WORDS = {"fall"}
NONFALL_WORDS = {"non_fall", "nonfall", "no_fall", "normal"}
INK, INK2, AXIS, GRID = "#191919", "#666666", "#c2c2c2", "#e7e7e7"
LINE = {"cnnlstm": "#00b894", "cnn": "#f47230"}           # same colours as the training figures


# ----------------------------------------------------------------------------- ground truth

@dataclass
class Truth:
    intervals: list             # [(start_s, end_s)] in which an alarm counts as detecting a fall; [] = no falls
    text: str
    source: str
    skip: str = ""              # reason to leave the recording out


def label_kind(label):
    s = str(label or "").strip().lower().replace("-", "_").replace(" ", "_")
    return "fall" if s in FALL_WORDS else "non_fall" if s in NONFALL_WORDS else None


def from_label(label, lead, duration, source):
    kind = label_kind(label)
    if kind == "fall":
        start = lead - CUE_SLACK_S if lead > 0 else 0.0
        return Truth([(start, duration + 1.0)], f"fall clip (cue {lead:.1f} s)" if lead > 0 else "fall clip", source)
    if kind == "non_fall":
        return Truth([], "non-fall", source)
    return None


def noted(times, source):
    times = sorted(times)
    text = f"{len(times)} noted fall{'s' if len(times) != 1 else ''}" if times else "no falls"
    return Truth([(t + NOTED_FALL[0], t + NOTED_FALL[1]) for t in times], text, source)


class Labels:
    def __init__(self, falls_csv=None, include_bad=False):
        self.include_bad = include_bad
        self.by_path, self.by_name, self._manifests = {}, {}, {}
        if falls_csv:
            base = Path(falls_csv).resolve().parent
            with open(falls_csv, newline="") as f:
                for row in csv.DictReader(f):
                    name = (row.get("file") or "").strip()
                    if not name:
                        continue
                    t = (row.get("fall_at_s") or "").strip()
                    for d, key in ((self.by_path, (base / name).resolve()), (self.by_name, Path(name).name)):
                        d.setdefault(key, [])
                        if t:
                            d[key].append(float(t))

    def _manifest_row(self, path):
        for root in path.parents:
            m = root / "manifest.csv"
            if not m.exists():
                continue
            if root not in self._manifests:
                with open(m, newline="") as f:
                    self._manifests[root] = {r["file"].replace("\\", "/"): r for r in csv.DictReader(f)}
            row = self._manifests[root].get(path.relative_to(root).as_posix())
            if row is not None:
                return row
        return None

    def truth(self, path, rec):
        p = Path(path).resolve()
        times = self.by_path.get(p, self.by_name.get(p.name))
        if times is not None:
            return noted(times, "falls.csv")
        row = self._manifest_row(p)
        if row is not None:
            if row.get("ok", "1").strip() != "1" and not self.include_bad:
                return Truth([], "", "manifest.csv", skip="marked bad (ok=0) in manifest.csv")
            t = from_label(row.get("label"), float(row.get("lead_s") or rec.lead or 0.0), rec.duration, "manifest.csv")
            if t:
                return t
        if "falls_at_s" in rec.meta:
            return noted([float(x) for x in rec.meta["falls_at_s"]], "file metadata")
        return from_label(rec.meta.get("label"), rec.lead, rec.duration, "file metadata")


def score(alarms, truth, duration):
    """-> (detected per fall, false alarms [(t, p)], non-fall seconds)."""
    inside = lambda t: any(a <= t <= b for a, b in truth.intervals)   # noqa: E731
    hit = [any(a <= t <= b for t, _ in alarms) for a, b in truth.intervals]
    false = [(t, p) for t, p in alarms if not inside(t)]
    covered, end = 0.0, 0.0
    for a, b in sorted((max(0.0, a), min(duration, b)) for a, b in truth.intervals):
        covered += max(0.0, b - max(a, end))
        end = max(end, b)
    return hit, false, max(0.0, duration - covered)


# ----------------------------------------------------------------------------- outputs

def plot(path, name, rec, det, dec, truth, verdict):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.colors import LinearSegmentedColormap

    blues = LinearSegmentedColormap.from_list("blues", ["#ffffff", "#cce3fd", "#6aabf1", "#2370cd", "#0e3d7e"])
    t, D, _ = det.maps()
    D = D - np.median(D[:, np.abs(det.fd) > fdet.HF_NOISE_HZ])
    te = np.array([d.t_end for d in dec])
    p = np.clip(np.array([d.prob for d in dec]), 1e-3, 1 - 1e-5)
    width = float(np.clip(8 + rec.duration / 60, 9, 22))
    fig, (a1, a2) = plt.subplots(2, 1, figsize=(width, 4.8), sharex=True, gridspec_kw={"height_ratios": [1.4, 1]})
    a1.imshow(np.clip(D, 0, 40).T, aspect="auto", origin="lower", cmap=blues, vmin=0, vmax=40,
              extent=[t[0] - 0.025, t[-1] + 0.025, det.fd[0], det.fd[-1]], interpolation="nearest")
    a1.set_ylim(-250, 250)
    a1.set_ylabel("Doppler (Hz)", fontsize=8.5, color=INK2)
    a1.set_title(f"{name}: micro-Doppler (top) and fall probability (bottom)", fontsize=10, color=INK, loc="left")
    a2.plot(te, p, color=LINE.get(det.arch, "#257de0"), lw=1.4)
    a2.axhline(det.threshold, color=INK2, lw=0.9)
    a2.text(0.002, det.threshold, f" threshold {det.threshold:.3f}", transform=a2.get_yaxis_transform(),
            fontsize=7.5, color=INK2, va="bottom")
    al = [d.t_end for d in dec if d.alarm]
    a2.plot(al, [0.99995] * len(al), "v", color=LINE.get(det.arch, "#257de0"), ms=8, mec="white", mew=1.5,
            clip_on=False, zorder=5)
    a2.set_yscale("logit")
    a2.set_ylim(1e-3, 1 - 1e-5)
    a2.set_yticks([0.001, 0.01, 0.1, 0.5, 0.9, 0.99, 0.999, 0.9999])
    a2.set_yticklabels(["0.001", "0.01", "0.1", "0.5", "0.9", "0.99", "0.999", "0.9999"])
    a2.minorticks_off()
    a2.set_ylabel("fall probability", fontsize=8.5, color=INK2)
    a2.set_xlabel("time (s); each probability is plotted at the end of its 4 s window", fontsize=8.5, color=INK2)
    a2.set_title(verdict, fontsize=9, color=INK, loc="left")
    for a in (a1, a2):
        for s in ("top", "right"):
            a.spines[s].set_visible(False)
        for s in ("left", "bottom"):
            a.spines[s].set_color(AXIS)
        a.tick_params(colors=INK2, labelsize=8)
        for lo, hi in (truth.intervals if truth else []):
            a.axvspan(max(0, lo), min(rec.duration, hi), color=INK, alpha=0.08, lw=0)
    a2.grid(True, axis="y", color=GRID, lw=0.8)
    if rec.lead > 0:
        a1.axvline(rec.lead, color=INK2, lw=0.8, ls="--")
        a1.text(rec.lead, 240, " cue", fontsize=7.5, color=INK2, va="top")
    fig.text(0.01, 0.005, f"Model {det.model_path.name}, fixed threshold. Grey band = labelled fall (alarm accepted "
             f"there). \u25bc = alarm. Probability axis is stretched near 0 and 1 (logit scale).", fontsize=7.5,
             color=INK2)
    fig.tight_layout(rect=(0, 0.03, 1, 1))
    fig.savefig(path, dpi=120)
    plt.close(fig)


def find_files(inputs):
    out = []
    for p in map(Path, inputs):
        if p.is_dir():
            out += sorted(p.rglob("*.npz"))
        elif p.suffix.lower() == ".npz" and p.exists():
            out.append(p)
        else:
            print(f"skipped (not an .npz file or a folder): {p}")
    seen, uniq = set(), []
    for p in out:
        if p.resolve() not in seen:
            seen.add(p.resolve())
            uniq.append(p)
    return uniq


def short_names(paths):
    """Paths relative to the deepest folder they share (for printing and output file names)."""
    res = [p.resolve() for p in paths]
    if len(res) == 1:
        return [res[0].name]
    try:
        common = Path(os.path.commonpath([str(r.parent) for r in res]))
    except ValueError:                                   # different drives
        return [r.name for r in res]
    return [r.relative_to(common).as_posix() for r in res]


# ----------------------------------------------------------------------------- main

def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("inputs", nargs="+", help=".npz recordings and/or folders (searched recursively)")
    ap.add_argument("--model", default=str(fdet.DEFAULT_MODEL), help="default: models/deep_cnnlstm.pt")
    ap.add_argument("--threshold", type=float, help="default: the model's threshold in models/thresholds.json")
    ap.add_argument("--falls-csv", help="CSV with columns file,fall_at_s for continuous recordings")
    ap.add_argument("--include-bad", action="store_true", help="also run clips marked ok=0 in manifest.csv")
    ap.add_argument("--device", default="cpu", help="cpu (default) or cuda")
    ap.add_argument("--out", help="output folder (default: output/<date_time>)")
    ap.add_argument("--no-plot", action="store_true")
    a = ap.parse_args()

    files = find_files(a.inputs)
    if not files:
        sys.exit("no .npz recordings found")
    out = Path(a.out) if a.out else HERE / "output" / datetime.now().strftime("%Y%m%d_%H%M%S")
    (out / "probabilities").mkdir(parents=True, exist_ok=True)
    if not a.no_plot:
        (out / "plots").mkdir(exist_ok=True)
    det = fdet.FallDetector(a.model, a.threshold, a.device, keep_maps=not a.no_plot)
    labels = Labels(a.falls_csv, a.include_bad)
    names = short_names(files)
    head = (f"model {det.model_path.name} ({det.arch}), threshold {det.threshold:.4f}, device {a.device}, "
            f"{len(files)} recording(s)")
    print(head)

    rows, alarm_rows = [], []
    tot = dict(falls=0, detected=0, false=0, nonfall_s=0.0, labelled=0, unlabelled=0, unl_alarms=0, radar_s=0.0)
    t_run = time.perf_counter()
    for i, (path, name) in enumerate(zip(files, names), 1):
        tag = f"[{i:>{len(str(len(files)))}}/{len(files)}] {name}"
        try:
            rec = fdet.load_recording(path)
        except (ValueError, KeyError, OSError) as e:
            print(f"{tag}  SKIPPED: {e}")
            rows.append({"file": name, "note": f"skipped: {e}"})
            continue
        truth = labels.truth(path, rec)
        if truth and truth.skip:
            print(f"{tag}  SKIPPED: {truth.skip}")
            rows.append({"file": name, "note": f"skipped: {truth.skip}"})
            continue
        dec = fdet.run_recording(rec, det)
        if not dec:
            print(f"{tag}  SKIPPED: {rec.duration:.1f} s is shorter than one 4 s window")
            rows.append({"file": name, "duration_s": f"{rec.duration:.1f}", "note": "skipped: shorter than 4 s"})
            continue
        tot["radar_s"] += rec.duration
        alarms = list(det.alarms)
        note = f"{rec.seq_gaps} frame gap(s)" if rec.seq_gaps else ""
        stem = name[:-4].replace("/", "__") if name.endswith(".npz") else name.replace("/", "__")
        with open(out / "probabilities" / f"{stem}.csv", "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["t_start_s", "t_end_s", "fall_probability"])
            w.writerows([f"{d.t_start:.3f}", f"{d.t_end:.3f}", f"{d.prob:.6f}"] for d in dec)
        pmax = max((d.prob for d in dec), default=float("nan"))
        al_txt = ", ".join(f"{t:.1f} s (p {p:.4f})" for t, p in alarms) if alarms else f"no alarm (max p {pmax:.3f})"
        row = {"file": name, "duration_s": f"{rec.duration:.1f}", "truth": truth.text if truth else "unlabelled",
               "label_source": truth.source if truth else "", "alarms_at_s": ";".join(f"{t:.2f}" for t, _ in alarms),
               "max_prob": f"{pmax:.6f}", "seq_gaps": rec.seq_gaps, "note": note}
        if truth:
            hit, false, nonfall_s = score(alarms, truth, rec.duration)
            in_fall = [d.prob for d in dec if any(lo <= d.t_end <= hi for lo, hi in truth.intervals)]
            row.update(falls=len(hit), falls_detected=sum(hit), false_alarms=len(false),
                       max_prob_during_falls=f"{max(in_fall):.6f}" if in_fall else "")
            tot["labelled"] += 1
            tot["falls"] += len(hit)
            tot["detected"] += sum(hit)
            tot["false"] += len(false)
            tot["nonfall_s"] += nonfall_s
            parts = []
            if hit:
                parts.append(f"{sum(hit)}/{len(hit)} fall{'s' if len(hit) > 1 else ''} DETECTED" if len(hit) > 1 else
                             ("fall DETECTED" if hit[0] else f"fall MISSED (max p during fall {max(in_fall, default=0):.4f})"))
            if false:
                parts.append(f"{len(false)} FALSE ALARM{'S' if len(false) > 1 else ''}")
            verdict = ", ".join(parts) or "correct: no alarm"
            for t, p in alarms:
                alarm_rows.append([name, f"{t:.2f}", f"{p:.6f}", "false alarm" if (t, p) in false else "fall"])
        else:
            tot["unlabelled"] += 1
            tot["unl_alarms"] += len(alarms)
            verdict = f"{len(alarms)} alarm{'s' if len(alarms) != 1 else ''} (unlabelled)"
            for t, p in alarms:
                alarm_rows.append([name, f"{t:.2f}", f"{p:.6f}", "unlabelled"])
        rows.append(row)
        print(f"{tag}  {rec.duration:.1f} s  {row['truth']}  |  {al_txt}  ->  {verdict}" + (f"  [{note}]" if note else ""))
        if not a.no_plot and dec:
            plot(out / "plots" / f"{stem}.png", name, rec, det, dec, truth, verdict)
    elapsed = time.perf_counter() - t_run

    fields = ["file", "duration_s", "truth", "label_source", "falls", "falls_detected", "false_alarms", "alarms_at_s",
              "max_prob", "max_prob_during_falls", "seq_gaps", "note"]
    with open(out / "results.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)
    with open(out / "alarms.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["file", "alarm_at_s", "fall_probability", "verdict"])
        w.writerows(alarm_rows)

    lines = ["", head, f"processed {tot['radar_s'] / 60:.1f} min of radar data in {elapsed:.0f} s "
             f"({tot['radar_s'] / max(elapsed, 1e-9):.0f}x real time{'' if a.no_plot else ', plots included'})"]
    if tot["labelled"]:
        f_, d_, fa, h = tot["falls"], tot["detected"], tot["false"], tot["nonfall_s"] / 3600
        prec = d_ / (d_ + fa) if d_ + fa else float("nan")
        rec_ = d_ / f_ if f_ else float("nan")
        f1 = 2 * prec * rec_ / (prec + rec_) if d_ else 0.0
        lines += [f"labelled recordings: {tot['labelled']}",
                  f"  falls detected : {d_}/{f_}" + (f" ({100 * rec_:.0f}%)" if f_ else ""),
                  f"  false alarms   : {fa} in {h * 60:.1f} min without falls" + (f" (= {fa / h:.1f} per hour)" if h else ""),
                  f"  event precision {prec:.2f}  recall {rec_:.2f}  F1 {f1:.2f}" if f_ else "  (no falls among them)"]
        if 0 < f_ < 20:
            lines.append(f"  note: with {f_} falls, one fall moves the detection rate by {100 / f_:.0f} points")
        if h and h < 1:
            lines.append("  note: under an hour without falls, so the false-alarm rate is only a rough estimate")
    if tot["unlabelled"]:
        lines.append(f"unlabelled recordings: {tot['unlabelled']}, {tot['unl_alarms']} alarm(s) (see alarms.csv)")
    lines.append(f"outputs: {out}")
    print("\n".join(lines))
    (out / "summary.txt").write_text("\n".join(lines[1:]) + "\ninputs: " + " ".join(map(str, a.inputs)) + "\n")


if __name__ == "__main__":
    main()
