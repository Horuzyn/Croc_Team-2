#!/usr/bin/env python3
"""Plot 5 English charts for SCH scaling (1 -> 1,000 MiB, n=20) & stream timelines:

  1. sch_time_scaling.png       (2 panels: 512 KiB/s | 32 KiB/s, Mean Transfer Time ± 95% CI)
  2. sch_throughput_scaling.png (2 panels: 512 KiB/s | 32 KiB/s, Mean Throughput ± 95% CI)
  3. sch_streams_512k.png       (Per-stream throughput, inflight, stolen chunks at 512 KiB/s)
  4. sch_streams_32k.png        (Per-stream throughput, inflight, stolen chunks at 32 KiB/s)
  5. sch_tradeoff.png           (2 panels: Mean Sender CPU cost vs Transfer Time Saved + ROI)
"""

import argparse
from pathlib import Path
import sys

import bench_sch_scaling as sch_scaling
import croc_bench as bench

SURFACE, INK, MUTED, GRID = "#fcfcfb", "#0b0b0b", "#52514e", "#e1e0d9"

RATES = [
    ("512k", "Single Stream Throttled: 512 KiB/s"),
    ("32k", "Single Stream Throttled: 32 KiB/s"),
]

PROFILES = {
    "base": ("croc-base (reference)", "#6b7280", ":", "^", 1.8),
    "static": ("croc-upgraded --sched static", "#1f6fd6", "--", "o", 2.0),
    "dynamic": ("croc-upgraded --sched dynamic", "#e85d22", "-", "s", 2.5),
}

WORKER_COLORS = {
    0: ("Worker 0 (throttled)", "#dc2626"),
    1: ("Worker 1", "#1f6fd6"),
    2: ("Worker 2", "#009e73"),
    3: ("Worker 3", "#7c3aed"),
}

LOG_TICKS = [1, 10, 32, 100, 200, 500, 800, 1000]
LINEAR_TICKS = [0, 200, 500, 800, 1000]


def _group_points(rows):
    grouped = {}
    for row in rows:
        if row.get("status") != "ok":
            continue
        key = (str(row["rate"]), row["profile"], int(row["size_mib"]))
        grouped.setdefault(key, []).append(row)

    series = {}
    for (rate, prof, size_mib), items in sorted(grouped.items(), key=lambda item: item[0][2]):
        sec = bench.distribution_stats([float(r["seconds"]) for r in items if r.get("seconds")])
        tp = bench.distribution_stats([float(r["mib_per_s"]) for r in items if r.get("mib_per_s")])
        scpu = bench.distribution_stats([float(r["sender_cpu_s"]) for r in items if r.get("sender_cpu_s")])
        sec_ci = sec["ci95"] or 0.0
        tp_ci = tp["ci95"] or 0.0
        scpu_ci = scpu["ci95"] or 0.0
        series.setdefault((rate, prof), []).append(
            {
                "size_mib": size_mib,
                "time_mean": sec["mean"] or 0.0,
                "time_lo": max(0.0, (sec["mean"] or 0.0) - sec_ci),
                "time_hi": (sec["mean"] or 0.0) + sec_ci,
                "tp_mean": tp["mean"] or 0.0,
                "tp_lo": max(0.0, (tp["mean"] or 0.0) - tp_ci),
                "tp_hi": (tp["mean"] or 0.0) + tp_ci,
                "scpu_mean": scpu["mean"] or 0.0,
                "scpu_lo": max(0.0, (scpu["mean"] or 0.0) - scpu_ci),
                "scpu_hi": (scpu["mean"] or 0.0) + scpu_ci,
            }
        )
    return series


def _style_axis(ax, *, x_log=False):
    ax.set_facecolor(SURFACE)
    ax.yaxis.grid(True, color=GRID, linewidth=0.8)
    ax.xaxis.grid(True, color=GRID, linewidth=0.5, alpha=0.7)
    ax.set_axisbelow(True)
    ax.tick_params(colors=MUTED, length=3)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    ax.spines["left"].set_color("#c3c2b7")
    ax.spines["bottom"].set_color("#c3c2b7")
    if x_log:
        ax.set_xscale("log")
        ax.set_xticks(LOG_TICKS, [str(t) for t in LOG_TICKS], fontsize=8.5, rotation=28, ha="right")
        ax.set_xlim(0.85, 1300)
        ax.minorticks_off()
        ax.axvline(32, color="#b5b4aa", linestyle=":", linewidth=1.1, zorder=1)
    else:
        ax.set_xticks(LINEAR_TICKS, [str(t) for t in LINEAR_TICKS], fontsize=8.5)
        ax.set_xlim(-35, 1080)


