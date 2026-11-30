#!/usr/bin/env python3
"""Benchmark dải kích thước tăng dần (1 -> 1000 MiB) cho CMP trên WAN (tc netem).

Hỗ trợ sharding theo dải kích thước và dải lượt (--trial-start/--trial-end)
để chạy song song trên GitHub Actions, sau đó gộp bằng --merge.
"""

import argparse
import datetime
import hashlib
import os
from pathlib import Path
import random
import shutil
import sys
import zipfile

import bench_adaptive_compress as cmp_bench
import croc_bench as bench

SUITE = "cmp-scaling"
DEFAULT_SIZES = [1, 10, 32, 100, 200, 500, 800, 1000]
DATASET_CHOICES = ("text", "mixed", "zip")
DATASET_ORDER = {"text": 0, "mixed": 1, "zip": 2}
PROFILE_ORDER = {"base": 0, "upgraded": 1}

TRIAL_FIELDS = (
    bench.TRIAL_FIELDS[:3]
    + ["size_mib", "sched", "netem_rate", "netem_delay"]
    + bench.TRIAL_FIELDS[3:]
)

SUMMARY_FIELDS = [
    "suite", "profile", "dataset", "size_mib", "bytes", "trials_total", "trials_ok",
    "median_seconds", "mean_seconds", "stddev_seconds", "p90_seconds", "p95_seconds", "ci95_seconds",
    "median_mib_per_s", "mean_mib_per_s", "stddev_mib_per_s", "p90_mib_per_s", "p95_mib_per_s", "ci95_mib_per_s",
    "min_mib_per_s", "max_mib_per_s",
    "median_sender_cpu_s",
    "median_receiver_cpu_s", "mean_receiver_cpu_s", "stddev_receiver_cpu_s",
    "p90_receiver_cpu_s", "p95_receiver_cpu_s", "ci95_receiver_cpu_s",
]  # fmt: skip


def generate_text_block(target_bytes, seed=1):
    """Sinh đúng target_bytes byte log có cấu trúc giống gen-datasets.sh."""
    rng = random.Random(seed)
    levels = ("INFO", "INFO", "INFO", "DEBUG", "WARN", "ERROR")
    comps = ("relay", "sender", "receiver", "discovery", "pake", "transfer")
    msgs = (
        "chunk sent",
        "chunk acknowledged",
        "connection established",
        "retrying after timeout",
        "manifest verified",
        "buffer flushed",
    )
    chunks = []
    total = 0
    while total < target_bytes:
        line = (
            f"2026-{rng.randint(1, 12):02d}-{rng.randint(1, 28):02d}T"
            f"{rng.randint(0, 23):02d}:{rng.randint(0, 59):02d}:{rng.randint(0, 59):02d}."
            f"{rng.randint(0, 999):03d}Z {rng.choice(levels)} [{rng.choice(comps)}] "
            f"session={rng.getrandbits(31):08x} peer=10.{rng.randint(0, 255)}."
            f"{rng.randint(0, 255)}.{rng.randint(0, 255)} port={9009 + rng.randint(0, 4)} "
            f"chunk={rng.randint(0, 99999)} bytes={rng.randint(0, 65535)} "
            f'msg="{rng.choice(msgs)}"\n'
        ).encode("ascii")
        chunks.append(line)
        total += len(line)
    return b"".join(chunks)[:target_bytes]


def _write_text_exact(stream, total_bytes, *, seed=1, block_bytes=4 * bench.MIB):
    base_block = generate_text_block(min(total_bytes, block_bytes), seed=seed)
    remaining = total_bytes
    while remaining > 0:
        piece = base_block if remaining >= len(base_block) else base_block[:remaining]
        stream.write(piece)
        remaining -= len(piece)


