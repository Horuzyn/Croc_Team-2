#!/usr/bin/env python3
"""Plot 4 publication-grade English charts for MRK Size-Scaling (10 -> 1,000 MiB).

Outputs to --out:
  1. mrk_resend_scaling.png      (2-panel: Mean Wire Resent % for 0 vs 3 Corrupt Chunks)
  2. mrk_time_scaling.png        (2-panel: Mean Resume Time (s) for 0 vs 3 Corrupt Chunks)
  3. mrk_corrupt_sweep_800m.png  (2-panel: 800 MiB Corrupt Sweep {0,1,3,5} Wire % & Time)
  4. mrk_tradeoff.png            (2-panel: Zero-Error Cost vs Corrupt-Recovery Payoff & ROI)
"""

import argparse
from pathlib import Path
import sys

import matplotlib

matplotlib.use("Agg")
from matplotlib import pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402

import croc_bench as bench  # noqa: E402

SURFACE = "#fcfcfb"
INK = "#0b0b0b"
MUTED = "#52514e"
GRID = "#e1e0d9"

COLORS = {
    "base": ("croc-base (v11.6.6)", "#2a78d6", "--", "o"),
    "upgraded": ("croc-upgraded (--merkle-resume)", "#eb6834", "-", "s"),
}
GREEN = "#009e73"
AMBER = "#d97706"
SLATE = "#334155"

SIZE_TICKS = [10, 32, 100, 200, 500, 800, 1000]


def _style_axis(ax, *, x_log=False, ticks=None):
    ax.set_facecolor(SURFACE)
    ax.yaxis.grid(True, color=GRID, linewidth=0.8)
    ax.xaxis.grid(True, color=GRID, linewidth=0.5, alpha=0.7)
    ax.set_axisbelow(True)
    ax.tick_params(colors=MUTED, length=3.5, labelsize=9)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    ax.spines["left"].set_color("#c3c2b7")
    ax.spines["bottom"].set_color("#c3c2b7")
    if x_log:
        ax.set_xscale("log")
        tick_list = ticks or SIZE_TICKS
        ax.set_xticks(tick_list, [str(t) for t in tick_list], fontsize=8.2, rotation=28, ha="right")
        ax.set_xlim(min(tick_list) * 0.78, max(tick_list) * 1.48)
        ax.minorticks_off()


def _aggregate(rows):
    """Group completed trials by (corrupt_chunks, profile, size_mib)."""
    grouped = {}
    for row in rows:
        if row.get("status") not in ("ok", "corrupt"):
            continue
        key = (int(row["corrupt_chunks"]), row["profile"], int(row["size_mib"]))
        grouped.setdefault(key, []).append(row)

    series = {}
    for (corrupt, prof, size_mib), items in sorted(grouped.items(), key=lambda item: item[0][2]):
        def vals(col, scale=1.0):
            return [float(r[col]) * scale for r in items if r.get(col) not in (None, "")]

        resend = bench.distribution_stats(vals("full_resend_ratio", 100.0))
        sec = bench.distribution_stats(vals("resume_seconds"))
        wire_mib = bench.distribution_stats(vals("resume_wire_bytes", 1.0 / bench.MIB))
        oh_mib = bench.distribution_stats(vals("wire_overhead_bytes", 1.0 / bench.MIB))
        tot_cpu = bench.distribution_stats(vals("resume_total_cpu_s"))
        rounds = bench.distribution_stats(vals("request_rounds"))

        series.setdefault((corrupt, prof), []).append(
            {
                "size_mib": size_mib,
                "resend_mean": resend["mean"] or 0.0,
                "resend_ci": resend["ci95"] or 0.0,
                "sec_mean": sec["mean"] or 0.0,
                "sec_ci": sec["ci95"] or 0.0,
                "wire_mib": wire_mib["mean"] or 0.0,
                "overhead_mib": oh_mib["mean"] or 0.0,
                "cpu_mean": tot_cpu["mean"] or 0.0,
                "rounds_med": rounds["median"] or 1.0,
            }
        )
    return series


def _lookup_map(pts):
    return {p["size_mib"]: p for p in pts}


