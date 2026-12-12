"""Look at the data before modelling: spectrograms of every fall clip and every long non-fall recording.

  python explore.py --data ../data/UWB_Dataset --cache cache/maps_full.npz --rmax 6.6 --out results/explore
"""
import argparse
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

import radar_features as rf


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True)
    ap.add_argument("--cache", required=True)
    ap.add_argument("--rmax", type=float, default=rf.RMAX)
    ap.add_argument("--out", default="results/explore")
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    if not Path(a.cache).exists():
        Path(a.cache).parent.mkdir(parents=True, exist_ok=True)
        rf.build_cache(a.data, a.cache, rmax=a.rmax)
    recs, info = rf.load_cache(a.cache)
    fd, r = info["fd"], info["r"]

    falls = [x for x in recs if x.label == 1]
    nonf = [x for x in recs if x.label == 0]
    print(f"{len(falls)} fall clips ({sum(x.t[-1] for x in falls):.0f} s), {len(nonf)} non-fall recordings "
          f"({sum(x.t[-1] for x in nonf):.0f} s)")

    # 1) every fall clip: doppler-time with cue + located fall moment
    nc = 8
    nr = int(np.ceil(len(falls) / nc))
    fig, axs = plt.subplots(nr, nc, figsize=(2.6 * nc, 2.2 * nr), sharey=True)
    for ax, x in zip(axs.flat, falls):
        v = np.percentile(x.dt_db, 99.5)
        ax.imshow(x.dt_db.T, aspect="auto", origin="lower", cmap="jet", vmin=v - 45, vmax=v,
                  extent=[x.t[0], x.t[-1], fd[0], fd[-1]])
        ax.axvline(x.lead, c="w", ls="--", lw=0.8)
        ax.axvline(x.event_t, c="m", lw=1.2)
        ax.set_title(f"{x.subject} {x.activity[:10]} {Path(x.file).stem[9:15]}", fontsize=7)
        ax.tick_params(labelsize=6)
    for ax in list(axs.flat)[len(falls):]:
        ax.axis("off")
    fig.suptitle("Fall clips: Doppler-time (white dashed = cue, magenta = located fall)")
    fig.tight_layout()
    fig.savefig(out / "fall_clips_doppler.png", dpi=80)
    plt.close(fig)

    # 2) range-time of the fall clips (where in range does the fall happen?)
    fig, axs = plt.subplots(nr, nc, figsize=(2.6 * nc, 2.2 * nr), sharey=True)
    for ax, x in zip(axs.flat, falls):
        v = np.percentile(x.rt_db, 99.5)
        ax.imshow(x.rt_db.T, aspect="auto", origin="lower", cmap="viridis", vmin=v - 35, vmax=v,
                  extent=[x.t[0], x.t[-1], r[0], r[-1]])
        ax.axvline(x.event_t, c="m", lw=1.0)
        ax.set_title(f"{x.subject} {x.activity[:10]} {Path(x.file).stem[9:15]}", fontsize=7)
        ax.tick_params(labelsize=6)
    for ax in list(axs.flat)[len(falls):]:
        ax.axis("off")
    fig.suptitle("Fall clips: range-time (moving targets)")
    fig.tight_layout()
    fig.savefig(out / "fall_clips_range.png", dpi=80)
    plt.close(fig)

    # 3) every non-fall recording: doppler-time + range-time + fast-motion energy
    for x in nonf:
        fig, ax = plt.subplots(3, 1, figsize=(16, 8), sharex=True)
        v = np.percentile(x.dt_db, 99.5)
        ax[0].imshow(x.dt_db.T, aspect="auto", origin="lower", cmap="jet", vmin=v - 45, vmax=v,
                     extent=[x.t[0], x.t[-1], fd[0], fd[-1]])
        ax[0].set_ylabel("Doppler Hz")
        v = np.percentile(x.rt_db, 99.5)
        ax[1].imshow(x.rt_db.T, aspect="auto", origin="lower", cmap="viridis", vmin=v - 35, vmax=v,
                     extent=[x.t[0], x.t[-1], r[0], r[-1]])
        ax[1].set_ylabel("range m")
        ax[2].plot(x.t, rf.high_doppler_energy_db(x.dt_db, fd), lw=0.6, label="|f|>40 Hz energy")
        ax[2].plot(x.t, rf.motion_energy_db(x.dt_db, fd), lw=0.6, label="all motion energy")
        ax[2].legend(loc="upper right")
        ax[2].set_xlabel("s")
        fig.suptitle(f"NON-FALL  {x.file}")
        fig.tight_layout()
        fig.savefig(out / f"nonfall_{x.subject}_{x.activity}_{Path(x.file).stem[9:15]}.png", dpi=70)
        plt.close(fig)

    # 4) quick numbers: fall timing and fast-motion energy peaks, falls vs non-falls
    ev = np.array([x.event_t - x.lead for x in falls])
    print("fall moment after cue (s): min %.2f  median %.2f  max %.2f" % (ev.min(), np.median(ev), ev.max()))
    pk_f = [rf.high_doppler_energy_db(x.dt_db, fd).max() for x in falls]
    print("fast-motion energy peak, fall clips (dB): median %.1f  [%.1f .. %.1f]" % (np.median(pk_f), min(pk_f), max(pk_f)))
    for x in nonf:
        e = rf.high_doppler_energy_db(x.dt_db, fd)
        print(f"  {x.subject} {x.activity:<22} {x.t[-1]:6.1f}s  fast-motion peak {e.max():6.1f} dB, "
              f"p99 {np.percentile(e, 99):6.1f}, steps above min(fall peaks): {(e > min(pk_f)).sum()}")


if __name__ == "__main__":
    main()
