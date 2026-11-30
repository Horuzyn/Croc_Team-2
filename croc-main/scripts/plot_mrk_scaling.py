#!/usr/bin/env python3
"""Plot 4 English line charts for MRK Size-Scaling (10 -> 1,000 MiB), synced with CMP & SCH style.

Outputs to --out:
  1. mrk_resend_scaling.png      (2-panel line chart: Mean Wire Resent % for 0 vs 3 Corrupt Chunks)
  2. mrk_time_scaling.png        (2-panel line chart: Mean Resume Time (s) for 0 vs 3 Corrupt Chunks)
  3. mrk_corrupt_sweep_800m.png  (2-panel line chart: 800 MiB Corrupt Sweep {0,1,3,5} Wire % & Time)
  4. mrk_tradeoff.png            (2-panel line chart: Total CPU Cost & Wall/Wire Trade-off vs File Size)
"""

import argparse
from pathlib import Path
import sys

import matplotlib

matplotlib.use("Agg")
from matplotlib import pyplot as plt  # noqa: E402

import croc_bench as bench  # noqa: E402

SURFACE = "#fcfcfb"
INK = "#0b0b0b"
MUTED = "#52514e"
GRID = "#e1e0d9"

COLORS = {
    "base": ("croc-base (v11.6.6)", "#2a78d6", "--", "o"),
    "upgraded": ("croc-upgraded (--merkle-resume)", "#eb6834", "-", "s"),
}
BLUE = "#2a78d6"
CORAL = "#eb6834"
GREEN = "#009e73"

SIZE_TICKS = [10, 32, 100, 200, 500, 800, 1000]
LINEAR_TICKS = [0, 200, 500, 800, 1000]


def _style_axis(ax, *, x_log=False, x_linear=False, ticks=None):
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
    elif x_linear:
        tick_list = ticks or LINEAR_TICKS
        ax.set_xticks(tick_list, [str(t) for t in tick_list], fontsize=8.8)
        ax.set_xlim(-35, 1065)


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
                "cpu_mean": tot_cpu["mean"] or 0.0,
                "cpu_ci": tot_cpu["ci95"] or 0.0,
                "rounds_med": rounds["median"] or 1.0,
            }
        )
    return series


def _lookup_map(pts):
    return {p["size_mib"]: p for p in pts}


def plot_resend_scaling(series, out_path):
    fig, axes = plt.subplots(1, 2, figsize=(14.2, 5.2), facecolor=SURFACE, sharey=True)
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
                marker=marker, markersize=5.6,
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
                    xy=(1000, p["resend_mean"]), xytext=(360, 76),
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

        ax.set_title(subtitle, fontsize=11.3, fontweight="bold", color=INK, loc="left", pad=8)
        ax.set_xlabel("File Size (MiB, log scale)", fontsize=9.5, color=INK)
        ax.set_ylim(0, 185)

    axes[0].set_ylabel("Mean Wire Data Resent (% of File Size)", fontsize=9.8, color=INK)
    handles, labels = axes[0].get_legend_handles_labels()
    fig.legend(
        handles, labels, loc="upper right", bbox_to_anchor=(0.985, 0.96),
        ncol=2, frameon=False, fontsize=9.2,
    )
    fig.suptitle(
        "MRK Size-Scaling (10 → 1,000 MiB): Wire Data Resent After 50% Cut (Mean ± 95% CI)",
        fontsize=12.5, fontweight="bold", color=INK, x=0.015, ha="left", y=0.975,
    )
    fig.text(
        0.015, 0.015,
        "Lines: Mean; shaded band: 95% CI (n = 20, cut @ 50% + --merkle-resume, --sched static).",
        fontsize=8.5, color=MUTED,
    )
    fig.subplots_adjust(left=0.06, right=0.985, top=0.84, bottom=0.14, wspace=0.07)
    fig.savefig(out_path, dpi=300, bbox_inches="tight", pad_inches=0.18, facecolor=SURFACE)
    plt.close(fig)