def plot_resend_scaling(series, out_path):
    fig, axes = plt.subplots(1, 2, figsize=(13.6, 5.2), facecolor=SURFACE, sharey=True)
    panels = [
        (0, "Clean Resume (0 Corrupt Chunks)"),
        (3, "Bit-Flip Recovery (3 Corrupt Chunks)"),
    ]

    for ax, (corrupt, subtitle) in zip(axes, panels):
        _style_axis(ax, x_log=True)
        ax.axhline(50.0, color="#94a3b8", linestyle=":", linewidth=1.1, zorder=1)
        ax.text(10.5, 53.5, "50% ideal uncorrupted remainder", fontsize=8, color=MUTED)

        for prof in ("base", "upgraded"):
            pts = series.get((corrupt, prof), [])
            if not pts:
                continue
            label, color, ls, marker = COLORS[prof]
            xs = [p["size_mib"] for p in pts]
            ys = [p["resend_mean"] for p in pts]
            lo = [max(0.0, p["resend_mean"] - p["resend_ci"]) for p in pts]
            hi = [p["resend_mean"] + p["resend_ci"] for p in pts]
            ax.fill_between(xs, lo, hi, color=color, alpha=0.14, linewidth=0)
            ax.plot(
                xs, ys, color=color, linestyle=ls,
                linewidth=2.4 if prof == "upgraded" else 2.0,
                marker=marker, markersize=5.8,
                markerfacecolor=color if prof == "upgraded" else SURFACE,
                markeredgewidth=1.5, label=label, zorder=3 if prof == "upgraded" else 2,
            )

        base_map = _lookup_map(series.get((corrupt, "base"), []))
        upg_map = _lookup_map(series.get((corrupt, "upgraded"), []))
        if corrupt == 0:
            if 1000 in upg_map:
                p = upg_map[1000]
                ax.annotate(
                    f"Both ~{p['resend_mean']:.0f}% (1 round)",
                    xy=(1000, p["resend_mean"]), xytext=(420, 74),
                    fontsize=8.5, fontweight="bold", color=INK,
                    bbox=dict(boxstyle="round,pad=0.3", fc="#f1f5f9", ec="#cbd5e1", lw=0.9),
                    arrowprops=dict(arrowstyle="->", color=MUTED, lw=0.9),
                )
        else:
            for sz, dy_b, dy_u in ((100, 14, -18), (1000, 14, -18)):
                if sz in base_map and sz in upg_map:
                    bp, up = base_map[sz], upg_map[sz]
                    ax.annotate(
                        f"{bp['resend_mean']:.0f}% ({int(round(bp['rounds_med']))}r)",
                        xy=(sz, bp["resend_mean"]), xytext=(0, dy_b),
                        textcoords="offset points", ha="center",
                        fontsize=8.5, fontweight="bold", color="#1e40af",
                    )
                    ax.annotate(
                        f"{up['resend_mean']:.0f}% ({int(round(up['rounds_med']))}r)",
                        xy=(sz, up["resend_mean"]), xytext=(0, dy_u),
                        textcoords="offset points", ha="center",
                        fontsize=8.5, fontweight="bold", color="#c2410c",
                    )

        ax.set_title(subtitle, fontsize=11.5, fontweight="bold", color=INK, pad=10)
        ax.set_xlabel("File Size (MiB, log scale)", fontsize=9.5, color=INK)
        ax.set_ylim(0, 185)

    axes[0].set_ylabel("Mean Wire Data Resent (% of File Size)", fontsize=9.8, color=INK)
    handles, labels = axes[0].get_legend_handles_labels()
    fig.legend(
        handles, labels, loc="upper center", bbox_to_anchor=(0.5, 0.945),
        ncol=2, frameon=False, fontsize=9.5,
    )
    fig.suptitle(
        "MRK Size-Scaling (10 -> 1,000 MiB): Wire Data Resent After 50% Cut (Mean ± 95% CI)",
        fontsize=13, fontweight="bold", color=INK, y=0.995,
    )
    fig.subplots_adjust(left=0.065, right=0.985, top=0.81, bottom=0.14, wspace=0.08)
    fig.savefig(out_path, dpi=300, bbox_inches="tight", pad_inches=0.20, facecolor=SURFACE)
    plt.close(fig)


