"""Guided recorder for the X7 fall-detection dataset: raw radar frames per clip + dataset/manifest.csv.

  python record_dataset.py --list
  python record_dataset.py --session lab_ceiling --mount ceiling --height 2.7 --subject s01
  python record_dataset.py --session lab_ceiling --subject s01 --position offset1m --only fall_forward,sit_floor

Per clip: countdown beeps (get into position) -> low beep, stay still -> HIGH beep = act -> long low beep = done.
Re-running with the same session/subject/position/mode resumes where you stopped (counts ok=1 rows).
"""
import argparse
import csv
import json
import os
import subprocess
import sys
import time
from collections import namedtuple
from datetime import datetime
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from x7_probe import beep, load  # noqa: E402  (numpy-only imports, no SDK needed here)

PROBE = HERE / "x7_probe.py"
# where recordings go: X7_DATASET_DIR if set, else E:\UWB_Dataset if that drive exists, else ./dataset next to the code
_DEFAULT_DATASET = Path(r"E:\UWB_Dataset")
DATASET = (Path(os.environ["X7_DATASET_DIR"]) if os.environ.get("X7_DATASET_DIR")
           else _DEFAULT_DATASET if Path(_DEFAULT_DATASET.anchor).exists() else HERE / "dataset")
MANIFEST = DATASET / "manifest.csv"
FIELDS = ["file", "session", "subject", "position", "activity", "label", "rep", "mode", "fps_per_channel", "channels",
          "seconds", "lead_s", "frames", "seq_gaps", "motion_db", "ok", "note", "recorded_at"]
MODES = {"1tx500": ["--fps", "500", "--single-tx"], "2tx250": ["--fps", "250"]}

Act = namedtuple("Act", "name label seconds lead reps instruction")
PROTOCOL = [
    Act("empty_room", "nonfall", 10, 0, 2, "Nobody in the beam. Everyone step out of the area."),
    Act("stand_still", "nonfall", 10, 0, 2, "Stand on the mat, relaxed, breathe normally."),
    Act("walk_through", "nonfall", 12, 2, 3, "Start off the mat. At the HIGH beep walk across under the sensor and back."),
    Act("sit_chair", "nonfall", 12, 3, 3, "Stand by the chair. At the HIGH beep sit down normally, stay seated."),
    Act("sit_chair_fast", "nonfall", 12, 3, 3, "Stand by the chair. At the HIGH beep drop into the chair quickly, stay seated."),
    Act("stand_up", "nonfall", 12, 3, 3, "Sit on the chair. At the HIGH beep stand up, stay standing."),
    Act("bend_pick_up", "nonfall", 12, 3, 3, "Stand on the mat. At the HIGH beep pick an object off the floor, stand back up."),
    Act("squat", "nonfall", 12, 3, 3, "Stand on the mat. At the HIGH beep squat, hold ~2 s, stand up."),
    Act("sit_floor", "nonfall", 12, 3, 3, "Stand on the mat. At the HIGH beep sit down on the floor deliberately, stay sitting."),
    Act("lie_down", "nonfall", 14, 3, 3, "Stand on the mat. At the HIGH beep lie down deliberately (like resting), stay lying."),
    Act("drop_object", "nonfall", 12, 3, 3, "Stand at the mat edge. At the HIGH beep drop a bag/pillow onto the mat, then don't move."),
    Act("fall_forward", "fall", 12, 3, 5, "Stand on the mat. At the HIGH beep fall FORWARD onto the mat, lie still until the end beep."),
    Act("fall_backward", "fall", 12, 3, 5, "Stand on the mat. At the HIGH beep fall BACKWARD onto the mat, lie still until the end beep."),
    Act("fall_left", "fall", 12, 3, 5, "Stand on the mat. At the HIGH beep fall to your LEFT onto the mat, lie still until the end beep."),
    Act("fall_right", "fall", 12, 3, 5, "Stand on the mat. At the HIGH beep fall to your RIGHT onto the mat, lie still until the end beep."),
    Act("fall_from_chair", "fall", 12, 3, 5, "Sit on the chair. At the HIGH beep slide/fall off it onto the mat, lie still."),
    Act("fall_collapse", "fall", 12, 3, 5, "Stand on the mat. At the HIGH beep collapse (knees buckle) onto the mat, lie still."),
    Act("fall_get_up", "fall", 15, 3, 3, "Stand on the mat. At the HIGH beep fall, lie ~3 s, then get up."),
    Act("daily_free", "nonfall", 60, 0, 2, "Move around naturally: walk, sit, stand, tidy up. No falls."),
]


