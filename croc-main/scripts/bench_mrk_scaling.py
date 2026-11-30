#!/usr/bin/env python3
"""Benchmark dải kích thước tăng dần (10 -> 1,000 MiB) cho Merkle Resume (MRK).

Hỗ trợ sharding theo dải kích thước, số chunk hỏng (--corrupt-chunks) và dải lượt
(--trial-start/--trial-end) để chạy song song trên GitHub Actions, sau đó gộp bằng --merge.
"""

import argparse
import datetime
import hashlib
import os
from pathlib import Path
import shutil
import sys
import time

import bench_merkle_resume as mrk_bench
import croc_bench as bench
from bundle_bench_common import sha256, stop_process, transfer_secret

SUITE = "mrk-scaling"
DEFAULT_SIZES = [10, 32, 100, 200, 500, 800, 1000]
DEFAULT_CORRUPT = [0, 3]
CHUNK_SIZE = mrk_bench.CHUNK_SIZE
PROFILE_ORDER = {"base": 0, "upgraded": 1}

TRIAL_FIELDS = [
    "suite", "size_mib", "bytes", "corrupt_chunks", "profile", "trial", "cut", "cut_at",
    "status", "sha256_ok", "present_chunks", "missing_chunks", "requested_chunks",
    "request_rounds", "requested_chunks_total", "needed_bytes", "resume_wire_bytes",
    "wire_overhead_bytes", "full_resend_ratio", "resume_seconds",
    "resume_receiver_cpu_s", "resume_sender_cpu_s", "resume_total_cpu_s",
    "mv_events", "mv_corrupt_chunks", "mv_retransmitted_bytes", "mv_saved_bytes",
    "binary_sha256", "extra_args", "started_at", "error",
]  # fmt: skip

SUMMARY_FIELDS = [
    "suite", "corrupt_chunks", "size_mib", "bytes", "profile",
    "trials_total", "trials_ok", "trials_corrupt",
    "mean_resend_pct", "ci95_resend_pct", "mean_resume_wire_mib", "mean_overhead_kib",
    "mean_resume_s", "ci95_resume_s",
    "mean_recv_cpu_s", "mean_send_cpu_s", "mean_total_cpu_s",
    "median_rounds", "bytes_saved_mib_vs_base", "time_saved_pct_vs_base",
]  # fmt: skip


def phase1_rate_bytes(size_bytes):
    """Giới hạn tốc độ pha 1 đủ chậm ở file nhỏ để cắt chuẩn ở ~cut_at."""
    return int(min(max(size_bytes / 0.8, 4 * bench.MIB), 160 * bench.MIB))