def plot_time_scaling(series, out_path):
    fig, axes = plt.subplots(1, 2, figsize=(13.6, 5.2), facecolor=SURFACE)
    panels = [
        (0, "Clean Resume (0 Corrupt: Verification Cost)"),
        (3, "Bit-Flip Recovery (3 Corrupt: Selective Repair Speedup)"),
    ]

    for ax, (corrupt, subtitle) in zip(axes, panels):
        _style_axis(ax, x_log=True)
        vals = []
        for prof in ("base", "upgraded"):
            pts = series.get((corrupt, prof), [])
            if not pts:
                continue
            label, color, ls, marker = COLORS[prof]
            xs = [p["size_mib"] for p in pts]
            ys = [p["sec_mean"] for p in pts]
            lo = [max(0.0, p["sec_mean"] - p["sec_ci"]) for p in pts]
            hi = [p["sec_mean"] + p["sec_ci"] for p in pts]
            vals.extend(hi)
            ax.fill_between(xs, lo, hi, color=color, alpha=0.14, linewidth=0)
            ax.plot(
                xs, ys, color=color, linestyle=ls,
                linewidth=2.4 if prof == "upgraded" else 2.0,
                marker=marker, markersize=5.8,
                markerfacecolor=color if prof == "upgraded" else SURFACE,
                markeredgewidth=1.5, label=label, zorder=3 if prof == "upgraded" else 2,
            )

        ymax = max(vals) if vals else 1.0
        ax.set_ylim(0, ymax * 1.24)

        base_map = _lookup_map(series.get((corrupt, "base"), []))
        upg_map = _lookup_map(series.get((corrupt, "upgraded"), []))
        for sz in (100, 500, 1000):
            if sz in base_map and sz in upg_map and base_map[sz]["sec_mean"] > 0:
                b, u = base_map[sz]["sec_mean"], upg_map[sz]["sec_mean"]
                pct = (u - b) / b * 100.0
                if corrupt == 0:
                    ax.annotate(
                        f"{pct:+.1f}%",
                        xy=(sz, u), xytext=(0, 10), textcoords="offset points",
                        ha="center", fontsize=8.3, fontweight="bold", color="#c2410c",
                        bbox=dict(boxstyle="round,pad=0.22", fc="#fff7ed", ec="#fdba74", lw=0.8),
                    )
                else:
                    dx = -8 if sz == 1000 else 0
                    ax.annotate(
                        f"{pct:+.1f}%",
                        xy=(sz, u), xytext=(dx, -20), textcoords="offset points",
                        ha="center", fontsize=8.3, fontweight="bold", color=GREEN,
                        bbox=dict(boxstyle="round,pad=0.22", fc="#ecfdf5", ec="#6ee7b7", lw=0.8),
                    )

        ax.set_title(subtitle, fontsize=11.5, fontweight="bold", color=INK, pad=10)
        ax.set_xlabel("File Size (MiB, log scale)", fontsize=9.5, color=INK)

    axes[0].set_ylabel("Mean Resume Time (seconds, lower is better)", fontsize=9.8, color=INK)
    handles, labels = axes[0].get_legend_handles_labels()
    fig.legend(
        handles, labels, loc="upper center", bbox_to_anchor=(0.5, 0.945),
        ncol=2, frameon=False, fontsize=9.5,
    )
    fig.suptitle(
        "MRK Size-Scaling (10 -> 1,000 MiB): End-to-End Resume Duration (Mean ± 95% CI)",
        fontsize=13, fontweight="bold", color=INK, y=0.995,
    )
    fig.subplots_adjust(left=0.065, right=0.985, top=0.81, bottom=0.14, wspace=0.16)
    fig.savefig(out_path, dpi=300, bbox_inches="tight", pad_inches=0.20, facecolor=SURFACE)
    plt.close(fig)


