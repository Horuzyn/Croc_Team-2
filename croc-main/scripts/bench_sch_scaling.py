#!/usr/bin/env python3
"""Benchmark dải kích thước (1 -> 1000 MiB) cho SCH khi bóp băng thông 1 luồng TCP.

Hỗ trợ sharding theo mức bóp (--rate) và dải kích thước/lượt để chạy song song
trên GitHub Actions Ubuntu (--throttle tc bóp đồng đều croc-base, static, dynamic),
sau đó gộp bằng --merge.
"""

import argparse
import datetime
import os
from pathlib import Path
import shutil
import statistics
import sys

import bench_dynamic_sched as sch_bench
import croc_bench as bench

SUITE = "sch-scaling"
DEFAULT_SIZES = [1, 10, 32, 100, 200, 500, 800, 1000]
RATE_ORDER = {"512k": 0, "32k": 1}
PROFILE_ORDER = {"base": 0, "static": 1, "dynamic": 2}

TRIAL_FIELDS = (
    bench.TRIAL_FIELDS[:2]
    + ["size_mib", "sched", "throttle", "rate", "rate_bytes_per_s"]
    + bench.TRIAL_FIELDS[2:]
    + ["workers", "stolen_chunks", "stream_samples"]
)

SUMMARY_FIELDS = [
    "suite", "rate", "profile", "size_mib", "bytes", "trials_total", "trials_ok",
    "median_seconds", "mean_seconds", "stddev_seconds", "p90_seconds", "p95_seconds", "ci95_seconds",
    "median_mib_per_s", "mean_mib_per_s", "stddev_mib_per_s", "p90_mib_per_s", "p95_mib_per_s", "ci95_mib_per_s",
    "median_sender_cpu_s", "mean_sender_cpu_s", "stddev_sender_cpu_s", "ci95_sender_cpu_s",
    "median_receiver_cpu_s", "mean_receiver_cpu_s", "stddev_receiver_cpu_s", "ci95_receiver_cpu_s",
    "median_stolen_chunks", "mean_stolen_chunks", "vs_static_time_pct", "vs_base_time_pct",
]  # fmt: skip


def generate_random_file(data_dir, size_mib):
    """Sinh file ngẫu nhiên đúng size_mib * MiB byte kèm SHA-256."""
    data_dir = Path(data_dir)
    data_dir.mkdir(parents=True, exist_ok=True)
    target = data_dir / f"sch_random_{size_mib}m.bin"
    total_bytes = size_mib * bench.MIB
    if target.is_file() and target.stat().st_size == total_bytes:
        return target, total_bytes, bench.sha256(target)
    with target.open("wb") as handle:
        rem = total_bytes
        while rem > 0:
            chunk = min(rem, 4 * bench.MIB)
            handle.write(os.urandom(chunk))
            rem -= chunk
    return target, total_bytes, bench.sha256(target)


def _metric_stats(rows, key):
    vals = [float(r[key]) for r in rows if r.get(key) not in (None, "")]
    return bench.distribution_stats(vals)