def read_manifest():
    if not MANIFEST.exists():
        return []
    with open(MANIFEST, newline="") as f:
        return list(csv.DictReader(f))


def write_manifest(rows):
    DATASET.mkdir(exist_ok=True)
    with open(MANIFEST, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        w.writerows(rows)


def motion_db(fn, lead, rmin=0.8, rmax=6.0):
    """How much stronger the motion is after the cue than before it (dB). Catches 'person was outside the beam'."""
    X, fs, r, _ = load(fn)
    X = X[:, :, (r >= rmin) & (r <= rmax)]
    X = X - X.mean(axis=1, keepdims=True)
    e = (np.abs(X) ** 2).sum(axis=(0, 2))
    k = max(1, int(fs * 0.1))
    e = np.convolve(e, np.ones(k) / k, mode="valid")
    i = int(lead * fs)
    ref = np.median(e[:i]) if i > 2 * k else np.median(e)
    return float(10 * np.log10(np.percentile(e[i:] if i < len(e) else e, 95) / (ref + 1e-12) + 1e-12))


def run_clip(mode, act, out, meta):
    cmd = [sys.executable, "-u", str(PROBE), "record", *MODES[mode], "--seconds", str(act.seconds),
           "--lead", str(act.lead), "--label", act.name, "--out", str(out), "--meta", json.dumps(meta), "--beep"]
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1)
    summary = None
    for line in p.stdout:
        if line.startswith("SUMMARY "):
            summary = json.loads(line[8:])
        elif line.strip() and not line.startswith("Running RadarDirect"):
            print("   " + line.rstrip(), flush=True)
    p.wait()
    return summary