def _draw_two_panel(series, *, metric_key, lo_key, hi_key, ylabel, title, target, x_log, higher_is_better):
    from matplotlib import pyplot as plt

    fig, axes = plt.subplots(1, 2, figsize=(14.4, 5.2), facecolor=SURFACE)
    for ax, (rate, r_title) in zip(axes, RATES):
        _style_axis(ax, x_log=x_log)
        vals_all = []
        last_vals = {}
        for prof in ("base", "static", "dynamic"):
            pts = series.get((rate, prof), [])
            if not pts:
                continue
            label, color, lstyle, marker, lw = PROFILES[prof]
            xs = [p["size_mib"] for p in pts]
            ys = [p[metric_key] for p in pts]
            lo = [p[lo_key] for p in pts]
            hi = [p[hi_key] for p in pts]
            vals_all.extend(lo + hi)
            last_vals[prof] = (xs[-1], ys[-1])
            ax.fill_between(xs, lo, hi, color=color, alpha=0.12, linewidth=0)
            ax.plot(
                xs,
                ys,
                color=color,
                linestyle=lstyle,
                linewidth=lw,
                marker=marker,
                markersize=5.2,
                markerfacecolor=color if prof == "dynamic" else SURFACE,
                markeredgewidth=1.4,
                label=label,
                zorder=4 if prof == "dynamic" else 2,
            )

        if vals_all:
            ymin, ymax = min(vals_all), max(vals_all)
            span = ymax - ymin or ymax * 0.2 or 1.0
            ax.set_ylim(max(0.0, ymin - span * 0.14), ymax + span * 0.25)

        if "static" in last_vals and "dynamic" in last_vals:
            sx, sy = last_vals["static"]
            dx, dy = last_vals["dynamic"]
            if sy > 0:
                if higher_is_better:
                    pct = (dy - sy) / sy * 100.0
                    badge = f"{pct:+.1f}% Throughput at {dx} MiB"
                else:
                    pct = (sy - dy) / sy * 100.0
                    badge = f"-{pct:.1f}% Time at {dx} MiB" if pct >= 0 else f"+{-pct:.1f}% Time"
                ax.text(
                    0.04,
                    0.94,
                    badge,
                    transform=ax.transAxes,
                    va="top",
                    ha="left",
                    fontsize=9,
                    fontweight="bold",
                    color="#c74b19",
                    bbox=dict(boxstyle="round,pad=0.28", facecolor=SURFACE, edgecolor=GRID),
                )

        ax.set_title(r_title, color=INK, fontsize=11, loc="left")
        ax.set_xlabel("File Size (MiB)", color=INK, fontsize=9.5)
        ax.set_ylabel(ylabel, color=INK, fontsize=9.5)

    handles, labels = axes[0].get_legend_handles_labels()
    if handles:
        fig.legend(handles, labels, loc="upper left", bbox_to_anchor=(0.012, 0.925), frameon=False, ncol=3, fontsize=9.3)
    fig.suptitle(title, color=INK, fontsize=12.2, x=0.015, y=0.97, ha="left")
    fig.text(
        0.015,
        0.01,
        "Lines: Mean; Shaded bands: 95% CI (n = 20 trials/point). Single-stream throttling on Worker 0 (4 streams total).",
        color=MUTED,
        fontsize=8.5,
    )
    fig.tight_layout(rect=(0, 0.04, 1, 0.85))
    fig.savefig(target, dpi=150, facecolor=SURFACE)
    plt.close(fig)