def plot_time_scaling(series, out_path):
    fig, axes = plt.subplots(1, 2, figsize=(14.2, 5.2), facecolor=SURFACE)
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
                marker=marker, markersize=5.6,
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

        ax.set_title(subtitle, fontsize=11.3, fontweight="bold", color=INK, loc="left", pad=8)
        ax.set_xlabel("File Size (MiB, log scale)", fontsize=9.5, color=INK)

    axes[0].set_ylabel("Mean Resume Time (seconds, lower is better)", fontsize=9.8, color=INK)
    handles, labels = axes[0].get_legend_handles_labels()
    fig.legend(
        handles, labels, loc="upper right", bbox_to_anchor=(0.985, 0.96),
        ncol=2, frameon=False, fontsize=9.2,
    )
    fig.suptitle(
        "MRK Size-Scaling (10 → 1,000 MiB): End-to-End Resume Duration (Mean ± 95% CI)",
        fontsize=12.5, fontweight="bold", color=INK, x=0.015, ha="left", y=0.975,
    )
    fig.text(
        0.015, 0.015,
        "Lines: Mean; shaded band: 95% CI (n = 20, unthrottled loopback resume phase).",
        fontsize=8.5, color=MUTED,
    )
    fig.subplots_adjust(left=0.06, right=0.985, top=0.84, bottom=0.14, wspace=0.14)
    fig.savefig(out_path, dpi=300, bbox_inches="tight", pad_inches=0.18, facecolor=SURFACE)
    plt.close(fig)