def generate_random_file(path, size_mib):
    """Sinh đúng size_mib MiB byte ngẫu nhiên (entropy cao) và trả về (bytes, sha256)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    target_bytes = size_mib * bench.MIB
    digest = hashlib.sha256()
    remaining = target_bytes
    with path.open("wb") as stream:
        while remaining > 0:
            chunk = os.urandom(min(remaining, bench.MIB))
            stream.write(chunk)
            digest.update(chunk)
            remaining -= len(chunk)
    return target_bytes, digest.hexdigest()


def _wait_after_cut(receiver, sender, *, recv_timeout=10.0, send_timeout=0.5):
    """Chờ receiver đóng file sạch sau khi cắt, dừng sender sớm tránh chờ chết."""
    if not receiver.done.wait(recv_timeout):
        stop_process(receiver.process, group=not bench.WINDOWS)
        receiver.wait(10)
    if not sender.done.wait(send_timeout):
        stop_process(sender.process, group=not bench.WINDOWS)
        sender.wait(10)


def run_mrk_trial(
    run_dir,
    *,
    binary,
    relay_binary,
    source,
    expected_sha256,
    cut,
    cut_at,
    corrupt,
    seed,
    feature_args=(),
    metrics=False,
    timeout=600,
    ready_timeout=120,
):
    """Chạy 1 lượt cắt pha 1 -> tiêm lỗi N chunk -> resume pha 2 không giới hạn tốc độ."""
    run_dir = Path(run_dir).resolve()
    source = Path(source).resolve()
    run_dir.mkdir(parents=True)
    send_dir, receive_dir = run_dir / "send", run_dir / "recv"
    send_dir.mkdir()
    receive_dir.mkdir()
    staged, received = send_dir / source.name, receive_dir / source.name
    size = source.stat().st_size
    total_chunks = (size + CHUNK_SIZE - 1) // CHUNK_SIZE
    result = {"status": "failed", "sha256_ok": False}
    proxy = None
    try:
        bench._link_or_copy(source, staged)
        ports = bench.free_ports(5)
        proxy = mrk_bench.CountingProxy(ports, rate=phase1_rate_bytes(size))
        secret = transfer_secret()

        def common(host, phase):
            args = [
                str(Path(binary).resolve()), "--debug", "--relay", f"{host}:{ports[0]}",
                "--relay6", "", "--no-update-check", "--ignore-stdin",
                "--disable-clipboard", "--yes", *feature_args,
            ]  # fmt: skip
            if metrics:
                args += ["--metrics-out", str((run_dir / f"metrics-{phase}.jsonl").resolve())]
            return args

        with bench.ProcessGroup() as group:
            relay = group.spawn(
                "relay",
                [
                    str(Path(relay_binary).resolve()), "--debug", "relay",
                    "--host", mrk_bench.RELAY_HOST, "--ports", ",".join(map(str, ports)),
                ],  # fmt: skip
                cwd=run_dir,
                env=bench.child_env(run_dir / "config-relay"),
                log_path=run_dir / "relay.log",
            )
            bench.wait_ready(
                "relay mở đủ cổng",
                lambda: all(
                    f"started TCP server on {mrk_bench.RELAY_HOST}:{port}".encode() in relay.output
                    for port in ports
                ),
                [relay],
                ready_timeout,
            )

            def start_sender(phase):
                rooms = relay.output.count(b"room has first peer")
                sender = group.spawn(
                    f"sender-{phase}",
                    [
                        *common(mrk_bench.RELAY_HOST, f"sender-{phase}"),
                        "send", "--no-local", "--transport", "relay", source.name,
                    ],  # fmt: skip
                    cwd=send_dir,
                    env=bench.child_env(run_dir / "config-send", secret),
                    log_path=run_dir / f"sender-{phase}.log",
                )
                bench.wait_ready(
                    "sender chuẩn bị file và vào phòng relay",
                    lambda: relay.output.count(b"room has first peer") > rooms
                    and f"Sending '{source.name}' (".encode() in sender.output,
                    [relay, sender],
                    ready_timeout,
                )
                return sender

            def start_receiver(phase):
                return group.spawn(
                    f"receiver-{phase}",
                    [
                        *common(mrk_bench.PROXY_HOST, f"receiver-{phase}"),
                        "--overwrite", "--out", str(receive_dir),
                    ],  # fmt: skip
                    cwd=receive_dir,
                    env=bench.child_env(run_dir / "config-recv", secret),
                    log_path=run_dir / f"receiver-{phase}.log",
                )

            # Pha 1: truyền tới cut_at rồi cắt kết nối.
            sender = start_sender("first")
            receiver = start_receiver("first")
            bench.wait_ready(
                f"receiver nhận {cut_at:.0%}",
                lambda: proxy.counters()[0] >= cut_at * size,
                [relay, sender, receiver],
                timeout,
            )
            mrk_bench.cut_connection(cut, proxy, receiver, ports)
            _wait_after_cut(receiver, sender)

            if not received.is_file():
                raise bench.BenchError("receiver không giữ lại file dở dang sau khi bị cắt")
            if received.stat().st_size != size:
                raise bench.BenchError(
                    f"file dở dang có {received.stat().st_size} byte, cần {size}"
                )

            present = mrk_bench.present_chunks(received)
            result["present_chunks"] = len(present)
            result["missing_chunks"] = total_chunks - len(present)
            if result["missing_chunks"] == 0:
                raise bench.BenchError("file đã nhận đủ trước khi cắt")
            if corrupt:
                changes = mrk_bench.corrupt_chunks(
                    received, corrupt, seed=seed, candidates=present
                )
                bench.write_json(run_dir / "corruption.json", changes)
            needed_bytes = min(size, (result["missing_chunks"] + corrupt) * CHUNK_SIZE)
            result["needed_bytes"] = needed_bytes

            # Pha 2: bỏ throttle, resume đo chi phí Merkle + sửa chọn lọc.
            sender = start_sender("resume")
            proxy.rate = None
            proxy.reset_counters()
            proxy.block(False)
            receiver = start_receiver("resume")
            code = receiver.wait(timeout)
            resume_wire = proxy.counters()[0]
            result["resume_wire_bytes"] = resume_wire
            result["wire_overhead_bytes"] = resume_wire - needed_bytes
            result["resume_seconds"] = receiver.ended - receiver.started
            result["resume_receiver_cpu_s"] = receiver.cpu_seconds
            rounds = mrk_bench.requested_chunks(receiver.output)
            if rounds:
                result.update(
                    requested_chunks=rounds[0],
                    request_rounds=len(rounds),
                    requested_chunks_total=sum(rounds),
                )
            if code:
                raise bench.BenchError(f"receiver lượt resume thoát với mã {code}")
            if not rounds:
                raise bench.BenchError("receiver không resume (thiếu 'recipient ready')")
            if sender_code := sender.wait(30):
                raise bench.BenchError(f"sender thoát với mã {sender_code}")
            result["resume_sender_cpu_s"] = sender.cpu_seconds
            if receiver.cpu_seconds is not None and sender.cpu_seconds is not None:
                result["resume_total_cpu_s"] = receiver.cpu_seconds + sender.cpu_seconds

        result["full_resend_ratio"] = result["resume_wire_bytes"] / size
        if metrics:
            events = []
            for name in ("receiver-resume", "sender-first", "sender-resume"):
                events += mrk_bench.read_events(run_dir / f"metrics-{name}.jsonl")
            result.update(mrk_bench.merkle_totals(events))
        if not received.is_file():
            raise bench.BenchError("không thấy file nhận sau lượt resume")
        if sha256(received) == expected_sha256:
            result.update(status="ok", sha256_ok=True)
        else:
            result.update(status="corrupt", error="truyền xong nhưng SHA-256 lệch")
    except (bench.BenchError, OSError) as error:
        result["error"] = str(error)
    finally:
        if proxy:
            proxy.close()
        staged.unlink(missing_ok=True)
        received.unlink(missing_ok=True)
    return result


def summarize(rows):
    """Tổng hợp Mean/95%CI và % tiết kiệm theo (corrupt_chunks, size_mib, profile)."""
    groups = {}
    for row in rows:
        key = (int(row["corrupt_chunks"]), int(row["size_mib"]), int(row["bytes"]), row["profile"])
        groups.setdefault(key, []).append(row)

    ordered = sorted(groups, key=lambda k: (k[0], k[1], PROFILE_ORDER.get(k[3], 99), k[3]))
    raw_summary = {}
    summary = []
    for key in ordered:
        corrupt, size_mib, total_bytes, profile = key
        group = groups[key]
        done = [r for r in group if r.get("status") in ("ok", "corrupt")]

        def vals(col, scale=1.0):
            return [
                float(r[col]) * scale
                for r in done
                if r.get(col) not in (None, "")
            ]

        resend_stats = bench.distribution_stats(vals("full_resend_ratio", 100.0))
        wire_mib_stats = bench.distribution_stats(vals("resume_wire_bytes", 1.0 / bench.MIB))
        overhead_kib_stats = bench.distribution_stats(vals("wire_overhead_bytes", 1.0 / 1024.0))
        sec_stats = bench.distribution_stats(vals("resume_seconds"))
        recv_cpu_stats = bench.distribution_stats(vals("resume_receiver_cpu_s"))
        send_cpu_stats = bench.distribution_stats(vals("resume_sender_cpu_s"))
        tot_cpu_stats = bench.distribution_stats(vals("resume_total_cpu_s"))
        rounds_stats = bench.distribution_stats(vals("request_rounds"))

        entry = {
            "suite": SUITE,
            "corrupt_chunks": corrupt,
            "size_mib": size_mib,
            "bytes": total_bytes,
            "profile": profile,
            "trials_total": len(group),
            "trials_ok": sum(r.get("status") == "ok" for r in group),
            "trials_corrupt": sum(r.get("status") == "corrupt" for r in group),
            "mean_resend_pct": resend_stats["mean"],
            "ci95_resend_pct": resend_stats["ci95"],
            "mean_resume_wire_mib": wire_mib_stats["mean"],
            "mean_overhead_kib": overhead_kib_stats["mean"],
            "mean_resume_s": sec_stats["mean"],
            "ci95_resume_s": sec_stats["ci95"],
            "mean_recv_cpu_s": recv_cpu_stats["mean"],
            "mean_send_cpu_s": send_cpu_stats["mean"],
            "mean_total_cpu_s": tot_cpu_stats["mean"],
            "median_rounds": rounds_stats["median"],
            "bytes_saved_mib_vs_base": None,
            "time_saved_pct_vs_base": None,
        }
        raw_summary[(corrupt, size_mib, profile)] = entry
        summary.append(entry)

    for entry in summary:
        if entry["profile"] == "base":
            continue
        base = raw_summary.get((entry["corrupt_chunks"], entry["size_mib"], "base"))
        if base is None:
            continue
        if base["mean_resume_wire_mib"] is not None and entry["mean_resume_wire_mib"] is not None:
            entry["bytes_saved_mib_vs_base"] = (
                base["mean_resume_wire_mib"] - entry["mean_resume_wire_mib"]
            )
        if base["mean_resume_s"] and entry["mean_resume_s"] is not None:
            entry["time_saved_pct_vs_base"] = (
                (base["mean_resume_s"] - entry["mean_resume_s"]) / base["mean_resume_s"] * 100.0
            )
    return summary


def markdown_table(summary):
    def fmt_ci(mean, ci, digits=2):
        if mean is None:
            return ""
        if ci is None:
            return f"{mean:.{digits}f}"
        return f"{mean:.{digits}f} ± {ci:.{digits}f}"

    lines = [
        "| Corrupt | Size (MiB) | Profile | OK | Rounds | Mean Resent ± 95% CI (% File) "
        "| Mean Wire (MiB) | Mean Resume ± 95% CI (s) | Mean Total CPU (s) "
        "| Wire Saved vs Base (MiB) | Time Saved vs Base |",
        "|---:|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for row in summary:
        rounds = "" if row["median_rounds"] is None else f"{row['median_rounds']:.0f}"
        wire = "" if row["mean_resume_wire_mib"] is None else f"{row['mean_resume_wire_mib']:.1f}"
        cpu = "" if row["mean_total_cpu_s"] is None else f"{row['mean_total_cpu_s']:.3f}"
        saved_mib = (
            ""
            if row["bytes_saved_mib_vs_base"] is None
            else f"{row['bytes_saved_mib_vs_base']:+.1f}"
        )
        saved_pct = (
            ""
            if row["time_saved_pct_vs_base"] is None
            else f"{row['time_saved_pct_vs_base']:+.1f}%"
        )
        lines.append(
            f"| {row['corrupt_chunks']} | {row['size_mib']} | {row['profile']} "
            f"| {row['trials_ok']}/{row['trials_total']} | {rounds} "
            f"| {fmt_ci(row['mean_resend_pct'], row['ci95_resend_pct'], 1)} "
            f"| {wire} "
            f"| {fmt_ci(row['mean_resume_s'], row['ci95_resume_s'], 3)} "
            f"| {cpu} | {saved_mib} | {saved_pct} |"
        )
    return "\n".join(lines) + "\n"


def merge_csvs(inputs, out_dir):
    rows = []
    for path in inputs:
        rows.extend(bench.read_csv(path))
    if not rows:
        raise bench.BenchError("không có dữ liệu trial để gộp")

    out = Path(out_dir).resolve()
    out.mkdir(parents=True, exist_ok=True)
    trials_path = out / "trials.csv"
    if trials_path.exists():
        trials_path.unlink()
    log = bench.CsvLog(trials_path, TRIAL_FIELDS)
    for row in rows:
        clean = {}
        for field in TRIAL_FIELDS:
            val = row.get(field, "")
            if val in (None, ""):
                clean[field] = ""
            else:
                try:
                    num = float(val)
                    clean[field] = int(num) if field in (
                        "size_mib", "bytes", "corrupt_chunks", "trial",
                        "present_chunks", "missing_chunks", "requested_chunks",
                        "request_rounds", "requested_chunks_total",
                        "needed_bytes", "resume_wire_bytes", "wire_overhead_bytes",
                        "mv_events", "mv_corrupt_chunks", "mv_retransmitted_bytes", "mv_saved_bytes",
                    ) and num.is_integer() else num
                except ValueError:
                    clean[field] = val
        log.write(clean)
    log.close()

    summary = summarize(rows)
    sum_csv = out / "summary.csv"
    if sum_csv.exists():
        sum_csv.unlink()
    slog = bench.CsvLog(sum_csv, SUMMARY_FIELDS)
    for row in summary:
        slog.write(row)
    slog.close()

    table = markdown_table(summary)
    (out / "summary.md").write_text(table, encoding="utf-8")
    print(table)
    return 0


def parse(argv):
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--base", type=Path, default=bench.DEFAULT_BASE)
    parser.add_argument("--new", type=Path, help="binary croc-upgraded")
    parser.add_argument("--sizes", type=int, nargs="+", default=DEFAULT_SIZES)
    parser.add_argument("--corrupt-chunks", type=int, nargs="+", default=DEFAULT_CORRUPT)
    parser.add_argument("--repeats", type=int, default=20)
    parser.add_argument("--trial-start", type=int, default=1)
    parser.add_argument("--trial-end", type=int, default=None)
    parser.add_argument("--cut", choices=mrk_bench.CUT_METHODS, default="kill")
    parser.add_argument("--cut-at", type=float, default=0.5)
    parser.add_argument("--sched", choices=("static", "dynamic"), default="static")
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--timeout", type=float, default=600)
    parser.add_argument("--merge", type=Path, nargs="+", default=None)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    if args.merge:
        return args
    if not args.new:
        parser.error("cần --new hoặc --merge")
    if args.repeats < 1 or any(s <= 0 for s in args.sizes):
        parser.error("--repeats và --sizes phải > 0")
    if any(c < 0 for c in args.corrupt_chunks):
        parser.error("--corrupt-chunks phải >= 0")
    if not 0 < args.cut_at < 1:
        parser.error("--cut-at phải trong khoảng (0, 1)")
    args.trial_end = args.repeats if args.trial_end is None else min(args.trial_end, args.repeats)
    if args.trial_start < 1 or args.trial_start > args.trial_end:
        parser.error("--trial-start / --trial-end không hợp lệ")
    return args


def _should_retry_cut_edge(error_msg):
    if not error_msg:
        return False
    return any(
        tok in error_msg
        for tok in ("file đã nhận đủ trước khi cắt", "số chunk phải trong khoảng")
    )


def run(args):
    if args.merge:
        return merge_csvs(args.merge, args.out)

    mrk_bench.check_cut_method(args.cut)
    base_info = bench.binary_info(args.base)
    new_info = bench.binary_info(args.new)
    if new_info["sha256"] == base_info["sha256"]:
        raise bench.BenchError("--new giống hệt --base")
    if absent := bench.missing_flags(args.new, [mrk_bench.FEATURE_FLAG, "--sched", "--metrics-out"]):
        raise bench.BenchError(f"binary --new thiếu cờ {', '.join(absent)}")

    profiles = [
        {"name": "base", **base_info, "global": [], "metrics": False},
        {
            "name": "upgraded",
            **new_info,
            "global": [mrk_bench.FEATURE_FLAG, "--sched", args.sched],
            "metrics": True,
        },
    ]
    relay_binary = base_info["path"]

    out = bench.prepare_out_dir(args.out)
    log = bench.CsvLog(out / "trials.csv", TRIAL_FIELDS)
    tmp_data_dir = out / "_tmp_data"
    rows = []
    try:
        for size_mib in args.sizes:
            if shutil.disk_usage(out).free < 2 * size_mib * bench.MIB + 256 * bench.MIB:
                raise bench.BenchError(f"không đủ đĩa trống cho mốc {size_mib} MiB")
            src_path = tmp_data_dir / f"random_{size_mib}MiB.bin"
            total_bytes, digest = generate_random_file(src_path, size_mib)
            try:
                for trial in range(args.trial_start, args.trial_end + 1):
                    for corrupt in args.corrupt_chunks:
                        order = profiles if trial % 2 else profiles[::-1]
                        for profile in order:
                            case = f"s{size_mib:04}m-c{corrupt}-t{trial:02}-{profile['name']}"
                            started_at = datetime.datetime.now().astimezone().isoformat()
                            result = run_mrk_trial(
                                out / "runs" / case,
                                binary=profile["path"],
                                relay_binary=relay_binary,
                                source=src_path,
                                expected_sha256=digest,
                                cut=args.cut,
                                cut_at=args.cut_at,
                                corrupt=corrupt,
                                seed=args.seed * 1000 + trial,
                                feature_args=profile["global"],
                                metrics=profile["metrics"],
                                timeout=args.timeout,
                            )
                            if result["status"] == "failed" and _should_retry_cut_edge(result.get("error")):
                                result = run_mrk_trial(
                                    out / "runs" / f"{case}-r2",
                                    binary=profile["path"],
                                    relay_binary=relay_binary,
                                    source=src_path,
                                    expected_sha256=digest,
                                    cut=args.cut,
                                    cut_at=args.cut_at,
                                    corrupt=corrupt,
                                    seed=args.seed * 1000 + trial,
                                    feature_args=profile["global"],
                                    metrics=profile["metrics"],
                                    timeout=args.timeout,
                                )
                            row = {
                                "suite": SUITE,
                                "size_mib": size_mib,
                                "bytes": total_bytes,
                                "corrupt_chunks": corrupt,
                                "profile": profile["name"],
                                "trial": trial,
                                "cut": args.cut,
                                "cut_at": args.cut_at,
                                "binary_sha256": profile["sha256"],
                                "extra_args": " ".join(profile["global"]),
                                "started_at": started_at,
                                **result,
                            }
                            log.write(row)
                            rows.append(row)
                            print(
                                f"  [{case}] {row['status']} {row.get('resume_seconds') or 0:.3f}s "
                                f"wire={(row.get('full_resend_ratio') or 0):.1%}",
                                flush=True,
                            )
            finally:
                src_path.unlink(missing_ok=True)
    finally:
        log.close()
        shutil.rmtree(tmp_data_dir, ignore_errors=True)
        if rows:
            summary = summarize(rows)
            slog = bench.CsvLog(out / "summary.csv", SUMMARY_FIELDS)
            for r in summary:
                slog.write(r)
            slog.close()
            (out / "summary.md").write_text(markdown_table(summary), encoding="utf-8")

    failed = sum(r["status"] == "failed" for r in rows)
    return 1 if failed else 0


def main(argv=None):
    bench.setup_console()
    args = parse(argv)
    try:
        bench.install_signal_handlers()
        return run(args)
    except bench.BenchError as error:
        print(f"Lỗi: {error}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("Đã ngắt.", file=sys.stderr)
        return 130


if __name__ == "__main__":
    sys.exit(main())