def _draw_tradeoff(series, *, target):
    from matplotlib import pyplot as plt

    fig, (ax_l, ax_r) = plt.subplots(1, 2, figsize=(15.0, 5.4), facecolor=SURFACE)

    # Left panel: Mean Sender CPU (static vs dynamic across 512k & 32k)
    _style_axis(ax_l, x_log=False)
    scpu_all = []
    line_specs = [
        ("512k", "static", "512 KiB/s — static", "#1f6fd6", "--", "o", 1.8),
        ("512k", "dynamic", "512 KiB/s — dynamic", "#1f6fd6", "-", "s", 2.3),
        ("32k", "static", "32 KiB/s — static", "#e85d22", "--", "o", 1.8),
        ("32k", "dynamic", "32 KiB/s — dynamic", "#e85d22", "-", "s", 2.3),
    ]
    for rate, prof, lbl, color, ls, mk, lw in line_specs:
        pts = series.get((rate, prof), [])
        if not pts:
            continue
        xs = [p["size_mib"] for p in pts]
        ys = [p["scpu_mean"] for p in pts]
        scpu_all.extend(ys)
        ax_l.plot(
            xs,
            ys,
            color=color,
            linestyle=ls,
            linewidth=lw,
            marker=mk,
            markersize=4.8,
            markerfacecolor=color if prof == "dynamic" else SURFACE,
            markeredgewidth=1.2,
            label=lbl,
        )
    if scpu_all:
        ax_l.set_ylim(0.0, max(scpu_all) * 1.25)
    ax_l.set_title("Cost: Mean Sender CPU Time (1 → 1,000 MiB)", color=INK, fontsize=11, loc="left")
    ax_l.set_xlabel("File Size (MiB)", color=INK, fontsize=9.5)
    ax_l.set_ylabel("Mean Sender CPU (s)", color=INK, fontsize=9.5)
    ax_l.legend(loc="upper left", ncol=2, fontsize=8.0, frameon=True, facecolor=SURFACE, edgecolor=GRID)

    # Right panel: +Δ Sender CPU vs Transfer Time Saved (32 -> 1,000 MiB)
    ax_r.set_facecolor(SURFACE)
    ax_r.yaxis.grid(True, color=GRID, linewidth=0.8)
    ax_r.set_axisbelow(True)
    ax_r.tick_params(colors=MUTED, length=3)
    for side in ("top", "right"):
        ax_r.spines[side].set_visible(False)
    ax_r.spines["left"].set_color("#c3c2b7")
    ax_r.spines["bottom"].set_color("#c3c2b7")

    target_sizes = [32, 100, 200, 500, 800, 1000]
    avail_sizes = [
        sz for sz in target_sizes if any(p["size_mib"] == sz for p in series.get(("32k", "dynamic"), []))
    ]
    if not avail_sizes:
        avail_sizes = sorted({p["size_mib"] for p in series.get(("32k", "dynamic"), [])})

    idx = list(range(len(avail_sizes)))
    width = 0.18
    offsets = [-1.75 * width, -0.72 * width, 0.72 * width, 1.75 * width]
    bars_spec = [
        ("512k", "cost", "512K: +Sender CPU (cost)", "#9dc1ec", "///"),
        ("512k", "gain", "512K: Time Saved (benefit)", "#1f6fd6", ""),
        ("32k", "cost", "32K: +Sender CPU (cost)", "#f6b89e", "///"),
        ("32k", "gain", "32K: Time Saved (benefit)", "#e85d22", ""),
    ]

    bar_vals_all = [0.0]
    last_stats = {}
    for (rate, kind, lbl, color, hatch), off in zip(bars_spec, offsets):
        by_s = {p["size_mib"]: p for p in series.get((rate, "static"), [])}
        by_d = {p["size_mib"]: p for p in series.get((rate, "dynamic"), [])}
        vals = []
        for sz in avail_sizes:
            ps, pd = by_s.get(sz), by_d.get(sz)
            if ps and pd:
                if kind == "cost":
                    vals.append(max(0.0, pd["scpu_mean"] - ps["scpu_mean"]))
                else:
                    vals.append(max(0.0, ps["time_mean"] - pd["time_mean"]))
            else:
                vals.append(0.0)
        bar_vals_all.extend(vals)
        xs_pos = [i + off for i in idx]
        bars = ax_r.bar(
            xs_pos,
            vals,
            width=width * 0.90,
            color=color,
            edgecolor=INK if not hatch else MUTED,
            linewidth=0.6,
            hatch=hatch,
            label=lbl,
            zorder=3,
        )
        if avail_sizes:
            last_stats[(rate, kind)] = vals[-1]
            if 800 in avail_sizes:
                last_stats[(rate, kind, 800)] = vals[avail_sizes.index(800)]
            for k, bar in enumerate(bars):
                is_last = k == len(bars) - 1
                if (is_last and bar.get_height() >= 0.04) or (kind == "gain" and avail_sizes[k] in (500, 800) and bar.get_height() >= 0.04):
                    prefix = "+" if kind == "cost" else "-"
                    txt = f"{prefix}{bar.get_height():.2f}s"
                    ax_r.text(
                        bar.get_x() + bar.get_width() / 2,
                        bar.get_height() + max(0.02, max(bar_vals_all) * 0.015),
                        txt,
                        ha="center",
                        va="bottom",
                        rotation=90 if (kind == "cost" and is_last) else 0,
                        fontsize=7.3 if is_last else 7.1,
                        fontweight="bold" if is_last else "normal",
                        color=INK,
                        zorder=5,
                    )

    ymax_r = max(bar_vals_all) * 1.48 if max(bar_vals_all) > 0 else 1.0
    ax_r.set_ylim(0.0, ymax_r)
    ax_r.set_xticks(idx, [f"{sz}M" for sz in avail_sizes], fontsize=8.8)

    roi_lines = []
    c800, g800 = last_stats.get(("32k", "cost", 800), 0.0), last_stats.get(("32k", "gain", 800), 0.0)
    if g800 > 0 and c800 > 0.005:
        roi_lines.append(f"32 KiB/s (800M): +{c800:.2f}s CPU → -{g800:.2f}s wall (ROI {g800 / c800:.1f}×)")
    c1k, g1k = last_stats.get(("32k", "cost"), 0.0), last_stats.get(("32k", "gain"), 0.0)
    if c1k > 0 or g1k > 0:
        roi_lines.append(f"32 KiB/s (1000M): +{c1k:.2f}s CPU → -{g1k:.2f}s wall")
    if roi_lines:
        ax_r.text(
            0.03,
            0.97,
            "\n".join(roi_lines),
            transform=ax_r.transAxes,
            va="top",
            ha="left",
            fontsize=8.2,
            fontweight="bold",
            color=INK,
            bbox=dict(boxstyle="round,pad=0.32", facecolor=SURFACE, edgecolor=GRID),
        )

    ax_r.set_title("Trade-off: +Δ Sender CPU vs Transfer Time Saved (32 → 1,000 MiB)", color=INK, fontsize=11, loc="left")
    ax_r.set_xlabel("File Size (MiB)", color=INK, fontsize=9.5)
    ax_r.set_ylabel("Mean Time Delta (s)", color=INK, fontsize=9.5)
    ax_r.legend(loc="upper left", bbox_to_anchor=(0.0, 0.83), ncol=2, fontsize=7.6, frameon=True, facecolor=SURFACE, edgecolor=GRID)

    fig.suptitle(
        "SCH Trade-off Analysis: Extra Sender CPU Cost vs Transfer Time Saved (static vs dynamic)",
        color=INK,
        fontsize=12.2,
        x=0.015,
        ha="left",
    )
    fig.text(
        0.015,
        0.01,
        "Note: Mean values from 20 trials/size under single-stream throttling (--debug-throttle-worker 0:<rate>).",
        color=MUTED,
        fontsize=8.3,
    )
    fig.tight_layout(rect=(0, 0.04, 1, 0.93))
    fig.savefig(target, dpi=150, facecolor=SURFACE)
    plt.close(fig)