def summarize_rows(rows):
    """Tổng hợp theo (rate, size_mib, profile) kèm Mean ± 95% CI, P50/P90/P95 và stolen_chunks."""
    grouped = {}
    for row in rows:
        key = (str(row["rate"]), int(row["size_mib"]), row["profile"])
        grouped.setdefault(key, []).append(row)

    summary = []
    for (rate, size_mib, profile), items in sorted(
        grouped.items(),
        key=lambda item: (
            RATE_ORDER.get(item[0][0], 99),
            item[0][1],
            PROFILE_ORDER.get(item[0][2], 99),
        ),
    ):
        ok = [r for r in items if r.get("status") == "ok"]
        sec = _metric_stats(ok, "seconds")
        tp = _metric_stats(ok, "mib_per_s")
        scpu = _metric_stats(ok, "sender_cpu_s")
        rcpu = _metric_stats(ok, "receiver_cpu_s")
        stolen = _metric_stats(ok, "stolen_chunks")
        summary.append(
            {
                "suite": SUITE,
                "rate": rate,
                "profile": profile,
                "size_mib": size_mib,
                "bytes": ok[0]["bytes"] if ok else items[0].get("bytes", ""),
                "trials_total": len(items),
                "trials_ok": len(ok),
                "median_seconds": sec["median"],
                "mean_seconds": sec["mean"],
                "stddev_seconds": sec["stddev"],
                "p90_seconds": sec["p90"],
                "p95_seconds": sec["p95"],
                "ci95_seconds": sec["ci95"],
                "median_mib_per_s": tp["median"],
                "mean_mib_per_s": tp["mean"],
                "stddev_mib_per_s": tp["stddev"],
                "p90_mib_per_s": tp["p90"],
                "p95_mib_per_s": tp["p95"],
                "ci95_mib_per_s": tp["ci95"],
                "median_sender_cpu_s": scpu["median"],
                "mean_sender_cpu_s": scpu["mean"],
                "stddev_sender_cpu_s": scpu["stddev"],
                "ci95_sender_cpu_s": scpu["ci95"],
                "median_receiver_cpu_s": rcpu["median"],
                "mean_receiver_cpu_s": rcpu["mean"],
                "stddev_receiver_cpu_s": rcpu["stddev"],
                "ci95_receiver_cpu_s": rcpu["ci95"],
                "median_stolen_chunks": stolen["median"],
                "mean_stolen_chunks": stolen["mean"],
                "vs_static_time_pct": None,
                "vs_base_time_pct": None,
            }
        )

    static_ref = {
        (r["rate"], r["size_mib"]): r["mean_seconds"]
        for r in summary
        if r["profile"] == "static" and r["mean_seconds"]
    }
    base_ref = {
        (r["rate"], r["size_mib"]): r["mean_seconds"]
        for r in summary
        if r["profile"] == "base" and r["mean_seconds"]
    }
    for row in summary:
        s_ref = static_ref.get((row["rate"], row["size_mib"]))
        if s_ref and row["mean_seconds"] is not None and row["profile"] != "static":
            row["vs_static_time_pct"] = (s_ref - row["mean_seconds"]) / s_ref * 100.0
        b_ref = base_ref.get((row["rate"], row["size_mib"]))
        if b_ref and row["mean_seconds"] is not None and row["profile"] != "base":
            row["vs_base_time_pct"] = (b_ref - row["mean_seconds"]) / b_ref * 100.0
    return summary


def markdown_table(summary):
    def fmt(val, digits=2):
        return "" if val is None else f"{val:.{digits}f}"

    def pm(mean, ci, digits=2):
        if mean is None:
            return ""
        return f"{mean:.{digits}f} ± {ci or 0:.{digits}f}"

    lines = [
        "| Rate | Size (MiB) | Profile | OK | Mean Time ± 95% CI (s) | Mean Throughput ± 95% CI (MiB/s) | Mean Sender CPU (s) | Median Steals | Time Saved vs Static |",
        "|---|---:|---|---:|---:|---:|---:|---:|---:|",
    ]
    for r in summary:
        saved = "" if r["vs_static_time_pct"] is None else f"{r['vs_static_time_pct']:+.1f}%"
        lines.append(
            "| {rate} | {size_mib} | {profile} | {trials_ok}/{trials_total} | {t} | {tp} | {scpu} | {steals} | {saved} |".format(
                t=pm(r["mean_seconds"], r["ci95_seconds"], 3),
                tp=pm(r["mean_mib_per_s"], r["ci95_mib_per_s"], 2),
                scpu=fmt(r["mean_sender_cpu_s"], 3),
                steals=fmt(r["median_stolen_chunks"], 0),
                saved=saved,
                **r,
            )
        )
    return "\n".join(lines) + "\n"