def plot_corrupt_sweep_800m(series, out_path):
    """2-panel line chart sweeping corrupt chunk count {0, 1, 3, 5} at 800 MiB."""
    corrupts = sorted({
        c for (c, _), pts in series.items() if any(p["size_mib"] == 800 for p in pts)
    })
    if not corrupts:
        corrupts = sorted({c for (c, _) in series})
        target_size = max(p["size_mib"] for pts in series.values() for p in pts)
    else:
        target_size = 800

    base_pts, upg_pts = [], []
    for c in corrupts:
        b_map = _lookup_map(series.get((c, "base"), []))
        u_map = _lookup_map(series.get((c, "upgraded"), []))
        base_pts.append(b_map.get(target_size))
        upg_pts.append(u_map.get(target_size))

    fig, axes = plt.subplots(1, 2, figsize=(14.2, 5.1), facecolor=SURFACE)
    xs = corrupts

    # Panel 1: Wire Resent % vs Corrupt Chunks (line chart)
    ax = axes[0]
    _style_axis(ax)
    ax.axhline(50.0, color="#94a3b8", linestyle=":", linewidth=1.1, zorder=1)
    for prof, pts_list in (("base", base_pts), ("upgraded", upg_pts)):
        label, color, ls, marker = COLORS[prof]
        valid = [(x, p) for x, p in zip(xs, pts_list) if p is not None]
        if not valid:
            continue
        vx = [v[0] for v in valid]
        vy = [v[1]["resend_mean"] for v in valid]
        lo = [max(0.0, v[1]["resend_mean"] - v[1]["resend_ci"]) for v in valid]
        hi = [v[1]["resend_mean"] + v[1]["resend_ci"] for v in valid]
        ax.fill_between(vx, lo, hi, color=color, alpha=0.14, linewidth=0)
        ax.plot(
            vx, vy, color=color, linestyle=ls,
            linewidth=2.4 if prof == "upgraded" else 2.0,
            marker=marker, markersize=6.2,
            markerfacecolor=color if prof == "upgraded" else SURFACE,
            markeredgewidth=1.5, label=label, zorder=3 if prof == "upgraded" else 2,
        )

    for x, bp, up in zip(xs, base_pts, upg_pts):
        if bp:
            r_b = int(round(bp["rounds_med"]))
            dy = -16 if x == 0 else 12
            ax.annotate(
                f"{bp['resend_mean']:.0f}% ({r_b}r)",
                xy=(x, bp["resend_mean"]), xytext=(0, dy),
                textcoords="offset points", ha="center",
                fontsize=8.3, fontweight="bold", color="#1e40af",
            )
        if up and x > 0:
            r_u = int(round(up["rounds_med"]))
            ax.annotate(
                f"{up['resend_mean']:.0f}% ({r_u}r)",
                xy=(x, up["resend_mean"]), xytext=(0, -17),
                textcoords="offset points", ha="center",
                fontsize=8.3, fontweight="bold", color="#c2410c",
            )

    ax.set_xticks(xs, [f"{c} corrupt" for c in xs], fontsize=9.0)
    ax.set_xlim(min(xs) - 0.35, max(xs) + 0.35)
    ax.set_ylim(0, 182)
    ax.set_title("Wire Data Resent (% of File Size)", fontsize=11.3, fontweight="bold", color=INK, loc="left", pad=8)
    ax.set_xlabel("Corrupted 32 KiB Chunks After 50% Cut", fontsize=9.5, color=INK)
    ax.set_ylabel("Mean Wire Resent (% of File Size)", fontsize=9.5, color=INK)

    # Panel 2: Resume Time vs Corrupt Chunks (line chart)
    ax = axes[1]
    _style_axis(ax)
    all_hi = []
    for prof, pts_list in (("base", base_pts), ("upgraded", upg_pts)):
        label, color, ls, marker = COLORS[prof]
        valid = [(x, p) for x, p in zip(xs, pts_list) if p is not None]
        if not valid:
            continue
        vx = [v[0] for v in valid]
        vy = [v[1]["sec_mean"] for v in valid]
        lo = [max(0.0, v[1]["sec_mean"] - v[1]["sec_ci"]) for v in valid]
        hi = [v[1]["sec_mean"] + v[1]["sec_ci"] for v in valid]
        all_hi.extend(hi)
        ax.fill_between(vx, lo, hi, color=color, alpha=0.14, linewidth=0)
        ax.plot(
            vx, vy, color=color, linestyle=ls,
            linewidth=2.4 if prof == "upgraded" else 2.0,
            marker=marker, markersize=6.2,
            markerfacecolor=color if prof == "upgraded" else SURFACE,
            markeredgewidth=1.5, label=label, zorder=3 if prof == "upgraded" else 2,
        )

    ymax = max(all_hi + [1.0])
    for x, bp, up in zip(xs, base_pts, upg_pts):
        if bp and up and bp["sec_mean"] > 0:
            pct = (up["sec_mean"] - bp["sec_mean"]) / bp["sec_mean"] * 100.0
            y_top = max(bp["sec_mean"], up["sec_mean"])
            ax.annotate(
                f"{pct:+.1f}%",
                xy=(x, y_top), xytext=(0, 12),
                textcoords="offset points", ha="center",
                fontsize=8.4, fontweight="bold",
                color=GREEN if pct < 0 else "#c2410c",
                bbox=dict(
                    boxstyle="round,pad=0.22",
                    fc="#ecfdf5" if pct < 0 else "#fff7ed",
                    ec="#6ee7b7" if pct < 0 else "#fdba74",
                    lw=0.8,
                ),
            )
            y_bot = min(bp["sec_mean"], up["sec_mean"])
            ax.annotate(
                f"{up['sec_mean']:.2f}s" if x > 0 else f"{bp['sec_mean']:.2f}s",
                xy=(x, y_bot), xytext=(0, -16),
                textcoords="offset points", ha="center",
                fontsize=8.0, fontweight="bold", color=MUTED,
            )

    ax.set_xticks(xs, [f"{c} corrupt" for c in xs], fontsize=9.0)
    ax.set_xlim(min(xs) - 0.35, max(xs) + 0.35)
    ax.set_ylim(0, ymax * 1.28)
    ax.set_title("End-to-End Resume Duration (seconds)", fontsize=11.3, fontweight="bold", color=INK, loc="left", pad=8)
    ax.set_xlabel("Corrupted 32 KiB Chunks After 50% Cut", fontsize=9.5, color=INK)
    ax.set_ylabel("Mean Resume Time (seconds)", fontsize=9.5, color=INK)

    handles, labels = axes[0].get_legend_handles_labels()
    fig.legend(
        handles, labels, loc="upper right", bbox_to_anchor=(0.985, 0.96),
        ncol=2, frameon=False, fontsize=9.2,
    )
    fig.suptitle(
        f"MRK Corrupt-Chunk Sweep at {target_size} MiB: Selective Repair vs Full-File Resend",
        fontsize=12.5, fontweight="bold", color=INK, x=0.015, ha="left", y=0.975,
    )
    fig.text(
        0.015, 0.015,
        f"Lines: Mean; shaded band: 95% CI (n = 20 at {target_size} MiB, corrupt chunks ∈ {{0, 1, 3, 5}}).",
        fontsize=8.5, color=MUTED,
    )
    fig.subplots_adjust(left=0.06, right=0.985, top=0.84, bottom=0.14, wspace=0.14)
    fig.savefig(out_path, dpi=300, bbox_inches="tight", pad_inches=0.18, facecolor=SURFACE)
    plt.close(fig)


