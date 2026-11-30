"""Kiểm tra bộ đo INT-03. Các test truyền file cần bin/croc-base(.exe).

python -m unittest discover -s croc-main/scripts -p test_croc_bench.py -v
"""

import hashlib
import json
import os
from pathlib import Path
import socket
import sys
import tempfile
import unittest
from unittest import mock

import zipfile

import bench_adaptive_compress
import bench_cmp_scaling
import bench_dynamic_sched
import bench_merkle_resume
import bench_mrk_scaling
import bench_sch_scaling
import croc_bench as bench
import plot_cmp_scaling
import plot_mrk_scaling
import plot_results
import plot_sch_scaling


def row(status, speed="", dataset="text", profile="base"):
    return {
        "suite": "adaptive-compress", "profile": profile, "dataset": dataset,
        "file": "f", "bytes": "10", "status": status, "mib_per_s": speed,
        "seconds": speed,
    }  # fmt: skip


class SummaryTest(unittest.TestCase):
    def test_failed_trials_are_excluded(self):
        rows = [row("ok", "10"), row("failed", "999"), row("ok", "30"), row("ok", "11")]
        (entry,) = bench.summarize(rows)
        self.assertEqual((entry["trials_ok"], entry["trials_total"]), (3, 4))
        self.assertEqual(entry["median_mib_per_s"], 11)
        self.assertEqual(entry["max_mib_per_s"], 30)

    def test_group_without_success_has_no_numbers(self):
        (entry,) = bench.summarize([row("failed")])
        self.assertIsNone(entry["median_mib_per_s"])
        self.assertIsNone(entry["p90_mib_per_s"])
        self.assertIsNone(entry["ci95_mib_per_s"])
        self.assertIn("| 0/1 |", bench.markdown_table([entry]))

    def test_distribution_stats_and_percentiles(self):
        vals = [float(i) for i in range(1, 21)]  # 1..20 (n=20)
        stats = bench.distribution_stats(vals)
        self.assertAlmostEqual(stats["median"], 10.5)
        self.assertAlmostEqual(stats["mean"], 10.5)
        self.assertAlmostEqual(stats["p90"], 18.1)
        self.assertAlmostEqual(stats["p95"], 19.05)
        self.assertIsNotNone(stats["stddev"])
        self.assertIsNotNone(stats["ci95"])
        self.assertGreater(stats["ci95"], 0)
        table = bench.markdown_table(
            bench.summarize([row("ok", str(v)) for v in vals])
        )
        self.assertIn("Mean ± 95% CI", table)
        self.assertIn("±", table)

    def test_netem_commands_shape(self):
        setup, cleanup = bench_adaptive_compress.tc_netem_commands(
            [9010, 9011, 9012, 9013], rate="80mbit", delay="10ms", device="lo"
        )
        self.assertIn("80mbit", setup[1])
        self.assertIn("10ms", setup[1])
        self.assertEqual(len(setup), 6)  # prio + netem + 4 dport filters
        self.assertEqual(cleanup, ["tc", "qdisc", "del", "dev", "lo", "root"])


