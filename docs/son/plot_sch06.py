#!/usr/bin/env python3
"""Rebuild SCH-06 figures from the committed INT-05 CSV; requires matplotlib.

From the repository root: python docs/son/plot_sch06.py
All trial traces are retained. No interpolation across trials, no synthetic zero
after a worker stops, and no conversion of EWMA estimates into wire throughput.
"""

import csv
from collections import defaultdict
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
from matplotlib import pyplot as plt
from matplotlib.lines import Line2D

HERE = Path(__file__).resolve().parent
SOURCE = HERE.parent / "duc/assets/int05"
TARGET = HERE / "assets/sch06"
COLORS = ["#d62728", "#0072b2", "#009e73", "#9467bd"]


def main():
    with (SOURCE / "sch_streams.csv").open(newline="") as file:
        rows = list(csv.DictReader(file))
    groups = defaultdict(list)
    for row in rows:
        key = (row["rate"], row["profile"], int(row["trial"]), int(row["worker_id"]))
        groups[key].append(row)
    TARGET.mkdir(parents=True, exist_ok=True)
    for rate in ("512k", "32k"):
        fig, axes = plt.subplots(3, 2, figsize=(13, 10), sharex=True,
                                 sharey="row", layout="constrained")
        for column, profile in enumerate(("static", "dynamic")):
            for key, samples in sorted(groups.items()):
                if key[:2] != (rate, profile):
                    continue
                _, _, trial, worker = key
                samples.sort(key=lambda item: float(item["t_seconds"]))
                times = [float(row["t_seconds"]) for row in samples]
                style = dict(color=COLORS[worker], alpha=1 if trial == 1 else .25,
                             linewidth=1.8 if trial == 1 else .9,
                             marker="o" if trial == 1 else ".", markersize=4)
                axes[0, column].plot(times, [float(row["throughput_bps"]) / 2**20 for row in samples], **style)
                # Offset the inflight lines slightly for legibility; tick labels
                # retain their exact 0/1 meaning and the caption explains it.
                axes[1, column].step(times, [int(row["inflight"]) + worker * .035 for row in samples], where="post", **style)
                axes[2, column].step(times, [int(row["stolen_chunks"]) for row in samples], where="post", **style)
            axes[0, column].set_title(f"{profile.upper()} — worker 0 limited to {rate}/s")
            axes[0, column].set_yscale("log")
            axes[0, column].set_ylabel("Estimated send rate (MiB/s, log scale)")
            axes[1, column].set_ylabel("Inflight (0/1; worker offset 0.035)")
            axes[1, column].set_yticks([0, 1])
            axes[1, column].set_ylim(-.1, 1.25)
            axes[2, column].set_ylabel("Cumulative stolen chunks / worker")
            axes[2, column].set_xlabel("Seconds since first telemetry sample in each trial")
            for axis in axes[:, column]:
                axis.grid(alpha=.22)
        fig.suptitle("SCH-06 | Per-stream telemetry from INT-05 (Windows loopback, 800 MiB)\n"
                     "Solid: trial 1; faint: other available trials. EWMA is NOT measured wire goodput.", fontsize=12)
        fig.legend(handles=[Line2D([0], [0], color=color, label=f"worker {i}" + (" (throttled)" if i == 0 else ""))
                            for i, color in enumerate(COLORS)], loc="outside lower center", ncol=4)
        fig.savefig(TARGET / f"streams-{rate}.png", dpi=150)
        plt.close(fig)
        print(f"Created {TARGET / f'streams-{rate}.png'}")
    for (rate, profile) in sorted({key[:2] for key in groups}):
        trials = sorted({key[2] for key in groups if key[:2] == (rate, profile)})
        print(f"{profile}/{rate}: available telemetry trials {trials}")


if __name__ == "__main__":
    main()
