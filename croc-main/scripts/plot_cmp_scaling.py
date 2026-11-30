#!/usr/bin/env python3
"""Vẽ bộ 4 biểu đồ đường (Throughput & CPU Receiver) từ trials.csv của bench_cmp_scaling.py.

Xuất vào --out:
  1. cmp_throughput_scaling.png   (3 biểu đồ ngang: Text | Mixed | ZIP, mỗi ô 2 đường)
  2. cmp_cpu_scaling.png          (3 biểu đồ ngang: Text | Mixed | ZIP, mỗi ô 2 đường)
  3. cmp_throughput_combined.png  (1 biểu đồ tổng hợp 6 đường: 3 cặp màu x 2 nét)
  4. cmp_cpu_combined.png         (1 biểu đồ tổng hợp 6 đường CPU Receiver)
"""

import argparse
from pathlib import Path
import sys

import bench_cmp_scaling as scaling
import croc_bench as bench

SURFACE, INK, MUTED, GRID = "#fcfcfb", "#0b0b0b", "#52514e", "#e1e0d9"

DATASET_META = [
    ("text", "Văn bản (Text)", "Text", "#1f6fd6"),
    ("mixed", "Hỗn hợp (Mixed)", "Mixed", "#e85d22"),
    ("zip", "ZIP (Nén sẵn)", "ZIP", "#009e73"),
]

PAIR_COLORS = {
    "base": ("croc-base", "#2a78d6", "--", "o"),
    "upgraded": ("croc-upgraded", "#eb6834", "-", "s"),
}

LOG_TICKS = [1, 10, 32, 100, 200, 500, 800, 1000]
LINEAR_TICKS = [0, 200, 500, 800, 1000]


def _group_points(rows):
    """Nhóm các lượt đạt theo (dataset, profile) -> list các dict đã sắp theo size_mib."""
    grouped = {}
    for row in rows:
        if row.get("status") != "ok":
            continue
        key = (row["dataset"], row["profile"], int(row["size_mib"]))
        grouped.setdefault(key, []).append(row)

    series = {}
    for (ds, prof, size_mib), items in sorted(grouped.items(), key=lambda item: item[0][2]):
        tp_vals = [float(r["mib_per_s"]) for r in items if r.get("mib_per_s") not in (None, "")]
        cpu_vals = [
            float(r["receiver_cpu_s"]) for r in items if r.get("receiver_cpu_s") not in (None, "")
        ]
        tp_stats = bench.distribution_stats(tp_vals)
        cpu_stats = bench.distribution_stats(cpu_vals)
        tp_ci = tp_stats["ci95"] or 0.0
        cpu_ci = cpu_stats["ci95"] or 0.0
        series.setdefault((ds, prof), []).append(
            {
                "size_mib": size_mib,
                "tp_mean": tp_stats["mean"],
                "tp_lo": tp_stats["mean"] - tp_ci,
                "tp_hi": tp_stats["mean"] + tp_ci,
                "cpu_mean": cpu_stats["mean"],
                "cpu_lo": max(0.0, cpu_stats["mean"] - cpu_ci),
                "cpu_hi": cpu_stats["mean"] + cpu_ci,
            }
        )
    return series


def _style_axis(ax, *, x_log=False, rotate_log_ticks=False):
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
        if rotate_log_ticks:
            ax.set_xticks(LOG_TICKS, [str(t) for t in LOG_TICKS], fontsize=8, rotation=30, ha="right")
        else:
            ax.set_xticks(LOG_TICKS, [str(t) for t in LOG_TICKS], fontsize=8.5)
        ax.set_xlim(0.85, 1300)
        ax.minorticks_off()
        ax.axvline(32, color="#b5b4aa", linestyle=":", linewidth=1.1, zorder=1)
    else:
        ax.set_xticks(LINEAR_TICKS, [str(t) for t in LINEAR_TICKS], fontsize=8.5)
        ax.set_xlim(-35, 1080)