def merge_csvs(inputs, out_dir, stream_inputs=()):
    all_rows = []
    for path in inputs:
        for row in bench.read_csv(path):
            if row.get("suite") == SUITE:
                all_rows.append(row)
    if not all_rows:
        raise bench.BenchError(f"no {SUITE} rows found in {inputs}")

    all_rows.sort(
        key=lambda r: (
            RATE_ORDER.get(str(r["rate"]), 99),
            int(r["size_mib"]),
            int(r["trial"]),
            PROFILE_ORDER.get(r["profile"], 99),
        )
    )
    out = bench.prepare_out_dir(out_dir)
    trials_log = bench.CsvLog(out / "trials.csv", TRIAL_FIELDS)
    for row in all_rows:
        trials_log.write(row)
    trials_log.close()

    summary = summarize_rows(all_rows)
    s_log = bench.CsvLog(out / "summary.csv", SUMMARY_FIELDS)
    for item in summary:
        s_log.write(item)
    s_log.close()
    (out / "summary.md").write_text(markdown_table(summary), encoding="utf-8")

    if stream_inputs:
        all_streams = []
        for sp in stream_inputs:
            all_streams.extend(bench.read_csv(sp))
        if all_streams:
            s_log = bench.CsvLog(out / "streams.csv", sch_bench.STREAM_FIELDS)
            for srow in all_streams:
                s_log.write(srow)
            s_log.close()

    print(markdown_table(summary))
    return 0


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", type=Path, default=bench.DEFAULT_BASE)
    parser.add_argument("--new", type=Path, default=None)
    parser.add_argument("--rate", default="512k", help="bottleneck rate (e.g. 512k, 32k)")
    parser.add_argument("--throttle", default="tc", choices=("tc", "flag"))
    parser.add_argument("--sizes", type=int, nargs="+", default=DEFAULT_SIZES)
    parser.add_argument("--repeats", type=int, default=20)
    parser.add_argument("--trial-start", type=int, default=1)
    parser.add_argument("--trial-end", type=int, default=None)
    parser.add_argument("--capture-streams-size", type=int, default=0, help="chạy thêm 1 lượt telemetry stream_stat tại mốc MiB này")
    parser.add_argument("--merge", type=Path, nargs="+", default=None)
    parser.add_argument("--merge-streams", type=Path, nargs="*", default=())
    parser.add_argument("--timeout", type=float, default=600)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    if args.merge:
        return args
    if not args.new:
        parser.error("cần --new <croc-upgraded> hoặc --merge")
    if args.trial_end is None:
        args.trial_end = args.repeats
    if args.trial_start < 1 or args.trial_end < args.trial_start:
        parser.error("khoảng --trial-start .. --trial-end không hợp lệ")
    return args


def _run_one(profile, *, base, source_path, digest, rate, rate_bytes, throttle, run_dir, timeout, with_metrics=False):
    ports = bench.free_ports(5)
    global_args = list(profile["global"])
    sender_args = []
    if throttle == "flag" and profile["name"] != "base":
        sender_args += ["--debug-throttle-worker", f"{sch_bench.THROTTLED_WORKER}:{rate}"]
    metrics_path = (run_dir / "metrics.jsonl") if with_metrics else None
    if metrics_path is not None:
        sender_args += ["--metrics-out", str(metrics_path)]

    def invoke():
        return bench.run_transfer(
            run_dir,
            binary=profile["path"],
            relay_binary=base["path"],
            source=source_path,
            expected_sha256=digest,
            global_args=global_args,
            sender_global_args=sender_args,
            timeout=timeout,
            ports=ports,
        )

    if throttle == "tc":
        with sch_bench.tc_throttle(ports[1], rate_bytes):
            res = invoke()
    else:
        res = invoke()
    return res, metrics_path