def plot_corrupt_sweep_800m(series, out_path):
    corrupts = sorted({
        c for (c, _), pts in series.items() if any(p["size_mib"] == 800 for p in pts)
    })
    if not corrupts:
        corrupts = sorted({c for (c, _) in series})
        target_size = max(p["size_mib"] for pts in series.values() for p in pts)
    else:
        target_size = 800

    base_pts = []
    upg_pts = []
    for c in corrupts:
        b_map = _lookup_map(series.get((c, "base"), []))
        u_map = _lookup_map(series.get((c, "upgraded"), []))
        base_pts.append(b_map.get(target_size))
        upg_pts.append(u_map.get(target_size))

    fig, axes = plt.subplots(1, 2, figsize=(13.6, 5.1), facecolor=SURFACE)
    x = np.arange(len(corrupts))
    w = 0.36

    # Panel 1: Wire Resent %
    ax = axes[0]
    _style_axis(ax)
    b_res = [p["resend_mean"] if p else 0.0 for p in base_pts]
    b_rci = [p["resend_ci"] if p else 0.0 for p in base_pts]
    u_res = [p["resend_mean"] if p else 0.0 for p in upg_pts]
    u_rci = [p["resend_ci"] if p else 0.0 for p in upg_pts]

    ax.bar(x - w / 2, b_res, w, yerr=b_rci, capsize=4, color="#2a78d6", label=COLORS["base"][0], zorder=3)
    ax.bar(x + w / 2, u_res, w, yerr=u_rci, capsize=4, color="#eb6834", label=COLORS["upgraded"][0], zorder=3)
    for i, c in enumerate(corrupts):
        if base_pts[i]:
            r_b = int(round(base_pts[i]["rounds_med"]))
            ax.text(
                x[i] - w / 2, b_res[i] + b_rci[i] + 3.5,
                f"{b_res[i]:.0f}%\n({r_b}r)", ha="center", va="bottom",
                fontsize=8.2, fontweight="bold", color="#1e40af",
            )
        if upg_pts[i]:
            r_u = int(round(upg_pts[i]["rounds_med"]))
            ax.text(
                x[i] + w / 2, u_res[i] + u_rci[i] + 3.5,
                f"{u_res[i]:.0f}%\n({r_u}r)", ha="center", va="bottom",
                fontsize=8.2, fontweight="bold", color="#c2410c",
            )
    ax.set_xticks(x, [f"{c} corrupt" for c in corrupts], fontsize=9.2)
    ax.set_ylim(0, max(b_res + u_res + [150.0]) * 1.24)
    ax.set_title("Wire Data Resent (% of File Size)", fontsize=11.5, fontweight="bold", color=INK, pad=10)
    ax.set_ylabel("Mean Wire Resent (% of File Size)", fontsize=9.5, color=INK)

    # Panel 2: Resume Time (s)
    ax = axes[1]
    _style_axis(ax)
    b_sec = [p["sec_mean"] if p else 0.0 for p in base_pts]
    b_sci = [p["sec_ci"] if p else 0.0 for p in base_pts]
    u_sec = [p["sec_mean"] if p else 0.0 for p in upg_pts]
    u_sci = [p["sec_ci"] if p else 0.0 for p in upg_pts]

    ax.bar(x - w / 2, b_sec, w, yerr=b_sci, capsize=4, color="#2a78d6", zorder=3)
    ax.bar(x + w / 2, u_sec, w, yerr=u_sci, capsize=4, color="#eb6834", zorder=3)
    ymax = max(b_sec + u_sec + [1.0])
    for i, c in enumerate(corrupts):
        if base_pts[i] and upg_pts[i] and b_sec[i] > 0:
            ax.text(
                x[i] - w / 2, b_sec[i] + b_sci[i] + ymax * 0.02,
                f"{b_sec[i]:.2f}s", ha="center", va="bottom", fontsize=8.2, color="#1e40af", fontweight="bold"
            )
            ax.text(
                x[i] + w / 2, u_sec[i] + u_sci[i] + ymax * 0.02,
                f"{u_sec[i]:.2f}s", ha="center", va="bottom", fontsize=8.2, color="#c2410c", fontweight="bold"
            )
            pct = (u_sec[i] - b_sec[i]) / b_sec[i] * 100.0
            badge_y = max(b_sec[i] + b_sci[i], u_sec[i] + u_sci[i]) + ymax * 0.14
            ax.text(
                x[i], badge_y,
                f"{pct:+.1f}%",
                ha="center", va="bottom", fontsize=8.5, fontweight="bold",
                color=GREEN if pct < 0 else "#c2410c",
                bbox=dict(
                    boxstyle="round,pad=0.22",
                    fc="#ecfdf5" if pct < 0 else "#fff7ed",
                    ec="#6ee7b7" if pct < 0 else "#fdba74",
                    lw=0.8,
                ),
            )

    ax.set_xticks(x, [f"{c} corrupt" for c in corrupts], fontsize=9.2)
    ax.set_ylim(0, ymax * 1.32)
    ax.set_title("End-to-End Resume Duration (seconds)", fontsize=11.5, fontweight="bold", color=INK, pad=10)
    ax.set_ylabel("Mean Resume Time (seconds)", fontsize=9.5, color=INK)

    handles, labels = axes[0].get_legend_handles_labels()
    fig.legend(
        handles, labels, loc="upper center", bbox_to_anchor=(0.5, 0.945),
        ncol=2, frameon=False, fontsize=9.5,
    )
    fig.suptitle(
        f"MRK Corrupt-Chunk Sweep at {target_size} MiB: Constant-Cost Selective Repair vs Full Resend",
        fontsize=13, fontweight="bold", color=INK, y=0.995,
    )
    fig.subplots_adjust(left=0.065, right=0.985, top=0.81, bottom=0.12, wspace=0.16)
    fig.savefig(out_path, dpi=300, bbox_inches="tight", pad_inches=0.20, facecolor=SURFACE)
    plt.close(fig)