def _draw_triptych(series, *, metric_key, lo_key, hi_key, ylabel, title, target, x_log, higher_is_better):
    from matplotlib import pyplot as plt

    fig, axes = plt.subplots(1, 3, figsize=(15.4, 5.0), facecolor=SURFACE)
    for ax, (ds, ds_title, _, _) in zip(axes, DATASET_META):
        _style_axis(ax, x_log=x_log, rotate_log_ticks=x_log)
        vals_all = []
        last_vals = {}
        for prof in ("base", "upgraded"):
            pts = series.get((ds, prof), [])
            if not pts:
                continue
            label, color, lstyle, marker = PAIR_COLORS[prof]
            xs = [p["size_mib"] for p in pts]
            ys = [p[metric_key] for p in pts]
            lo = [p[lo_key] for p in pts]
            hi = [p[hi_key] for p in pts]
            vals_all.extend(lo + hi)
            last_vals[prof] = (xs[-1], ys[-1])
            ax.fill_between(xs, lo, hi, color=color, alpha=0.13, linewidth=0)
            ax.plot(
                xs,
                ys,
                color=color,
                linestyle=lstyle,
                linewidth=2.3 if prof == "upgraded" else 1.9,
                marker=marker,
                markersize=5.5,
                markerfacecolor=color if prof == "upgraded" else SURFACE,
                markeredgewidth=1.4,
                label=label,
                zorder=3 if prof == "upgraded" else 2,
            )

        if vals_all:
            ymin, ymax = min(vals_all), max(vals_all)
            span = ymax - ymin or ymax * 0.2 or 1.0
            if x_log:
                ax.set_ylim(max(0.0, ymin - span * 0.22), ymax + span * 0.30)
            else:
                ax.set_ylim(0.0, ymax * 1.18)

        if "base" in last_vals and "upgraded" in last_vals:
            bx, by = last_vals["base"]
            ux, uy = last_vals["upgraded"]
            if by and by > 0:
                if higher_is_better:
                    pct = (uy - by) / by * 100.0
                    badge = f"{pct:+.1f}% tại {ux} MiB"
                    good = pct >= 0
                else:
                    pct = (by - uy) / by * 100.0
                    badge = f"-{pct:.1f}% CPU tại {ux} MiB" if pct >= 0 else f"+{-pct:.1f}% CPU"
                    good = pct >= 0
                ax.text(
                    0.04,
                    0.94,
                    badge,
                    transform=ax.transAxes,
                    va="top",
                    ha="left",
                    fontsize=9,
                    fontweight="bold",
                    color="#c74b19" if good else MUTED,
                    bbox=dict(boxstyle="round,pad=0.28", facecolor=SURFACE, edgecolor=GRID),
                )

        if x_log:
            ax.text(33.5, ax.get_ylim()[0] + (ax.get_ylim()[1] - ax.get_ylim()[0]) * 0.04, "32 MiB", fontsize=7.5, color=MUTED)
        ax.set_title(ds_title, color=INK, fontsize=11, loc="left")
        ax.set_xlabel("Kích thước file (MiB)", color=INK, fontsize=9.5)
        ax.set_ylabel(ylabel, color=INK, fontsize=9.5)

    handles, labels = axes[0].get_legend_handles_labels()
    if handles:
        fig.legend(handles, labels, loc="upper right", frameon=False, ncol=2, fontsize=10)
    fig.suptitle(title, color=INK, fontsize=12.5, x=0.015, ha="left")
    fig.text(
        0.015,
        0.01,
        "Đường: Mean (trung bình); dải bóng: khoảng tin cậy 95% CI. WAN tc netem 80 mbit / 10 ms, cô lập --sched static.",
        color=MUTED,
        fontsize=8.5,
    )
    fig.tight_layout(rect=(0, 0.04, 1, 0.91))
    fig.savefig(target, dpi=150, facecolor=SURFACE)
    plt.close(fig)