def _draw_streams(stream_rows, *, rate, title, target):
    from matplotlib import pyplot as plt

    rows = [r for r in stream_rows if str(r.get("rate")) == rate and str(r.get("trial", "1")) == "1"]
    if not rows:
        return False

    fig, axes = plt.subplots(3, 2, figsize=(14.0, 7.6), sharex="col", sharey="row", facecolor=SURFACE)
    profiles = [("static", "Static Scheduling"), ("dynamic", "Dynamic Work-Stealing")]

    for col, (prof, ptitle) in enumerate(profiles):
        prows = [r for r in rows if r.get("profile") == prof]
        for row_idx in range(3):
            ax = axes[row_idx][col]
            ax.set_facecolor(SURFACE)
            ax.yaxis.grid(True, color=GRID, linewidth=0.8)
            ax.xaxis.grid(True, color=GRID, linewidth=0.5, alpha=0.6)
            for side in ("top", "right"):
                ax.spines[side].set_visible(False)

        for wid in sorted(WORKER_COLORS):
            lbl, color = WORKER_COLORS[wid]
            wrows = sorted(
                [r for r in prows if int(r["worker_id"]) == wid],
                key=lambda x: float(x["t_seconds"]),
            )
            if not wrows:
                continue
            ts = [float(r["t_seconds"]) for r in wrows]
            tp = [max(0.01, float(r["throughput_bps"]) / bench.MIB) for r in wrows]
            inf = [int(r["inflight"]) + 0.03 * wid for r in wrows]
            stl = [int(r["stolen_chunks"]) for r in wrows]

            axes[0][col].plot(ts, tp, color=color, linewidth=1.8, label=lbl if col == 0 else None)
            axes[1][col].step(ts, inf, where="post", color=color, linewidth=1.6)
            axes[2][col].step(ts, stl, where="post", color=color, linewidth=1.8)

        axes[0][col].set_yscale("log")
        axes[0][col].set_title(ptitle, color=INK, fontsize=11, loc="left")
        axes[2][col].set_xlabel("Elapsed Time (s)", color=INK, fontsize=9.5)

    axes[0][0].set_ylabel("Per-Stream Rate (MiB/s)", color=INK, fontsize=9.5)
    axes[1][0].set_ylabel("Inflight Chunk", color=INK, fontsize=9.5)
    axes[2][0].set_ylabel("Stolen Chunks", color=INK, fontsize=9.5)
    handles, labels = axes[0][0].get_legend_handles_labels()
    if handles:
        fig.legend(handles, labels, loc="upper right", frameon=False, ncol=4, fontsize=9)
    fig.suptitle(title, color=INK, fontsize=12.5, x=0.015, ha="left")
    fig.tight_layout(rect=(0, 0.02, 1, 0.93))
    fig.savefig(target, dpi=150, facecolor=SURFACE)
    plt.close(fig)
    return True