class ScalingTest(unittest.TestCase):
    def test_generate_datasets_exact_sizes(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            t_path, t_size, t_sha = bench_cmp_scaling.generate_dataset_file(root, "text", 1)
            self.assertEqual(t_size, 1 << 20)
            self.assertEqual(len(t_sha), 64)
            self.assertTrue(t_path.is_file())

            m_path, m_size, _ = bench_cmp_scaling.generate_dataset_file(root, "mixed", 1)
            self.assertEqual(m_size, 1 << 20)
            self.assertTrue(m_path.is_file())

            z_path, z_size, _ = bench_cmp_scaling.generate_dataset_file(root, "zip", 1)
            self.assertGreater(z_size, 1 << 20)
            with zipfile.ZipFile(z_path, "r") as zf:
                info = zf.getinfo("payload.bin")
                self.assertEqual(info.file_size, 1 << 20)
                self.assertEqual(info.compress_type, zipfile.ZIP_STORED)

    def test_merge_and_plot_four_charts(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            shard1, shard2 = root / "s1", root / "s2"
            shard1.mkdir()
            shard2.mkdir()
            sizes = [1, 10, 32, 100, 200, 500, 800, 1000]
            for shard, ds_list in ((shard1, ["text", "mixed"]), (shard2, ["zip"])):
                log = bench.CsvLog(shard / "trials.csv", bench_cmp_scaling.TRIAL_FIELDS)
                for ds in ds_list:
                    for size in sizes:
                        for trial in (1, 2, 3):
                            for prof, tp_base, cpu_mult in (
                                ("base", 10.0, 0.009),
                                ("upgraded", 12.2 if ds == "text" else 10.8, 0.008),
                            ):
                                log.write(
                                    {
                                        "suite": "cmp-scaling",
                                        "profile": prof,
                                        "dataset": ds,
                                        "size_mib": size,
                                        "sched": "static" if prof == "upgraded" else "base",
                                        "netem_rate": "80mbit",
                                        "netem_delay": "10ms",
                                        "file": f"{ds}.bin",
                                        "bytes": size * bench.MIB,
                                        "trial": trial,
                                        "status": "ok",
                                        "seconds": size / tp_base,
                                        "mib_per_s": tp_base + trial * 0.1,
                                        "sha256_ok": True,
                                        "sender_ready_seconds": 0.06,
                                        "sender_cpu_s": size * 0.003,
                                        "receiver_cpu_s": size * cpu_mult + trial * 0.01,
                                        "receiver_cpu_pct": 10.0,
                                        "cpu_method": "procfs",
                                        "binary_sha256": "0",
                                        "extra_args": "",
                                        "started_at": "2026-11-30T00:00:00Z",
                                        "run_dir": "runs/x",
                                        "error": "",
                                    }
                                )
                log.close()

            merged = root / "merged"
            rc = bench_cmp_scaling.merge_csvs([shard1, shard2], merged)
            self.assertEqual(rc, 0)
            self.assertTrue((merged / "summary.csv").is_file())
            summary_rows = bench.read_csv(merged / "summary.csv")
            self.assertEqual(len(summary_rows), len(sizes) * 3 * 2)

            try:
                import matplotlib  # noqa: F401
            except ImportError:
                return
            outputs = plot_cmp_scaling.generate_all_charts(merged / "trials.csv", root / "plots")
            self.assertEqual(len(outputs), 5)
            for png in outputs:
                self.assertTrue(png.is_file())
                self.assertGreater(png.stat().st_size, 5000)


class CorruptTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.file = Path(temporary.name) / "partial file.bin"
        self.data = os.urandom(10 * 1024 + 5)
        self.file.write_bytes(self.data)

    def test_changes_one_byte_in_each_of_n_chunks(self):
        changes = bench_merkle_resume.corrupt_chunks(self.file, 11, chunk_size=1024, seed=7)
        after = self.file.read_bytes()
        different = [i for i, (a, b) in enumerate(zip(self.data, after)) if a != b]
        self.assertEqual(len(after), len(self.data))
        self.assertEqual(different, [change["offset"] for change in changes])
        self.assertEqual([offset // 1024 for offset in different], list(range(11)))

    def test_refuses_too_many_chunks_and_source_data(self):
        with self.assertRaises(bench.BenchError):
            bench_merkle_resume.corrupt_chunks(self.file, 12, chunk_size=1024)
        (self.file.parent / "SHA256SUMS.txt").write_text(f"{'0' * 64} *{self.file.name}\n")
        with self.assertRaises(bench.BenchError):
            bench_merkle_resume.corrupt_chunks(self.file, 1)
        self.assertEqual(self.file.read_bytes(), self.data)

    def test_only_received_chunks_are_candidates(self):
        # Giống file dở dang của croc: chunk chưa nhận là toàn byte 0.
        data = bytearray(self.data)
        data[2048:5120] = bytes(3072)  # chunk 2, 3, 4
        data[10240:] = bytes(len(data) - 10240)  # chunk cuối (5 byte)
        self.file.write_bytes(data)
        present = bench_merkle_resume.present_chunks(self.file, chunk_size=1024)
        self.assertEqual(present, [0, 1, 5, 6, 7, 8, 9])
        changes = bench_merkle_resume.corrupt_chunks(
            self.file, 7, chunk_size=1024, seed=3, candidates=present
        )
        self.assertEqual([change["chunk"] for change in changes], present)
        with self.assertRaises(bench.BenchError):
            bench_merkle_resume.corrupt_chunks(
                self.file, 8, chunk_size=1024, candidates=present
            )


class ResumeHelpersTest(unittest.TestCase):
    def test_request_rounds_from_debug_log(self):
        log = (
            b"[debug] croc.go:3448: sending recipient ready with 131 chunks\r\n"
            b" 100% |####|\r[debug] croc.go:3448: sending recipient ready with 256 chunks\n"
        )
        self.assertEqual(bench_merkle_resume.requested_chunks(log), [131, 256])
        self.assertEqual(bench_merkle_resume.requested_chunks(b"No files transferred."), [])

    def test_merkle_totals(self):
        events = [
            {"event": "chunk_compress"},
            {"event": "merkle_verify", "corrupt_chunks": 2, "retransmitted_bytes": 65536,
             "saved_bytes": 100},
            {"event": "merkle_verify", "corrupt_chunks": 1, "retransmitted_bytes": 32768,
             "saved_bytes": 50},
        ]  # fmt: skip
        self.assertEqual(
            bench_merkle_resume.merkle_totals(events),
            {"mv_events": 2, "mv_corrupt_chunks": 3,
             "mv_retransmitted_bytes": 98304, "mv_saved_bytes": 150},
        )  # fmt: skip
        self.assertEqual(
            bench_merkle_resume.merkle_totals([])["mv_retransmitted_bytes"], None
        )

    def test_ss_command_targets_only_receiver_sockets(self):
        self.assertEqual(
            bench_merkle_resume.ss_kill_command([9009, 9010]),
            ["ss", "-K", "-t", "(", "dst", "127.0.0.2:9009", "or",
             "dst", "127.0.0.2:9010", ")"],
        )  # fmt: skip

    @unittest.skipIf(sys.platform.startswith("linux"), "chỉ kiểm tra OS không có ss -K")
    def test_ss_cut_refused_outside_linux(self):
        with self.assertRaises(bench.BenchError):
            bench_merkle_resume.check_cut_method("ss")

    def test_without_binaries_or_data_only_writes_status(self):
        with tempfile.TemporaryDirectory() as work:
            work = Path(work)
            code = bench_merkle_resume.main(
                ["--base", str(work / "khong-co"), "--data-dir", str(work),
                 "--out", str(work / "out")]
            )  # fmt: skip
            self.assertEqual(code, 0)
            status = json.loads((work / "out" / "status.json").read_text("utf-8"))
            self.assertEqual(status["status"], "pending")
            self.assertEqual(len(status["missing"]), 2)


class ProxyTest(unittest.TestCase):
    def setUp(self):
        self.server = socket.socket()
        self.server.bind((bench_merkle_resume.RELAY_HOST, 0))
        self.server.listen()
        self.addCleanup(self.server.close)
        self.port = self.server.getsockname()[1]
        self.proxy = bench_merkle_resume.CountingProxy([self.port])
        self.addCleanup(self.proxy.close)

    def connect(self):
        client = socket.create_connection((bench_merkle_resume.PROXY_HOST, self.port), 5)
        self.addCleanup(client.close)
        upstream, _ = self.server.accept()
        self.addCleanup(upstream.close)
        upstream.settimeout(5)
        return client, upstream

    def recv_exactly(self, sock, size):
        data = b""
        while len(data) < size and (block := sock.recv(size - len(data))):
            data += block
        return data

    def test_forwards_and_counts_each_direction(self):
        client, upstream = self.connect()
        payload = os.urandom(300_000)
        upstream.sendall(payload)
        self.assertEqual(self.recv_exactly(client, len(payload)), payload)
        client.sendall(b"ack")
        self.assertEqual(self.recv_exactly(upstream, 3), b"ack")
        self.assertEqual(self.proxy.counters(), (len(payload), 3))
        self.proxy.reset_counters()
        self.assertEqual(self.proxy.counters(), (0, 0))

    def assert_dropped(self, sock):
        # Đầu bị cắt thấy RST (lỗi) hoặc EOF, tùy OS; không được treo hay nhận dữ liệu.
        sock.settimeout(5)
        try:
            self.assertEqual(sock.recv(1), b"")
        except (ConnectionResetError, ConnectionAbortedError):
            pass

    def test_cut_drops_connections_and_blocks_new_ones(self):
        client, upstream = self.connect()
        self.proxy.cut()
        self.assert_dropped(client)
        self.assert_dropped(upstream)
        late = socket.create_connection((bench_merkle_resume.PROXY_HOST, self.port), 5)
        self.addCleanup(late.close)
        self.assert_dropped(late)
        self.assertEqual(self.proxy.active(), 0)


class ProbeTest(unittest.TestCase):
    def probe(self, lines, status="ok"):
        def run_transfer(run_dir, *, global_args, **kwargs):
            if lines is not None:
                Path(global_args[-1]).write_text(lines, encoding="utf-8")
            return {"status": status, "error": "hỏng"}

        with (
            mock.patch.object(bench, "run_transfer", run_transfer),
            mock.patch.object(bench, "sha256", lambda path: "0"),
        ):
            return bench.probe_events("new", "relay", ["--adaptive-compress"])

    def test_flag_without_behaviour_emits_nothing(self):
        self.assertEqual(self.probe(""), set())
        self.assertEqual(self.probe(None), set())

    def test_collects_event_names(self):
        lines = '{"event":"chunk_compress"}\n{"event":"stream_stat"}\n'
        self.assertEqual(self.probe(lines), {"chunk_compress", "stream_stat"})

    def test_failed_probe_and_bad_line_are_errors(self):
        for lines, status in (("", "failed"), ("not json\n", "ok")):
            with self.assertRaises(bench.BenchError):
                self.probe(lines, status)


@unittest.skipUnless(bench.DEFAULT_BASE.is_file(), "chưa build croc-base")
class TransferTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        # Đường dẫn có khoảng trắng ở cả nguồn lẫn nơi chạy.
        self.root = Path(temporary.name) / "thư mục có khoảng trắng"
        self.root.mkdir()
        self.source = self.root / "du lieu.bin"
        self.source.write_bytes(os.urandom(1 << 20))
        self.digest = hashlib.sha256(self.source.read_bytes()).hexdigest()
        self.spawned = []
        original = bench.ProcessGroup.spawn

        def spawn(group, name, args, **kwargs):
            child = original(group, name, args, **kwargs)
            self.spawned.append(child)
            return child

        patcher = mock.patch.object(bench.ProcessGroup, "spawn", spawn)
        patcher.start()
        self.addCleanup(patcher.stop)

    def transfer(self, **overrides):
        options = {
            "binary": bench.DEFAULT_BASE,
            "relay_binary": bench.DEFAULT_BASE,
            "source": self.source,
            "expected_sha256": self.digest,
            "timeout": 60,
        }
        return bench.run_transfer(self.root / "run", **{**options, **overrides})

    def assert_cleaned(self):
        self.assertTrue(self.spawned)
        for child in self.spawned:
            self.assertIsNotNone(child.process.poll(), f"{child.name} còn chạy")
        self.assertFalse((self.root / "run" / "send" / self.source.name).exists())
        self.assertFalse((self.root / "run" / "recv" / self.source.name).exists())
        self.assertTrue(self.source.is_file())

    def test_success(self):
        result = self.transfer()
        self.assertEqual(result["status"], "ok", result.get("error"))
        self.assertTrue(result["sha256_ok"])
        self.assertAlmostEqual(result["mib_per_s"] * result["seconds"], 1.0)
        self.assert_cleaned()

    def test_checksum_mismatch_is_failed(self):
        result = self.transfer(expected_sha256="0" * 64)
        self.assertEqual(result["status"], "failed")
        self.assertIn("SHA-256", result["error"])
        self.assertNotIn("mib_per_s", result)
        self.assert_cleaned()

    def test_receiver_failure_stops_everything(self):
        result = self.transfer(receive_args=["--khong-co-co-nay"])
        self.assertEqual(result["status"], "failed")
        self.assertIn("receiver", result["error"])
        self.assert_cleaned()

    def test_timeout_stops_everything(self):
        result = self.transfer(timeout=0.01)
        self.assertEqual(result["status"], "failed")
        self.assertIn("quá thời gian", result["error"])
        self.assert_cleaned()

    def test_interrupt_stops_everything(self):
        original = bench.Child.wait

        def wait(child, timeout):
            if child.name == "receiver":
                raise KeyboardInterrupt
            return original(child, timeout)

        with mock.patch.object(bench.Child, "wait", wait):
            with self.assertRaises(KeyboardInterrupt):
                self.transfer()
        self.assert_cleaned()

    def test_cut_corrupt_and_resume(self):
        # croc-base chỉ xin lại chunk thiếu; chunk bị lật byte làm hash cả file
        # sai nên nó xin lại toàn bộ file ở vòng thứ hai.
        self.source.write_bytes(os.urandom(2 << 20))
        result = bench_merkle_resume.run_resume_trial(
            self.root / "run",
            binary=bench.DEFAULT_BASE,
            relay_binary=bench.DEFAULT_BASE,
            source=self.source,
            expected_sha256=hashlib.sha256(self.source.read_bytes()).hexdigest(),
            cut="reset",
            cut_at=0.5,
            corrupt=1,
            seed=1,
            rate=1 << 20,
            timeout=60,
        )
        self.assertEqual(result["status"], "ok", result.get("error"))
        total = (2 << 20) // bench_merkle_resume.CHUNK_SIZE
        self.assertEqual(result["present_chunks"] + result["missing_chunks"], total)
        self.assertEqual(result["requested_chunks"], result["missing_chunks"])
        self.assertEqual(result["request_rounds"], 2)
        self.assertGreater(result["resume_wire_bytes"], 2 << 20)
        self.assert_cleaned()


def sched_row(profile, rate, seconds, stolen="", status="ok"):
    return {
        "suite": "dynamic-sched", "profile": profile, "rate": rate, "dataset": "random",
        "file": "f", "bytes": "1048576", "status": status, "seconds": seconds,
        "mib_per_s": str(1 / float(seconds)), "stolen_chunks": stolen,
    }  # fmt: skip


class DynamicSchedTest(unittest.TestCase):
    def test_rate_uses_croc_syntax(self):
        self.assertEqual(bench_dynamic_sched.parse_rate("512k"), 512 * 1024)
        self.assertEqual(bench_dynamic_sched.parse_rate("2M"), 2 << 20)
        self.assertEqual(bench_dynamic_sched.parse_rate("1000"), 1000)
        for bad in ("", "k", "0k", "-5k", "1.5m", "5x"):
            with self.assertRaises(ValueError, msg=bad):
                bench_dynamic_sched.parse_rate(bad)

    def test_stream_stats_and_totals(self):
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / "m.jsonl"
            self.assertEqual(bench_dynamic_sched.read_stream_stats(path), [])
            records = [
                {"ts": "2026-11-28T15:00:00.000000Z", "event": "stream_stat", "worker_id": 0,
                 "local_port": 1, "throughput_bps": 5.0, "inflight": 1, "stolen_chunks": 0},
                {"ts": "2026-11-28T15:00:00.250000Z", "event": "stream_stat", "worker_id": 1,
                 "local_port": 2, "throughput_bps": 9.0, "inflight": 0, "stolen_chunks": 3},
                {"ts": "2026-11-28T15:00:00.500000Z", "event": "chunk_compress"},
                {"ts": "2026-11-28T15:00:00.500000Z", "event": "stream_stat", "worker_id": 1,
                 "local_port": 2, "throughput_bps": 9.0, "inflight": 0, "stolen_chunks": 2},
            ]  # fmt: skip
            path.write_text("\n".join(map(json.dumps, records)) + "\n", encoding="utf-8")
            events = bench_dynamic_sched.read_stream_stats(path)
            path.write_text("{hỏng\n", encoding="utf-8")
            with self.assertRaises(bench.BenchError):
                bench_dynamic_sched.read_stream_stats(path)
        self.assertEqual(len(events), 3)
        # Bộ đếm cộng dồn: lấy giá trị lớn nhất của từng worker.
        self.assertEqual(
            bench_dynamic_sched.stream_totals(events),
            {"workers": 2, "stolen_chunks": 3, "stream_samples": 3},
        )
        self.assertIsNone(bench_dynamic_sched.stream_totals([])["stolen_chunks"])
        rows = bench_dynamic_sched.stream_rows(events, profile="dynamic", rate="32k", trial=1)
        self.assertEqual([r["t_seconds"] for r in rows], [0, 0.25, 0.5])
        self.assertEqual(rows[1]["worker_id"], 1)

    def test_throttle_only_on_upgraded_sender(self):
        base = {"name": "base", "global": [], "metrics": False}
        dynamic = {"name": "dynamic", "global": ["--sched", "dynamic"], "metrics": True}
        cases = bench_dynamic_sched.plan_cases([base, dynamic], ["512k", "32k"], "flag")
        self.assertEqual(
            [(p["name"], rate) for p, rate in cases],
            [("base", "none"), ("dynamic", "512k"), ("dynamic", "32k")],
        )
        self.assertEqual(
            bench_dynamic_sched.profile_args(dynamic, "32k", "flag", "m.jsonl"),
            (["--sched", "dynamic"],
             ["--metrics-out", "m.jsonl", "--debug-throttle-worker", "0:32k"]),
        )  # fmt: skip
        self.assertEqual(bench_dynamic_sched.profile_args(base, "none", "flag", "m"), ([], []))
        # Với tc thì cổng bị bóp ở mạng, không cần cờ.
        self.assertEqual(
            bench_dynamic_sched.profile_args(dynamic, "32k", "tc", "m")[1], ["--metrics-out", "m"]
        )
        self.assertEqual(len(bench_dynamic_sched.plan_cases([base], ["1k", "2k"], "tc")), 2)

    def test_tc_commands_shape_only_one_port(self):
        setup, cleanup = bench_dynamic_sched.tc_commands(9010, 32 * 1024)
        self.assertIn("262144bit", setup[1])
        self.assertEqual(setup[2][setup[2].index("dport") + 1], "9010")
        self.assertEqual(cleanup, ["tc", "qdisc", "del", "dev", "lo", "root"])

    def test_summary_compares_with_static(self):
        rows = [
            sched_row("base", "none", "1.0"),
            sched_row("static", "32k", "2.0", "0"), sched_row("static", "32k", "2.2", "0"),
            sched_row("dynamic", "32k", "1.0", "6"), sched_row("dynamic", "32k", "1.2", "4"),
            sched_row("dynamic", "32k", "9.9", "99", status="failed"),
        ]  # fmt: skip
        summary = {(r["rate"], r["profile"]): r for r in bench_dynamic_sched.summarize(rows)}
        self.assertIsNone(summary["none", "base"]["vs_static_pct"])
        self.assertIsNone(summary["32k", "static"]["vs_static_pct"])
        dynamic = summary["32k", "dynamic"]
        self.assertEqual((dynamic["trials_ok"], dynamic["trials_total"]), (2, 3))
        self.assertEqual(dynamic["median_stolen_chunks"], 5)
        self.assertAlmostEqual(dynamic["vs_static_pct"], 47.619, places=2)
        table = bench_dynamic_sched.markdown_table(list(summary.values()))
        self.assertIn("| không bóp | base |", table)
        self.assertIn("+47.6%", table)

    def test_without_dataset_reports_pending(self):
        with tempfile.TemporaryDirectory() as work:
            out = Path(work) / "out"
            code = bench_dynamic_sched.main(
                ["--base", str(Path(work) / "none"), "--data-dir", work, "--out", str(out)]
            )
            status = json.loads((out / "status.json").read_text(encoding="utf-8"))
        self.assertEqual(code, 0)
        self.assertEqual(status["status"], "pending")
        self.assertEqual(len(status["missing"]), 2)


class PlotTest(unittest.TestCase):
    def test_finds_each_suite_by_folder(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            for name, suite in [("cmp", "adaptive-compress"), ("sch", "dynamic-sched"),
                                ("mrk", "merkle-resume"), ("khac", "khac")]:  # fmt: skip
                (root / name).mkdir()
                (root / name / "trials.csv").write_text(
                    f"suite,profile\n{suite},base\n", encoding="utf-8"
                )
            jobs = plot_results.find_jobs(root, root / "plots")
        self.assertEqual(
            [(suite, name) for suite, _, name, _ in jobs],
            [("adaptive-compress", "cmp"), ("merkle-resume", "mrk"), ("dynamic-sched", "sch")],
        )


class SchScalingTest(unittest.TestCase):
    def test_merge_and_plot_five_english_charts(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            shard1 = root / "s1.csv"
            shard2 = root / "s2.csv"
            streams = root / "streams.csv"
            sizes = [1, 32, 100, 500, 1000]
            for path, rates in ((shard1, ["512k"]), (shard2, ["32k"])):
                log = bench.CsvLog(path, bench_sch_scaling.TRIAL_FIELDS)
                for rate in rates:
                    for size in sizes:
                        for prof, mult in (("base", 1.1), ("static", 1.0), ("dynamic", 0.7)):
                            for trial in (1, 2, 3):
                                log.write(
                                    {
                                        "suite": "sch-scaling",
                                        "profile": prof,
                                        "size_mib": size,
                                        "sched": prof,
                                        "throttle": "tc",
                                        "rate": rate,
                                        "rate_bytes_per_s": 512 * 1024 if rate == "512k" else 32 * 1024,
                                        "file": f"sch_{size}m.bin",
                                        "bytes": size * bench.MIB,
                                        "trial": trial,
                                        "status": "ok",
                                        "seconds": size * 0.002 * mult + (0.8 if prof != "dynamic" else 0.0),
                                        "mib_per_s": 500.0 / mult,
                                        "sha256_ok": True,
                                        "sender_ready_seconds": 0.05,
                                        "sender_cpu_s": size * 0.0012 * (1.05 if prof == "dynamic" else 1.0),
                                        "receiver_cpu_s": size * 0.0018,
                                        "receiver_cpu_pct": 10.0,
                                        "cpu_method": "procfs",
                                        "binary_sha256": "0",
                                        "extra_args": "",
                                        "started_at": "2026-11-30T00:00:00Z",
                                        "run_dir": "runs/x",
                                        "error": "",
                                        "workers": 4,
                                        "stolen_chunks": 5 if prof == "dynamic" else 0,
                                        "stream_samples": 10,
                                    }
                                )
                log.close()

            slog = bench.CsvLog(streams, bench_dynamic_sched.STREAM_FIELDS)
            for rate in ("512k", "32k"):
                for prof in ("static", "dynamic"):
                    for wid in range(4):
                        for t in (0.1, 0.4, 0.8):
                            slog.write(
                                {
                                    "profile": prof,
                                    "rate": rate,
                                    "trial": 1,
                                    "t_seconds": t,
                                    "worker_id": wid,
                                    "local_port": 9009 + wid,
                                    "throughput_bps": 40_000 if wid == 0 else 200_000_000,
                                    "inflight": 1 if (wid == 0 and t < 0.7) else 0,
                                    "stolen_chunks": 2 if (prof == "dynamic" and wid > 0 and t > 0.3) else 0,
                                }
                            )
            slog.close()

            merged = root / "merged"
            rc = bench_sch_scaling.merge_csvs([shard1, shard2], merged, stream_inputs=[streams])
            self.assertEqual(rc, 0)
            self.assertTrue((merged / "summary.csv").is_file())
            self.assertTrue((merged / "streams.csv").is_file())

            try:
                import matplotlib  # noqa: F401
            except ImportError:
                return
            outputs = plot_sch_scaling.generate_all_charts(
                merged / "trials.csv", root / "plots", streams_csv=merged / "streams.csv"
            )
            self.assertEqual(len(outputs), 5)
            for png in outputs:
                self.assertTrue(png.is_file())
                self.assertGreater(png.stat().st_size, 5000)

    def test_run_one_uses_valid_run_transfer_kwargs(self):
        captured = {}

        def fake_run_transfer(run_dir, **kwargs):
            captured["kwargs"] = kwargs
            return {"status": "ok", "seconds": 0.1, "mib_per_s": 10.0}

        with (
            mock.patch.object(bench, "free_ports", return_value=[9009, 9010, 9011, 9012, 9013]),
            mock.patch.object(bench, "run_transfer", fake_run_transfer),
        ):
            res, mpath = bench_sch_scaling._run_one(
                {"name": "dynamic", "path": Path("new"), "global": ["--sched", "dynamic"]},
                base={"path": Path("base")},
                source_path=Path("x.bin"),
                digest="0" * 64,
                rate="32k",
                rate_bytes=32768,
                throttle="flag",
                run_dir=Path("out/r1"),
                timeout=60,
                with_metrics=True,
            )
        self.assertEqual(res["status"], "ok")
        self.assertNotIn("metrics_out", captured["kwargs"])
        self.assertIn("--metrics-out", captured["kwargs"]["sender_global_args"])
        self.assertIn("--debug-throttle-worker", captured["kwargs"]["sender_global_args"])
        self.assertEqual(mpath, Path("out/r1/metrics.jsonl"))


class MrkScalingTest(unittest.TestCase):
    def test_phase1_rate_bounds(self):
        self.assertEqual(bench_mrk_scaling.phase1_rate_bytes(10 * bench.MIB), int(12.5 * bench.MIB))
        self.assertEqual(bench_mrk_scaling.phase1_rate_bytes(1 * bench.MIB), 4 * bench.MIB)
        self.assertEqual(bench_mrk_scaling.phase1_rate_bytes(1000 * bench.MIB), 160 * bench.MIB)

    def test_merge_and_plot_four_english_charts(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            shard1 = root / "s1.csv"
            shard2 = root / "s2.csv"
            log1 = bench.CsvLog(shard1, bench_mrk_scaling.TRIAL_FIELDS)
            log2 = bench.CsvLog(shard2, bench_mrk_scaling.TRIAL_FIELDS)

            for size_mib in bench_mrk_scaling.DEFAULT_SIZES:
                total_bytes = size_mib * bench.MIB
                needed = int(total_bytes * 0.50)
                corrupt_set = (0, 1, 3, 5) if size_mib == 800 else (0, 3)
                for corrupt in corrupt_set:
                    for trial in (1, 2):
                        for prof in ("base", "upgraded"):
                            base_t = 0.08 + size_mib * 0.0014
                            if corrupt == 0:
                                rounds = 1
                                wire = needed + (int(total_bytes * 0.001) if prof == "upgraded" else 2048)
                                sec = base_t * (1.20 if prof == "upgraded" else 1.0)
                            else:
                                rounds = 2 if prof == "base" else 1
                                wire = int(total_bytes * 1.49) if prof == "base" else needed + int(total_bytes * 0.0012)
                                sec = base_t * (1.72 if prof == "base" else 1.24)
                            row = {
                                "suite": bench_mrk_scaling.SUITE,
                                "size_mib": size_mib,
                                "bytes": total_bytes,
                                "corrupt_chunks": corrupt,
                                "profile": prof,
                                "trial": trial,
                                "cut": "kill",
                                "cut_at": 0.5,
                                "status": "ok",
                                "sha256_ok": True,
                                "present_chunks": (total_bytes // 2) // bench_mrk_scaling.CHUNK_SIZE,
                                "missing_chunks": (total_bytes // 2) // bench_mrk_scaling.CHUNK_SIZE,
                                "requested_chunks": needed // bench_mrk_scaling.CHUNK_SIZE,
                                "request_rounds": rounds,
                                "requested_chunks_total": (wire // bench_mrk_scaling.CHUNK_SIZE),
                                "needed_bytes": needed,
                                "resume_wire_bytes": wire,
                                "wire_overhead_bytes": wire - needed,
                                "full_resend_ratio": wire / total_bytes,
                                "resume_seconds": sec + (trial * 0.005),
                                "resume_receiver_cpu_s": sec * 0.45,
                                "resume_sender_cpu_s": sec * 0.25,
                                "resume_total_cpu_s": sec * 0.70,
                                "mv_events": 1 if prof == "upgraded" else "",
                                "mv_corrupt_chunks": corrupt if prof == "upgraded" else "",
                                "mv_retransmitted_bytes": needed if prof == "upgraded" else "",
                                "mv_saved_bytes": (total_bytes - needed) if prof == "upgraded" else "",
                                "binary_sha256": "deadbeef",
                                "extra_args": "--merkle-resume --sched static" if prof == "upgraded" else "",
                                "started_at": "2026-12-01T00:00:00Z",
                                "error": "",
                            }
                            (log1 if size_mib < 500 else log2).write(row)
            log1.close()
            log2.close()

            merged = root / "merged"
            bench_mrk_scaling.merge_csvs([shard1, shard2], merged)
            self.assertTrue((merged / "summary.csv").is_file())
            self.assertTrue((merged / "summary.md").is_file())
            summary_rows = bench.read_csv(merged / "summary.csv")
            by_key = {
                (int(r["corrupt_chunks"]), int(r["size_mib"]), r["profile"]): r
                for r in summary_rows
            }
            self.assertGreater(float(by_key[(3, 1000, "upgraded")]["time_saved_pct_vs_base"]), 0.0)
            self.assertLess(float(by_key[(0, 1000, "upgraded")]["time_saved_pct_vs_base"]), 0.0)

            plots_dir = merged / "plots"
            plot_mrk_scaling.main(["--input", str(merged / "trials.csv"), "--out", str(plots_dir)])
            for name in (
                "mrk_resend_scaling.png",
                "mrk_time_scaling.png",
                "mrk_corrupt_sweep_800m.png",
                "mrk_tradeoff.png",
            ):
                png = plots_dir / name
                self.assertTrue(png.is_file(), f"missing {name}")
                self.assertGreater(png.stat().st_size, 10_000, f"empty {name}")


if __name__ == "__main__":
    unittest.main()