def _draw_combined(series, *, metric_key, ylabel, title, target, x_log):
    from matplotlib import pyplot as plt

    fig, ax = plt.subplots(figsize=(10.6, 5.4), facecolor=SURFACE)
    _style_axis(ax, x_log=x_log)
    vals_all = []

    for ds, _, short_label, color in DATASET_META:
        pts_b = series.get((ds, "base"), [])
        pts_u = series.get((ds, "upgraded"), [])
        if pts_b and pts_u:
            by_size_b = {p["size_mib"]: p[metric_key] for p in pts_b}
            common_x = [p["size_mib"] for p in pts_u if p["size_mib"] in by_size_b]
            if common_x:
                yb_c = [by_size_b[x] for x in common_x]
                yu_c = [p[metric_key] for p in pts_u if p["size_mib"] in by_size_b]
                ax.fill_between(common_x, yb_c, yu_c, color=color, alpha=0.10, linewidth=0)

        for prof, suffix, lstyle, marker, lw in (
            ("base", "croc-base", "--", "o", 1.8),
            ("upgraded", "croc-upgraded", "-", "s", 2.5),
        ):
            pts = series.get((ds, prof), [])
            if not pts:
                continue
            xs = [p["size_mib"] for p in pts]
            ys = [p[metric_key] for p in pts]
            vals_all.extend(ys)
            ax.plot(
                xs,
                ys,
                color=color,
                linestyle=lstyle,
                linewidth=lw,
                marker=marker,
                markersize=5.2,
                markerfacecolor=color if prof == "upgraded" else SURFACE,
                markeredgewidth=1.3,
                label=f"{short_label} — {suffix}",
                zorder=3 if prof == "upgraded" else 2,
            )

    if vals_all:
        ymin, ymax = min(vals_all), max(vals_all)
        span = ymax - ymin or 1.0
        if x_log:
            ax.set_ylim(max(0.0, ymin - span * 0.14), ymax + span * 0.28)
        else:
            ax.set_ylim(0.0, ymax * 1.22)

    if x_log:
        ax.text(33.5, ax.get_ylim()[0] + (ax.get_ylim()[1] - ax.get_ylim()[0]) * 0.03, "32 MiB", fontsize=8, color=MUTED)
    ax.set_xlabel("Kích thước file (MiB)", color=INK, fontsize=10)
    ax.set_ylabel(ylabel, color=INK, fontsize=10)
    ax.legend(loc="upper left", ncol=3, fontsize=8.5, frameon=True, facecolor=SURFACE, edgecolor=GRID)
    fig.suptitle(title, color=INK, fontsize=12, x=0.015, ha="left")
    fig.text(
        0.015,
        0.01,
        "Đường: Mean · Màu: loại dữ liệu (Text / Hỗn hợp / ZIP) · Nét đứt ○: croc-base · Nét liền ■: croc-upgraded. WAN 80 mbit / 10 ms (--sched static).",
        color=MUTED,
        fontsize=8.5,
    )
    fig.tight_layout(rect=(0, 0.04, 1, 0.94))
    fig.savefig(target, dpi=150, facecolor=SURFACE)
    plt.close(fig)


def generate_all_charts(trials_csv, out_dir):
    import matplotlib

    matplotlib.use("Agg")
    rows = bench.read_csv(trials_csv)
    rows = [r for r in rows if r.get("suite") == scaling.SUITE]
    if not rows:
        raise bench.BenchError(f"không có dữ liệu {scaling.SUITE} trong {trials_csv}")

    series = _group_points(rows)
    out = Path(out_dir).resolve()
    out.mkdir(parents=True, exist_ok=True)

    outputs = [
        out / "cmp_throughput_scaling.png",
        out / "cmp_cpu_scaling.png",
        out / "cmp_throughput_combined.png",
        out / "cmp_cpu_combined.png",
    ]
    _draw_triptych(
        series,
        metric_key="tp_mean",
        lo_key="tp_lo",
        hi_key="tp_hi",
        ylabel="Mean Throughput (MiB/s)",
        title="Mean Throughput trên WAN (80 mbit/10 ms) theo kích thước file: croc-base vs croc-upgraded",
        target=outputs[0],
        x_log=True,
        higher_is_better=True,
    )
    _draw_triptych(
        series,
        metric_key="cpu_mean",
        lo_key="cpu_lo",
        hi_key="cpu_hi",
        ylabel="Mean CPU Receiver (giây)",
        title="Mean CPU Receiver trên WAN theo kích thước file (thấp hơn = tốt hơn)",
        target=outputs[1],
        x_log=False,
        higher_is_better=False,
    )
    _draw_combined(
        series,
        metric_key="tp_mean",
        ylabel="Mean Throughput (MiB/s)",
        title="Tổng hợp Mean Throughput WAN (6 đường): Text / Hỗn hợp / ZIP (1 → 1000 MiB)",
        target=outputs[2],
        x_log=True,
    )
    _draw_combined(
        series,
        metric_key="cpu_mean",
        ylabel="Mean CPU Receiver (giây)",
        title="Tổng hợp Mean CPU Receiver WAN (6 đường): Text / Hỗn hợp / ZIP (1 → 1000 MiB)",
        target=outputs[3],
        x_log=False,
    )
    return outputs


def main(argv=None):
    bench.setup_console()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True, help="file trials.csv đã gộp")
    parser.add_argument("--out", type=Path, required=True, help="thư mục xuất 4 PNG")
    args = parser.parse_args(argv)
    try:
        import matplotlib  # noqa: F401
    except ImportError:
        print("Lỗi: thiếu matplotlib (python -m pip install matplotlib)", file=sys.stderr)
        return 3
    try:
        for p in generate_all_charts(args.input, args.out):
            print(p)
    except bench.BenchError as err:
        print(f"Lỗi: {err}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