def generate_dataset_file(out_dir, kind, size_mib):
    """Sinh 1 file kiểm thử đúng kích thước size_mib (MiB) và trả về (path, bytes, sha256)."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    target_bytes = size_mib * bench.MIB
    digest = hashlib.sha256()

    if kind == "text":
        path = out_dir / f"dataset_text_{size_mib}MB.log"
        block = generate_text_block(min(target_bytes, 4 * bench.MIB), seed=1)
        with path.open("wb") as stream:
            remaining = target_bytes
            while remaining > 0:
                piece = block if remaining >= len(block) else block[:remaining]
                stream.write(piece)
                digest.update(piece)
                remaining -= len(piece)
        return path, path.stat().st_size, digest.hexdigest()

    if kind == "mixed":
        path = out_dir / f"dataset_mixed_{size_mib}MB.bin"
        region = 512 * 1024 if size_mib < 32 else 4 * bench.MIB
        text_template = generate_text_block(region, seed=1000)
        regions = target_bytes // region
        with path.open("wb") as stream:
            for idx in range(regions):
                piece = text_template if idx % 2 == 0 else os.urandom(region)
                stream.write(piece)
                digest.update(piece)
            rem = target_bytes - regions * region
            if rem > 0:
                piece = text_template[:rem]
                stream.write(piece)
                digest.update(piece)
        return path, path.stat().st_size, digest.hexdigest()

    if kind == "zip":
        path = out_dir / f"dataset_compressed_{size_mib}MB.zip"
        chunk_unit = 4 * bench.MIB
        with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_STORED) as zf:
            with zf.open("payload.bin", "w", force_zip64=target_bytes >= (2 << 30)) as member:
                remaining = target_bytes
                while remaining > 0:
                    step = min(remaining, chunk_unit)
                    member.write(os.urandom(step))
                    remaining -= step
        with path.open("rb") as stream:
            while block := stream.read(4 * bench.MIB):
                digest.update(block)
        return path, path.stat().st_size, digest.hexdigest()

    raise bench.BenchError(f"loại dataset không hợp lệ: {kind}")


def summarize_scaling(rows):
    """Tổng hợp thống kê theo (dataset, size_mib, profile)."""
    groups = {}
    for row in rows:
        key = (
            row["suite"],
            row["profile"],
            row["dataset"],
            int(row["size_mib"]),
            int(row["bytes"]),
        )
        groups.setdefault(key, []).append(row)

    ordered_keys = sorted(
        groups,
        key=lambda k: (
            DATASET_ORDER.get(k[2], 99),
            k[3],
            PROFILE_ORDER.get(k[1], 99),
            k[1],
        ),
    )

    summary = []
    for key in ordered_keys:
        group = groups[key]
        ok = [row for row in group if row["status"] == "ok"]

        def values(name):
            return [float(row[name]) for row in ok if row.get(name) not in (None, "")]

        sec = bench.distribution_stats(values("seconds"))
        spd = bench.distribution_stats(values("mib_per_s"))
        scpu = bench.distribution_stats(values("sender_cpu_s"))
        rcpu = bench.distribution_stats(values("receiver_cpu_s"))
        summary.append(
            {
                "suite": key[0],
                "profile": key[1],
                "dataset": key[2],
                "size_mib": key[3],
                "bytes": key[4],
                "trials_total": len(group),
                "trials_ok": len(ok),
                "median_seconds": sec["median"],
                "mean_seconds": sec["mean"],
                "stddev_seconds": sec["stddev"],
                "p90_seconds": sec["p90"],
                "p95_seconds": sec["p95"],
                "ci95_seconds": sec["ci95"],
                "median_mib_per_s": spd["median"],
                "mean_mib_per_s": spd["mean"],
                "stddev_mib_per_s": spd["stddev"],
                "p90_mib_per_s": spd["p90"],
                "p95_mib_per_s": spd["p95"],
                "ci95_mib_per_s": spd["ci95"],
                "min_mib_per_s": spd["min"],
                "max_mib_per_s": spd["max"],
                "median_sender_cpu_s": scpu["median"],
                "median_receiver_cpu_s": rcpu["median"],
                "mean_receiver_cpu_s": rcpu["mean"],
                "stddev_receiver_cpu_s": rcpu["stddev"],
                "p90_receiver_cpu_s": rcpu["p90"],
                "p95_receiver_cpu_s": rcpu["p95"],
                "ci95_receiver_cpu_s": rcpu["ci95"],
            }
        )
    return summary


def scaling_markdown_table(summary):
    def num(v, d):
        return "" if v is None else f"{v:.{d}f}"

    lines = [
        "| Dữ liệu | Size (MiB) | Profile | Đạt | P50 (s) | P50 MiB/s | Mean ± 95% CI MiB/s | P50 CPU Recv (s) | Mean ± 95% CI CPU Recv (s) |",
        "|---|---:|---|---:|---:|---:|---:|---:|---:|",
    ]
    for r in summary:
        tp_ci = num(r["mean_mib_per_s"], 1)
        if r["mean_mib_per_s"] is not None and r["ci95_mib_per_s"] is not None:
            tp_ci = f"{r['mean_mib_per_s']:.1f} ± {r['ci95_mib_per_s']:.1f}"
        cpu_ci = num(r["mean_receiver_cpu_s"], 3)
        if r["mean_receiver_cpu_s"] is not None and r["ci95_receiver_cpu_s"] is not None:
            cpu_ci = f"{r['mean_receiver_cpu_s']:.3f} ± {r['ci95_receiver_cpu_s']:.3f}"
        lines.append(
            f"| {r['dataset']} | {r['size_mib']} | {r['profile']} | {r['trials_ok']}/{r['trials_total']} "
            f"| {num(r['median_seconds'], 3)} | {num(r['median_mib_per_s'], 2)} | {tp_ci} "
            f"| {num(r['median_receiver_cpu_s'], 3)} | {cpu_ci} |"
        )
    return "\n".join(lines) + "\n"


def merge_csvs(inputs, out_dir):
    out = bench.prepare_out_dir(out_dir)
    rows = []
    for item in inputs:
        path = Path(item)
        if path.is_dir():
            path = path / "trials.csv"
        if path.is_file():
            rows.extend(bench.read_csv(path))
    if not rows:
        raise bench.BenchError("không tìm thấy dòng dữ liệu nào để gộp")

    rows.sort(
        key=lambda r: (
            DATASET_ORDER.get(r["dataset"], 99),
            int(r["size_mib"]),
            int(r["trial"]),
            PROFILE_ORDER.get(r["profile"], 99),
        )
    )
    log = bench.CsvLog(out / "trials.csv", TRIAL_FIELDS)
    try:
        for row in rows:
            log.write(row)
    finally:
        log.close()

    summary = summarize_scaling(rows)
    slog = bench.CsvLog(out / "summary.csv", SUMMARY_FIELDS)
    try:
        for row in summary:
            slog.write(row)
    finally:
        slog.close()

    table = scaling_markdown_table(summary)
    (out / "summary.md").write_text(table, encoding="utf-8")
    print(table)
    return 0


def parse(argv):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--merge", nargs="+", type=Path, help="gộp nhiều trials.csv hoặc thư mục shard")
    parser.add_argument("--base", type=Path, default=bench.DEFAULT_BASE)
    parser.add_argument("--new", type=Path, help="binary croc-upgraded")
    parser.add_argument("--dataset", choices=DATASET_CHOICES)
    parser.add_argument("--sizes", nargs="+", type=int, default=DEFAULT_SIZES)
    parser.add_argument("--repeats", type=int, default=10)
    parser.add_argument("--trial-start", type=int, default=1)
    parser.add_argument("--trial-end", type=int)
    parser.add_argument("--sched", default="static", choices=("static", "dynamic"))
    parser.add_argument("--netem-rate", default="80mbit")
    parser.add_argument("--netem-delay", default="10ms")
    parser.add_argument("--netem-device", default="lo")
    parser.add_argument("--timeout", type=float, default=600)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    if args.merge:
        return args
    if not args.dataset:
        parser.error("cần --dataset {text,mixed,zip} hoặc --merge")
    if not args.new:
        parser.error("cần --new <croc-upgraded>")
    if any(s <= 0 for s in args.sizes):
        parser.error("--sizes phải > 0")
    if args.trial_end is None:
        args.trial_end = args.repeats
    if args.trial_start < 1 or args.trial_end < args.trial_start:
        parser.error("khoảng --trial-start .. --trial-end không hợp lệ")
    return args


def run(args):
    if args.merge:
        return merge_csvs(args.merge, args.out)

    out = bench.prepare_out_dir(args.out)
    base = bench.binary_info(args.base)
    new_info = bench.binary_info(args.new)
    if new_info["sha256"] == base["sha256"]:
        raise bench.BenchError("--new giống hệt --base")
    new_global = ["--adaptive-compress", "--sched", args.sched]
    if "chunk_compress" not in bench.probe_events(args.new, args.base, new_global):
        raise bench.BenchError("binary --new không phát sự kiện chunk_compress")

    profiles = [
        {"name": "base", **base, "global": []},
        {"name": "upgraded", **new_info, "global": new_global},
    ]

    netem_prefix = ()
    if args.netem_rate:
        netem_prefix = tuple(cmp_bench.check_netem(args.netem_device))

    meta = {
        "suite": SUITE,
        "dataset": args.dataset,
        "sizes_mib": args.sizes,
        "trial_start": args.trial_start,
        "trial_end": args.trial_end,
        "sched": args.sched,
        "netem_rate": args.netem_rate or None,
        "netem_delay": args.netem_delay or None,
        "started_at": datetime.datetime.now().astimezone().isoformat(),
    }
    bench.write_json(out / "meta.json", meta)

    rows = []
    log = bench.CsvLog(out / "trials.csv", TRIAL_FIELDS)
    tmp_data_dir = out / "_tmp_data"
    try:
        for size_mib in args.sizes:
            if shutil.disk_usage(out).free < 2 * size_mib * bench.MIB + 256 * bench.MIB:
                raise bench.BenchError(f"không đủ đĩa trống cho mốc {size_mib} MiB")
            source_path, byte_size, digest = generate_dataset_file(
                tmp_data_dir, args.dataset, size_mib
            )
            print(f"\n=== {args.dataset} {size_mib} MiB ({byte_size} bytes) ===", flush=True)
            try:
                for trial in range(args.trial_start, args.trial_end + 1):
                    for profile in profiles if trial % 2 else profiles[::-1]:
                        case = f"{args.dataset}-{size_mib:04}m-t{trial:02}-{profile['name']}"
                        started_at = datetime.datetime.now().astimezone().isoformat()
                        ports = bench.free_ports(5) if args.netem_rate else None
                        data_ports = ports[1:] if ports else ()
                        with cmp_bench.apply_netem(
                            data_ports,
                            rate=args.netem_rate,
                            delay=args.netem_delay,
                            device=args.netem_device,
                            prefix=netem_prefix,
                        ):
                            result = bench.run_transfer(
                                out / "runs" / case,
                                binary=profile["path"],
                                relay_binary=base["path"],
                                source=source_path,
                                expected_sha256=digest,
                                global_args=profile["global"],
                                timeout=args.timeout,
                                ports=ports,
                            )
                        row = {
                            "suite": SUITE,
                            "profile": profile["name"],
                            "dataset": args.dataset,
                            "size_mib": size_mib,
                            "sched": args.sched if profile["name"] == "upgraded" else "base",
                            "netem_rate": args.netem_rate or "",
                            "netem_delay": args.netem_delay or "",
                            "file": source_path.name,
                            "bytes": byte_size,
                            "trial": trial,
                            "binary_sha256": profile["sha256"],
                            "extra_args": " ".join(profile["global"]),
                            "started_at": started_at,
                            "run_dir": f"runs/{case}",
                            **result,
                        }
                        log.write(row)
                        rows.append(row)
                        if result["status"] == "ok":
                            print(
                                f"{case}: {result['seconds']:.3f}s, "
                                f"{result['mib_per_s']:.2f} MiB/s, "
                                f"recv_cpu={result.get('receiver_cpu_s')}s",
                                flush=True,
                            )
                        else:
                            print(f"{case}: LỖI - {result.get('error')}", file=sys.stderr, flush=True)
            finally:
                # Xóa ngay file nguồn sau khi xong mốc size để tiết kiệm dung lượng đĩa.
                source_path.unlink(missing_ok=True)
    finally:
        log.close()
        shutil.rmtree(tmp_data_dir, ignore_errors=True)
        summary = summarize_scaling(rows)
        slog = bench.CsvLog(out / "summary.csv", SUMMARY_FIELDS)
        for row in summary:
            slog.write(row)
        slog.close()
        table = scaling_markdown_table(summary)
        (out / "summary.md").write_text(table, encoding="utf-8")

    failed = sum(r["status"] != "ok" for r in rows)
    return 1 if failed else 0


def main(argv=None):
    bench.setup_console()
    args = parse(argv)
    bench.install_signal_handlers()
    try:
        return run(args)
    except bench.BenchError as error:
        print(f"Lỗi: {error}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