def plot_tradeoff(series, out_path):
    """2-panel line chart matching CMP/SCH style: Total CPU Cost vs Net Time & Wire Trade-off."""
    b0 = _lookup_map(series.get((0, "base"), []))
    u0 = _lookup_map(series.get((0, "upgraded"), []))
    b3 = _lookup_map(series.get((3, "base"), []))
    u3 = _lookup_map(series.get((3, "upgraded"), []))
    sizes = sorted(set(b0) & set(u0) & set(b3) & set(u3))
    if not sizes:
        sizes = sorted(set(b0) & set(u0))

    fig, (ax_l, ax_r) = plt.subplots(1, 2, figsize=(14.6, 5.3), facecolor=SURFACE)

    # Panel 1: Cost — Mean Total CPU Time (linear size axis, 0 vs 3 corrupt, base vs upgraded)
    _style_axis(ax_l, x_linear=True)
    cpu_vals = []
    specs_l = [
        (0, "base", "0 Corrupt — croc-base", BLUE, "--", "o", 1.8),
        (0, "upgraded", "0 Corrupt — croc-upgraded", BLUE, "-", "s", 2.4),
        (3, "base", "3 Corrupt — croc-base", CORAL, "--", "o", 1.8),
        (3, "upgraded", "3 Corrupt — croc-upgraded", CORAL, "-", "s", 2.4),
    ]
    for corrupt, color in ((0, BLUE), (3, CORAL)):
        bm = b0 if corrupt == 0 else b3
        um = u0 if corrupt == 0 else u3
        if sizes and all(s in bm and s in um for s in sizes):
            yb = [bm[s]["cpu_mean"] for s in sizes]
            yu = [um[s]["cpu_mean"] for s in sizes]
            ax_l.fill_between(sizes, yb, yu, color=color, alpha=0.11, linewidth=0)

    for corrupt, prof, lbl, color, ls, marker, lw in specs_l:
        pts = series.get((corrupt, prof), [])
        if not pts:
            continue
        xs = [p["size_mib"] for p in pts]
        ys = [p["cpu_mean"] for p in pts]
        cpu_vals.extend(ys)
        ax_l.plot(
            xs, ys, color=color, linestyle=ls, linewidth=lw,
            marker=marker, markersize=5.0,
            markerfacecolor=color if prof == "upgraded" else SURFACE,
            markeredgewidth=1.3, label=lbl, zorder=3 if prof == "upgraded" else 2,
        )

    if cpu_vals:
        ax_l.set_ylim(0, max(cpu_vals) * 1.24)
    ax_l.set_title("Cost: Mean Total CPU Time (10 → 1,000 MiB)", fontsize=11.2, fontweight="bold", color=INK, loc="left", pad=8)
    ax_l.set_xlabel("File Size (MiB)", fontsize=9.5, color=INK)
    ax_l.set_ylabel("Mean Total CPU (Sender + Receiver, s)", fontsize=9.5, color=INK)
    ax_l.legend(loc="upper left", ncol=2, fontsize=8.0, frameon=True, facecolor=SURFACE, edgecolor=GRID)

    # Panel 2: Line-graph Trade-off — Wall-Time Cost (0 Corrupt +Δt) vs Payoff (3 Corrupt Time Saved)
    _style_axis(ax_r, x_linear=True)
    cost_t = [max(0.0, u0[s]["sec_mean"] - b0[s]["sec_mean"]) for s in sizes]
    saved_t = [(b3[s]["sec_mean"] - u3[s]["sec_mean"]) if s in b3 and s in u3 else 0.0 for s in sizes]
    wire_saved = [max(0.0, b3[s]["wire_mib"] - u3[s]["wire_mib"]) if s in b3 and s in u3 else 0.0 for s in sizes]
    manifest_oh = [max(0.0, u0[s]["wire_mib"] - b0[s]["wire_mib"]) for s in sizes]

    ax_r.fill_between(sizes, cost_t, saved_t, color=GREEN, alpha=0.10, linewidth=0)
    ax_r.plot(
        sizes, cost_t, color=CORAL, linestyle="--", linewidth=2.1,
        marker="o", markersize=5.4, markerfacecolor=SURFACE, markeredgewidth=1.4,
        label="Cost (0 Corrupt): Extra Resume Time +Δt (s)", zorder=3,
    )
    ax_r.plot(
        sizes, saved_t, color=GREEN, linestyle="-", linewidth=2.5,
        marker="s", markersize=5.6, markerfacecolor=GREEN, markeredgewidth=1.3,
        label="Benefit (3 Corrupt): Resume Time Saved (s)", zorder=4,
    )

    max_y = max(cost_t + saved_t + [0.3])
    min_y = min(cost_t + saved_t + [0.0])
    ax_r.set_ylim(min(0.0, min_y * 1.15), max_y * 1.42)

    for s, ct, st in zip(sizes, cost_t, saved_t):
        if s in (200, 800, 1000):
            dx = -10 if s == 1000 else 0
            dy_ct = 8 if ct >= st else -14
            dy_st = 9 if st > ct else -15
            ax_r.annotate(
                f"+{ct:.2f}s", xy=(s, ct), xytext=(dx, dy_ct),
                textcoords="offset points", ha="center",
                fontsize=8.0, fontweight="bold", color="#c2410c",
            )
            ax_r.annotate(
                f"-{st:.2f}s", xy=(s, st), xytext=(dx, dy_st),
                textcoords="offset points", ha="center",
                fontsize=8.2, fontweight="bold", color="#065f46",
            )

    summary_lines = []
    for s in (800, 1000):
        if s in b3 and s in u3 and s in b0 and s in u0:
            i = sizes.index(s)
            roi_t = saved_t[i] / max(0.001, cost_t[i])
            oh_str = f"{manifest_oh[i]:+.2f}"
            summary_lines.append(
                f"{s}M: {oh_str} MiB / +{cost_t[i]:.2f}s (0c) → saves {wire_saved[i]:.0f} MiB & -{saved_t[i]:.2f}s (3c, ROI {roi_t:.1f}×)"
            )
    if summary_lines:
        ax_r.text(
            0.025, 0.96, "\n".join(summary_lines),
            transform=ax_r.transAxes, va="top", ha="left",
            fontsize=8.1, fontweight="bold", color=INK,
            bbox=dict(boxstyle="round,pad=0.32", fc="#f4f3ef", ec="#d5d4cb", lw=0.9),
        )

    ax_r.legend(
        loc="upper left", bbox_to_anchor=(0.015, 0.80),
        frameon=True, facecolor=SURFACE, edgecolor=GRID, fontsize=8.1,
    )
    ax_r.set_title("Trade-off: Zero-Error Hashing Cost vs Corrupt-Recovery Saving", fontsize=11.2, fontweight="bold", color=INK, loc="left", pad=8)
    ax_r.set_xlabel("File Size (MiB)", fontsize=9.5, color=INK)
    ax_r.set_ylabel("Resume Time Delta (seconds)", fontsize=9.5, color=INK)

    fig.suptitle(
        "MRK Trade-off Analysis: Verification Overhead vs Full-File Re-transfer Avoided (n = 20)",
        fontsize=12.5, fontweight="bold", color=INK, x=0.015, ha="left", y=0.975,
    )
    last_s = sizes[-1] if sizes else 1000
    last_oh = manifest_oh[-1] if manifest_oh else 0.0
    last_ws = wire_saved[-1] if wire_saved else 0.0
    wire_roi = last_ws / max(0.01, last_oh)
    last_pct = (last_oh / last_s * 100.0) if last_s > 0 else 0.0
    fig.text(
        0.015, 0.015,
        f"Note: Wire overhead at {last_s:,} MiB is +{last_oh:.2f} MiB ({last_pct:.2f}% of file) vs {last_ws:.0f} MiB saved on recovery (~{wire_roi:.0f}× wire ROI).",
        fontsize=8.5, color=MUTED,
    )
    fig.subplots_adjust(left=0.055, right=0.985, top=0.84, bottom=0.14, wspace=0.18)
    fig.savefig(out_path, dpi=300, bbox_inches="tight", pad_inches=0.18, facecolor=SURFACE)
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