def run(args):
    if args.merge:
        return merge_csvs(args.merge, args.out, stream_inputs=args.merge_streams)

    if args.throttle == "tc":
        sch_bench.check_tc()

    rate = args.rate
    rate_bytes = sch_bench.parse_rate(rate)
    out = bench.prepare_out_dir(args.out)
    base = bench.binary_info(args.base)
    new_info = bench.binary_info(args.new)
    if new_info["sha256"] == base["sha256"]:
        raise bench.BenchError("--new giống hệt --base")

    needed = ["--sched", "--metrics-out"]
    if args.throttle == "flag":
        needed.append("--debug-throttle-worker")
    if absent := bench.missing_flags(args.new, needed):
        raise bench.BenchError(f"binary --new thiếu cờ {', '.join(absent)}")

    profiles = [
        {"name": "base", **base, "global": []},
        {"name": "static", **new_info, "global": ["--sched", "static"]},
        {"name": "dynamic", **new_info, "global": ["--sched", "dynamic"]},
    ]

    bench.write_json(
        out / "meta.json",
        {
            "suite": SUITE,
            "rate": rate,
            "rate_bytes_per_s": rate_bytes,
            "throttle": args.throttle,
            "sizes_mib": args.sizes,
            "trial_start": args.trial_start,
            "trial_end": args.trial_end,
            "started_at": datetime.datetime.now().astimezone().isoformat(),
        },
    )

    log = bench.CsvLog(out / "trials.csv", TRIAL_FIELDS)
    stream_log = bench.CsvLog(out / "streams.csv", sch_bench.STREAM_FIELDS)
    tmp_data_dir = out / "_tmp_data"
    rows = []
    try:
        for size_mib in args.sizes:
            if shutil.disk_usage(out).free < 2 * size_mib * bench.MIB + 256 * bench.MIB:
                raise bench.BenchError(f"không đủ đĩa trống cho mốc {size_mib} MiB")
            source_path, byte_size, digest = generate_random_file(tmp_data_dir, size_mib)
            print(f"\n=== sch-scaling rate={rate} size={size_mib} MiB ({byte_size} bytes) ===", flush=True)
            try:
                for trial in range(args.trial_start, args.trial_end + 1):
                    order = profiles if trial % 2 else profiles[::-1]
                    for profile in order:
                        case = f"r{rate}-{size_mib:04}m-t{trial:02}-{profile['name']}"
                        started_at = datetime.datetime.now().astimezone().isoformat()
                        result, _ = _run_one(
                            profile,
                            base=base,
                            source_path=source_path,
                            digest=digest,
                            rate=rate,
                            rate_bytes=rate_bytes,
                            throttle=args.throttle,
                            run_dir=out / "runs" / case,
                            timeout=args.timeout,
                            with_metrics=False,
                        )
                        row = {
                            "suite": SUITE,
                            "profile": profile["name"],
                            "size_mib": size_mib,
                            "sched": "base" if profile["name"] == "base" else profile["name"],
                            "throttle": args.throttle,
                            "rate": rate,
                            "rate_bytes_per_s": rate_bytes,
                            "file": source_path.name,
                            "bytes": byte_size,
                            "trial": trial,
                            **result,
                            "workers": None,
                            "stolen_chunks": None,
                            "stream_samples": None,
                            "binary_sha256": profile["sha256"],
                            "extra_args": " ".join(profile["global"]),
                            "started_at": started_at,
                        }
                        log.write(row)
                        rows.append(row)
                        shutil.rmtree(out / "runs" / case, ignore_errors=True)
                        print(f"  [{case}] {row['status']} {row.get('seconds') or 0:.3f}s", flush=True)

                if args.capture_streams_size and size_mib == args.capture_streams_size:
                    for profile in (profiles[1], profiles[2]):
                        case = f"streams-r{rate}-{size_mib:04}m-{profile['name']}"
                        res, mpath = _run_one(
                            profile,
                            base=base,
                            source_path=source_path,
                            digest=digest,
                            rate=rate,
                            rate_bytes=rate_bytes,
                            throttle=args.throttle,
                            run_dir=out / "runs" / case,
                            timeout=args.timeout,
                            with_metrics=True,
                        )
                        if res["status"] == "ok" and mpath and mpath.is_file():
                            events = sch_bench.read_stream_events(mpath)
                            for srow in sch_bench.stream_rows(
                                events, profile=profile["name"], rate=rate, trial=1
                            ):
                                stream_log.write(srow)
                        shutil.rmtree(out / "runs" / case, ignore_errors=True)
            finally:
                shutil.rmtree(tmp_data_dir, ignore_errors=True)
    finally:
        log.close()
        stream_log.close()
        shutil.rmtree(tmp_data_dir, ignore_errors=True)

    summary = summarize_rows(rows)
    s_log = bench.CsvLog(out / "summary.csv", SUMMARY_FIELDS)
    for item in summary:
        s_log.write(item)
    s_log.close()
    (out / "summary.md").write_text(markdown_table(summary), encoding="utf-8")
    return 0


def main(argv=None):
    bench.setup_console()
    args = parse_args(argv)
    try:
        return run(args)
    except bench.BenchError as err:
        print(f"Lỗi: {err}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