def generate_all_charts(trials_csv, out_dir, streams_csv=None):
    import matplotlib

    matplotlib.use("Agg")
    rows = [r for r in bench.read_csv(trials_csv) if r.get("suite") == sch_scaling.SUITE]
    if not rows:
        raise bench.BenchError(f"no {sch_scaling.SUITE} rows in {trials_csv}")

    series = _group_points(rows)
    out = Path(out_dir).resolve()
    out.mkdir(parents=True, exist_ok=True)

    outputs = [
        out / "sch_time_scaling.png",
        out / "sch_throughput_scaling.png",
        out / "sch_tradeoff.png",
    ]
    _draw_two_panel(
        series,
        metric_key="time_mean",
        lo_key="time_lo",
        hi_key="time_hi",
        ylabel="Mean Transfer Time (s)",
        title="Mean Transfer Time under Single-Stream Throttling (1 → 1,000 MiB, lower is better)",
        target=outputs[0],
        x_log=False,
        higher_is_better=False,
    )
    _draw_two_panel(
        series,
        metric_key="tp_mean",
        lo_key="tp_lo",
        hi_key="tp_hi",
        ylabel="Mean Throughput (MiB/s)",
        title="Mean Throughput under Single-Stream Throttling (1 → 1,000 MiB, higher is better)",
        target=outputs[1],
        x_log=True,
        higher_is_better=True,
    )
    _draw_tradeoff(series, target=outputs[2])

    if streams_csv and Path(streams_csv).is_file():
        srows = bench.read_csv(streams_csv)
        p512 = out / "sch_streams_512k.png"
        if _draw_streams(
            srows,
            rate="512k",
            title="Per-Stream Throughput, Inflight & Stolen Chunks (800 MiB, Throttled 512 KiB/s)",
            target=p512,
        ):
            outputs.append(p512)
        p32 = out / "sch_streams_32k.png"
        if _draw_streams(
            srows,
            rate="32k",
            title="Per-Stream Throughput, Inflight & Stolen Chunks (800 MiB, Throttled 32 KiB/s)",
            target=p32,
        ):
            outputs.append(p32)
    return outputs


def main(argv=None):
    bench.setup_console()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--streams", type=Path, default=None)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        import matplotlib  # noqa: F401
    except ImportError:
        print("Lỗi: thiếu matplotlib", file=sys.stderr)
        return 3
    try:
        for p in generate_all_charts(args.input, args.out, streams_csv=args.streams):
            print(p)
    except bench.BenchError as err:
        print(f"Lỗi: {err}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