def plot_tradeoff(series, out_path):
    b0 = _lookup_map(series.get((0, "base"), []))
    u0 = _lookup_map(series.get((0, "upgraded"), []))
    b3 = _lookup_map(series.get((3, "base"), []))
    u3 = _lookup_map(series.get((3, "upgraded"), []))

    sizes = sorted(set(b0) & set(u0) & set(b3) & set(u3))
    if not sizes:
        sizes = sorted(set(b0) & set(u0))

    x = np.arange(len(sizes))
    extra_t = [u0[s]["sec_mean"] - b0[s]["sec_mean"] for s in sizes]
    extra_cpu = [u0[s]["cpu_mean"] - b0[s]["cpu_mean"] for s in sizes]
    manifest_mib = [max(0.0, u0[s]["wire_mib"] - b0[s]["wire_mib"]) for s in sizes]

    fig, axes = plt.subplots(1, 2, figsize=(14.0, 5.4), facecolor=SURFACE)

    # Panel 1: Zero-error overhead (0 Corrupt)
    ax1 = axes[0]
    _style_axis(ax1)
    ax1.axhline(0.0, color=MUTED, linewidth=0.9, linestyle="-")
    bars = ax1.bar(x, extra_t, width=0.52, color="#fb923c", edgecolor="#c2410c", linewidth=0.9,
                   label="Extra Resume Time Δt (s)", zorder=3)
    ax1.set_xticks(x, [f"{s}M" for s in sizes], fontsize=8.8)
    ax1.set_xlabel("File Size (MiB)", fontsize=9.5, color=INK)
    ax1.set_ylabel("Extra Wall Time Δt (s)", fontsize=9.5, color="#c2410c")

    ax1_r = ax1.twinx()
    ax1_r.spines["top"].set_visible(False)
    ax1_r.spines["left"].set_visible(False)
    ax1_r.spines["right"].set_color(SLATE)
    ax1_r.plot(x, extra_cpu, color=SLATE, marker="D", markersize=5.2, linewidth=2.0,
               label="Extra Total CPU ΔCPU (s)", zorder=4)
    ax1_r.set_ylabel("Extra Total CPU ΔCPU (s)", fontsize=9.5, color=SLATE)
    ax1_r.tick_params(colors=SLATE, labelsize=8.8)

    max_dt = max([abs(v) for v in extra_t] + [0.1])
    min_dt = min(extra_t + [0.0])
    ax1.set_ylim(min(0.0, min_dt * 1.25), max_dt * 1.38)
    max_dc = max([abs(v) for v in extra_cpu] + [0.1])
    ax1_r.set_ylim(min(0.0, min(extra_cpu + [0.0]) * 1.25), max_dc * 1.38)

    for i, s in enumerate(sizes):
        if s in (100, 500, 800, 1000):
            ax1.annotate(
                f"{extra_t[i]:+.2f}s",
                xy=(x[i], max(extra_t[i], 0.0)), xytext=(0, 8), textcoords="offset points",
                ha="center", va="bottom",
                fontsize=8.1, fontweight="bold", color="#9a3412",
                bbox=dict(boxstyle="round,pad=0.14", fc=SURFACE, ec="none", alpha=0.85),
                zorder=5,
            )

    if sizes:
        last_oh = manifest_mib[-1]
        last_pct = (last_oh / sizes[-1]) * 100.0 if sizes[-1] > 0 else 0.0
        ax1.text(
            0.03, 0.94,
            f"Manifest + wire overhead at {sizes[-1]}M:\n{last_oh:+.2f} MiB ({last_pct:.2f}% of file)",
            transform=ax1.transAxes, va="top", ha="left", fontsize=8.3, color=INK,
            bbox=dict(boxstyle="round,pad=0.32", fc="#fffbeb", ec="#fcd34d", lw=0.9),
        )
    h1, l1 = ax1.get_legend_handles_labels()
    h2, l2 = ax1_r.get_legend_handles_labels()
    ax1.legend(h1 + h2, l1 + l2, loc="upper right", frameon=False, fontsize=8.3)
    ax1.set_title("Cost in Clean Resume (0 Corrupt Chunks)", fontsize=11.3, fontweight="bold", color=INK, pad=10)

    # Panel 2: Corrupt-Recovery Payoff (3 Corrupt)
    ax2 = axes[1]
    _style_axis(ax2)
    wire_saved = [max(0.0, b3[s]["wire_mib"] - u3[s]["wire_mib"]) if s in b3 and s in u3 else 0.0 for s in sizes]
    time_saved = [(b3[s]["sec_mean"] - u3[s]["sec_mean"]) if s in b3 and s in u3 else 0.0 for s in sizes]

    ax2.bar(x, wire_saved, width=0.52, color=GREEN, alpha=0.86, edgecolor="#065f46", linewidth=0.9,
            label="Wire Data Saved (MiB)", zorder=3)
    ax2.set_xticks(x, [f"{s}M" for s in sizes], fontsize=8.8)
    ax2.set_xlabel("File Size (MiB)", fontsize=9.5, color=INK)
    ax2.set_ylabel("Wire Data Saved vs croc-base (MiB)", fontsize=9.5, color="#065f46")
    max_ws = max(wire_saved + [1.0])
    ax2.set_ylim(0, max_ws * 1.28)

    ax2_r = ax2.twinx()
    ax2_r.spines["top"].set_visible(False)
    ax2_r.spines["left"].set_visible(False)
    ax2_r.spines["right"].set_color(AMBER)
    ax2_r.plot(x, time_saved, color=AMBER, marker="o", markersize=5.8, linewidth=2.2,
               label="Resume Time Saved (s)", zorder=4)
    ax2_r.set_ylabel("Resume Time Saved (seconds)", fontsize=9.5, color=AMBER)
    ax2_r.tick_params(colors=AMBER, labelsize=8.8)
    max_ts = max(time_saved + [0.5])
    min_ts = min(time_saved + [0.0])
    ax2_r.set_ylim(min(0.0, min_ts * 1.2), max_ts * 1.32)

    roi_lines = []
    for s in (800, 1000):
        if s in b3 and s in u3 and s in b0 and s in u0:
            i = sizes.index(s)
            cost_t = max(0.001, extra_t[i])
            roi_t = time_saved[i] / cost_t
            roi_lines.append(f"{s}M: saves {wire_saved[i]:.0f} MiB & {time_saved[i]:+.2f}s (ROI {roi_t:.1f}x)")
    if roi_lines:
        ax2.text(
            0.03, 0.94, "\n".join(roi_lines),
            transform=ax2.transAxes, va="top", ha="left", fontsize=8.3, fontweight="bold", color="#065f46",
            bbox=dict(boxstyle="round,pad=0.32", fc="#ecfdf5", ec="#6ee7b7", lw=0.9),
        )

    h3, l3 = ax2.get_legend_handles_labels()
    h4, l4 = ax2_r.get_legend_handles_labels()
    ax2.legend(h3 + h4, l3 + l4, loc="lower right", frameon=True, facecolor=SURFACE, edgecolor=GRID, fontsize=8.3)
    ax2.set_title("Payoff on Bit-Flip Recovery (3 Corrupt Chunks)", fontsize=11.3, fontweight="bold", color=INK, pad=10)

    fig.suptitle(
        "MRK Trade-off Analysis: Zero-Error Hashing Cost vs Full-File Re-transfer Avoided",
        fontsize=13, fontweight="bold", color=INK, y=0.99,
    )
    fig.subplots_adjust(left=0.06, right=0.94, top=0.86, bottom=0.13, wspace=0.30)
    fig.savefig(out_path, dpi=300, bbox_inches="tight", pad_inches=0.20, facecolor=SURFACE)
    plt.close(fig)


def plot_all(trials_csv, out_dir):
    rows = bench.read_csv(trials_csv)
    series = _aggregate(rows)
    if not series:
        raise bench.BenchError(f"không có lượt hợp lệ trong {trials_csv}")
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    plot_resend_scaling(series, out / "mrk_resend_scaling.png")
    plot_time_scaling(series, out / "mrk_time_scaling.png")
    plot_corrupt_sweep_800m(series, out / "mrk_corrupt_sweep_800m.png")
    plot_tradeoff(series, out / "mrk_tradeoff.png")
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True, help="merged trials.csv")
    parser.add_argument("--out", type=Path, required=True, help="output plots directory")
    args = parser.parse_args(argv)
    return plot_all(args.input, args.out)


if __name__ == "__main__":
    sys.exit(main())