def load_session(a):
    sdir = DATASET / a.session
    fn = sdir / "session.json"
    if fn.exists():
        sess = json.loads(fn.read_text())
        print(f"session '{a.session}': {sess}")
        return sess
    if a.mount is None or a.height is None:
        sys.exit("new session: pass --mount (ceiling/wall) and --height (sensor height in m); --tilt/--room/--notes optional")
    sess = {"session": a.session, "mount": a.mount, "sensor_height_m": a.height, "tilt_deg": a.tilt,
            "room": a.room, "notes": a.notes, "created": datetime.now().isoformat(timespec="seconds")}
    sdir.mkdir(parents=True, exist_ok=True)
    fn.write_text(json.dumps(sess, indent=2))
    print(f"created session {fn}")
    return sess


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--list", action="store_true", help="print the protocol and exit")
    ap.add_argument("--session", help="one physical setup (room + sensor mounting), e.g. lab_ceiling")
    ap.add_argument("--subject", help="anonymous id, e.g. s01 (never real names)")
    ap.add_argument("--position", default="center", help="where on the floor relative to the sensor, e.g. center, offset1m")
    ap.add_argument("--mode", default="1tx500", choices=sorted(MODES))
    ap.add_argument("--only", help="comma-separated activity names")
    ap.add_argument("--reps", type=int, help="override reps for every activity")
    ap.add_argument("--prep", type=int, default=5, help="countdown seconds to get into position")
    ap.add_argument("--mount", choices=["ceiling", "wall"])
    ap.add_argument("--height", type=float)
    ap.add_argument("--tilt", type=float, default=0.0, help="degrees from straight down (ceiling) or horizontal (wall)")
    ap.add_argument("--room", default="")
    ap.add_argument("--notes", default="")
    a = ap.parse_args()

    if a.list:
        for x in PROTOCOL:
            print(f"{x.name:<16} {x.label:<8} {x.seconds:>3}s lead {x.lead}s  x{x.reps}  {x.instruction}")
        return
    if not a.session or not a.subject:
        ap.error("--session and --subject are required")

    sess = load_session(a)
    only = set(a.only.split(",")) if a.only else None
    if only and (bad := only - {x.name for x in PROTOCOL}):
        sys.exit(f"unknown activities: {bad}")
    plan = [x for x in PROTOCOL if not only or x.name in only]
    rows = read_manifest()
    last = None

    def done(act):
        return sum(1 for r in rows if r["ok"] == "1" and r["session"] == a.session and r["subject"] == a.subject
                   and r["position"] == a.position and r["mode"] == a.mode and r["activity"] == act.name)

    def mark_bad(path, note):
        for r in rows:
            if r["file"] == path:
                r["ok"], r["note"] = "0", note
        write_manifest(rows)

    print("\nSAFETY: falls only onto a thick mat, practise them first, stop if anyone feels unwell.\n")
    for act in plan:
        reps = a.reps or act.reps
        while done(act) < reps:
            n = done(act) + 1
            print(f"\n=== {act.name}  rep {n}/{reps}  [{act.label.upper()}]  {act.seconds}s\n    {act.instruction}")
            c = input("    Enter=record  s=skip activity  b=mark previous clip bad  q=quit > ").strip().lower()
            if c == "q":
                return summary(a, rows)
            if c == "s":
                break
            if c == "b":
                if last:
                    mark_bad(last, "marked bad by operator")
                    print(f"    marked bad: {last}")
                continue
            for i in range(a.prep, 0, -1):
                print(f"    get into position... {i}", flush=True)
                beep(800, 80)
                time.sleep(1)
            out = DATASET / a.session / a.subject / act.name / f"{datetime.now():%Y%m%d_%H%M%S}_{a.position}_{a.mode}.npz"
            meta = {**sess, "subject": a.subject, "position": a.position, "activity": act.name, "label": act.label,
                    "rep": n, "mode": a.mode, "instruction": act.instruction}
            s = run_clip(a.mode, act, out, meta)
            if not s or "file" not in s:
                print(f"    RECORDING FAILED: {(s or {}).get('error')}  -> check the USB cable, then retry")
                continue
            mdb = motion_db(out, act.lead)
            ok = s["error"] is None and s["seq_gaps"] == 0
            if act.name == "empty_room":
                warn = "motion in an 'empty' room" if mdb > 6 else ""
            else:
                warn = "little motion after the cue (outside the beam?)" if act.lead and mdb < 6 else ""
            print(f"    frames={s['frames']} gaps={s['seq_gaps']} motion after cue={mdb:+.1f} dB"
                  f"{'  WARNING: ' + warn if warn else ''}{'  ERROR: ' + str(s['error']) if s['error'] else ''}")
            keep = ok and input("    keep this clip? [Y/n] > ").strip().lower() != "n"
            rel = out.relative_to(DATASET).as_posix()
            rows.append({
                "file": rel, "session": a.session, "subject": a.subject, "position": a.position,
                "activity": act.name, "label": act.label, "rep": n, "mode": a.mode,
                "fps_per_channel": f"{min(s['per_tx_fps'].values()):.1f}", "channels": 2 * len(s["per_tx_fps"]),
                "seconds": act.seconds, "lead_s": act.lead, "frames": s["frames"], "seq_gaps": s["seq_gaps"],
                "motion_db": f"{mdb:.1f}", "ok": "1" if keep else "0", "note": warn,
                "recorded_at": datetime.now().isoformat(timespec="seconds"),
            })
            write_manifest(rows)
            last = rel
    summary(a, rows)


def summary(a, rows):
    mine = [r for r in rows if r["session"] == a.session and r["subject"] == a.subject and r["ok"] == "1"]
    print(f"\n{a.subject} in {a.session}: {len(mine)} good clips "
          f"({sum(r['label'] == 'fall' for r in mine)} fall / {sum(r['label'] == 'nonfall' for r in mine)} nonfall)")
    size = sum(f.stat().st_size for f in DATASET.rglob("*.npz")) / 1e9
    print(f"dataset on disk: {size:.2f} GB   manifest: {MANIFEST}")


if __name__ == "__main__":
    main()
