# Walkthrough — Triển khai `CMP-01` → `CMP-06` (`feat/cmp-adaptive`)

## 1. Các thay đổi đã thực hiện

### `CMP-01`: Entropy Sampler & Multi-level `flate` Pool
* [entropy.go](../../croc-main/src/compress/entropy.go): `EntropyEstimate(data []byte) float64` ước lượng Shannon entropy với `stride = 4`, mảng tần suất `[256]uint32` trên stack (`0 allocs/op`).
* [entropy_test.go](../../croc-main/src/compress/entropy_test.go): Unit tests cho Pure Text, JSON/Log, Random, All-Zeros, Single-Byte, Empty, Compressed stream và `BenchmarkEntropyEstimate`.
* [level_pool.go](../../croc-main/src/compress/level_pool.go): `NewLevelPool()` và `(*LevelPool).CompressTo(dst, src, level)` quản lý 3 `sync.Pool` tách biệt (`flate.HuffmanOnly`, `flate.BestSpeed`, `flate.DefaultCompression`).
* [level_pool_test.go](../../croc-main/src/compress/level_pool_test.go): Round-trip với `DecompressTo`, tái sử dụng buffer, `TestLevelPool_ConcurrentAccess`, và `BenchmarkLevelPoolCompress`.
* [CMP-01_Entropy_Sampler_Design.md](../../croc-main/src/docs/CMP-01_Entropy_Sampler_Design.md): Tài liệu thiết kế ngắn.

### `CMP-02`: Quyết định Bỏ nén theo từng Chunk
* [adaptive.go](../../croc-main/src/compress/adaptive.go):
  * Hằng số `CodecRaw (0x00)`, `CodecFlate (0x01)`, `EntropySkipThreshold = 7.5`, `MinCompressionSaving = 0.96`.
  * `ShouldSkipCompression(data []byte) bool` (fast path).
  * `AdaptiveCompressChunk(pool *LevelPool, dst, src []byte, level int) ChunkResult`: bỏ nén ngay nếu `entropy > 7.5` hoặc `len(src) == 0`; nếu thử nén mà `len(compressed) >= 0.96 * len(src)` thì trả về `CodecRaw` (zero-copy `src`) để Receiver không tốn CPU giải nén vô ích.
* [adaptive_test.go](../../croc-main/src/compress/adaptive_test.go): Unit tests cho Pure Text, JSON/Log, Pre-compressed (`croc.go` nén level 6), Random, Skip Ratio (> 99% trên 1000 random chunks), Marginal Compression (ngưỡng 0.96), Empty, `TestShouldSkipCompression`, và `BenchmarkAdaptiveCompressChunk`.

### `CMP-03`: `AdaptiveController` (CPU vs Network Bottleneck + Hysteresis)
* [controller.go](../../croc-main/src/compress/controller.go):
  * `AdaptiveController` thread-safe (`sync.Mutex`), khởi tạo ở `flate.BestSpeed` (`1`) với prior trung tính `1ms`.
  * `RecordChunk(compressDur, netSendDur time.Duration)`: cập nhật EWMA (`α = 0.3`), tính `cpuRatio = ewmaCompress / (ewmaCompress + ewmaNet)`.
  * Hạ 1 bậc (`DefaultCompression` -> `BestSpeed` -> `HuffmanOnly`) khi `cpuRatio > 0.45` đủ 5 lần liên tiếp (`hystThreshold = 5`); nâng 1 bậc khi `cpuRatio < 0.15` đủ 5 lần liên tiếp; dead zone `[0.15, 0.45]` reset bộ đếm hysteresis.
  * `RecommendLevel() int`: trả mức nén flate khuyến nghị cho chunk kế tiếp.
* [controller_test.go](../../croc-main/src/compress/controller_test.go): 7 unit tests (`InitialState`, `SlowNetwork` gồm mô phỏng 1 Mbps, `FastNetwork` gồm mô phỏng 1 Gbps và kiểm tra bước từng bậc, `Stable`, `Hysteresis`, `Oscillation`, `ConcurrentAccess`) và `BenchmarkControllerRecordChunk`.
* [01_Nam_CMP_Adaptive_Compression.md](../../docs/01_Nam_CMP_Adaptive_Compression.md): Đã đánh dấu hoàn thành `[x]` cho `CMP-01` → `CMP-05`.

### `CMP-04`: Tích hợp Per-Chunk Framing vào `sendData` / `receiveData`
* Merge `origin/feat/sch-workstealing` (`7b08f19`, gồm `INT-01..03` và `SCH-01..05`) vào `feat/cmp-adaptive`.
* [tailcat_negotiation.go](../../croc-main/src/croc/tailcat_negotiation.go): Quảng bá `message.FeatureAdaptiveChunkCompressV1` (`adaptive-chunk-compress-v1`) trong `pakeFeatures()`.
* [upgrade_options.go](../../croc-main/src/croc/upgrade_options.go): `initAdaptiveCompress()` và `useAdaptiveCompress()` khởi tạo và kiểm tra điều kiện kích hoạt `LevelPool` + `AdaptiveController` dùng chung cho mọi worker.
* [croc.go](../../croc-main/src/croc/croc.go):
  * `sendData`: Nén thích ứng từng chunk (ngoại trừ small-file bundle `queue.progress != nil`), đóng gói `[1B CodecHeader][8B Offset LE][Payload]`, ghi `telemetry.ChunkCompress` (`Level = 0` khi `CodecRaw`), và feed `(compressDur, netSendDuration)` cho `AdaptiveController`.
  * `receiveData`: Giải mã `1B CodecHeader` (`CodecRaw` bỏ qua `DecompressTo`, `CodecFlate` giải nén `chunkData`), giữ nguyên nhánh legacy cho peer cũ hoặc `--no-compress`.
* [adaptive_compress_test.go](../../croc-main/src/croc/adaptive_compress_test.go): `TestAdaptiveCompressFeatureNegotiation`, `TestAdaptiveCompressLiveMixedFileAndTelemetry` (truyền live qua relay file hỗn hợp 320 KiB text + 192 KiB random trên 2 workers, kiểm tra SHA-256 100% và `chunk_compress` JSONL), `TestAdaptiveCompressBackwardCompatibility`.
* [CMP-04_Adaptive_Integration_Design.md](../../croc-main/src/docs/CMP-04_Adaptive_Integration_Design.md): Tài liệu thiết kế tích hợp.

### `CMP-05`: Tối ưu Bộ nhớ (Zero-alloc Hot Path) & Kiểm thử Race
* [level_pool.go](../../croc-main/src/compress/level_pool.go): Pool struct `pooledWriter{writer, buf sliceWriter}` thay cho `bytes.NewBuffer(dst[:0])` mỗi chunk, đạt `0 allocs/op` khi pool đã warm và `dst` đủ capacity.
* [croc.go](../../croc-main/src/croc/croc.go): `sendData` dùng buffer `1+8+chunkSize`; nhánh `CodecRaw` ghi header tại byte `0` và mã hóa thẳng `payload[:9+n]` (zero-copy, không qua `adaptiveFrame`).
* [zero_alloc_test.go](../../croc-main/src/compress/zero_alloc_test.go), [race_detect_on_test.go](../../croc-main/src/compress/race_detect_on_test.go), [race_detect_off_test.go](../../croc-main/src/compress/race_detect_off_test.go):
  * `TestZeroAllocHotPath`: Assert `0 allocs/op` qua `testing.AllocsPerRun` cho `EntropyEstimate`, `AdaptiveController`, `AdaptiveCompressChunk` (`CodecRaw` fast path và `CodecFlate` slow path), và `LevelPool.CompressTo` (cả 3 mức).
  * `TestAdaptivePipelineConcurrentRace`: Stress test 8 goroutines song song xử lý mixed payload qua toàn bộ pipeline.
  * `BenchmarkAdaptiveVsBaseline`: Benchmark đối chứng với baseline `CompressTo`.

---

## 2. Xác minh & Kiểm thử (GitHub Actions CI)

* **CMP-01 (`e4e5d4f`):** Run `45937835163` — **success**.
* **CMP-02 (`03721ae`):** Run `45940030361` — **success**.
* **CMP-03 (`576aca4`):** Run `45941812731` — **success**.
* **CMP-04 (`6cba230`):** Run `46221026586` — **success**.
* **CMP-05 (`d1f4f84`):** Run `46222211746` — **success** toàn bộ 6 jobs:
  * `Detect changed paths` (**success**)
  * `Docs & Markdown link check` (**success**)
  * `Go vet & unit tests` (**success** — bao gồm `TestZeroAllocHotPath == 0 allocs/op`)
  * `Go race detector tests` (**success**)
  * `Cross-platform smoke build` (**success**)
  * `CI Gate` (**success**)

---

### `CMP-06`: Phân tích Benchmark & Cross-Review

#### Thay đổi workflow CI (`benchmark.yml`)

| Commit | Nội dung |
|---|---|
| `bf8debc` | Thêm `fetch-depth: 0`; bước build `croc-base` từ `9e435c2`; sinh dataset; cài `matplotlib`; mở rộng Go bench pattern; chạy `bench_adaptive_compress.py --types text zip random mixed` |
| `34b3a8b` | Fix: `workflow_dispatch` input `dataset_size` mặc định `full` |
| `704a0ee` | Fix `EACCES`: bỏ `sudo -E` trước `bench_adaptive_compress.py`; thêm `sudo chmod -R a+rX results` trước artifact upload; sửa `bench_dynamic_sched.py` exit-2 không chặn bước sau |
| `215d5a9` | Nâng cấp độ tin cậy thống kê (`-count=10` + `benchstat`, `repeats = 20`, tính `P50/Mean/StdDev/P90/P95/95%CI`), thêm job WAN `tc netem` (`80mbit / 10ms`, `wan_repeats = 10`) và sửa link tương đối |
| `9d52de7` | Thêm input `cmp_sched` mặc định `static` để cô lập thuần `CMP` khỏi overhead của `SCH`, và tùy chọn `skip_micro` |
| `cdc954f` | Thêm suite `cmp-scaling` (`1 → 1000 MiB`, 18 shard song song, `repeats = 20`) và `plot_cmp_scaling.py` xuất 4 biểu đồ đường đầu ra |

#### Benchmark Suite (Doc_2) thành công

* Run [`46392419689`](https://github.com/Horuzyn/Croc_Team-2/actions/runs/46392419689) (Go `-count=10` `benchstat` + E2E gộp `--sched dynamic`) — **success**.
* Run [`46402008150`](https://github.com/Horuzyn/Croc_Team-2/actions/runs/46402008150) (**cô lập thuần `CMP` với `--sched static`**, `repeats = 20` localhost + `wan_repeats = 10` WAN `tc netem 80mbit / 10ms`) — **success**.
* Run [`46418451402`](https://github.com/Horuzyn/Croc_Team-2/actions/runs/46418451402) (**Scaling `1 → 1,000 MiB`**, 18 shard song song, `20` lượt/mốc, **960/960 lượt đạt 100% SHA-256**) — **success**.

#### Kết quả chính tại `1000 MiB` (WAN `tc netem 80mbit/10ms`, $n = 20$)

| Profile | Base P50 | Upgraded P50 | Δ P50 Throughput | Δ Mean Throughput (trên biểu đồ) | Giảm CPU Receiver (Mean) |
|---|---|---|---|---|---|
| text 1000 MiB | 14.05 MiB/s | **16.17 MiB/s** | **+15.1%** (-9.31s) | **+16.1%** | **-3.3%** |
| mixed 1000 MiB | 11.34 MiB/s | **12.28 MiB/s** | **+8.3%** (-6.74s) | **+8.3%** | **-5.3%** |
| zip 1000 MiB | 9.45 MiB/s | 9.45 MiB/s | **0.0%** | **+0.1%** | +1.3% |

#### Dữ liệu E2E WAN `tc netem 80 mbit / 10 ms` (`n = 10`, kết quả chính)

| Profile | Base P50 | Upgraded P50 | Δ Throughput | Giảm CPU Receiver |
|---|---|---|---|---|
| text 200 MiB | 10.8 MiB/s | **13.0 MiB/s** | **+20.6%** | **-10.9%** |
| zip 200 MiB | 8.8 MiB/s | **8.9 MiB/s** | **+0.6%** | **-2.1%** |
| mixed 200 MiB | 9.9 MiB/s | **10.7 MiB/s** | **+8.0%** | **-0.5%** |

> [!NOTE] Telemetry WAN xác nhận `AdaptiveController` tự nâng `23.1%` chunks `text` lên `BestSpeed (1)` (688) và `DefaultCompression (-1)` (791), giảm `Wire/Raw` từ `0.646 -> 0.571`; trên `mixed` bỏ nén `50.0%` `CodecRaw` (3,200/6,400) và giảm `Wire/Raw` từ `0.822 -> 0.777`.

#### Dữ liệu E2E Localhost cô lập (`n = 20`, `--sched static`, kiểm chứng overhead)

| Profile | Base P50 (MiB/s) | Upgraded P50 (MiB/s) | Upgraded Mean ± 95% CI |
|---|---|---|---|
| text 200 MiB | 159.5 | 149.9 (-6.0%) | 150.2 ± 1.5 |
| zip 200 MiB | 577.7 | 572.9 (-0.8%) | 568.2 ± 9.1 |
| random 800 MiB | 762.4 | 754.6 (-1.0%) | 753.2 ± 4.4 |
| mixed 200 MiB | 237.6 | 236.7 (-0.4%) | 234.4 ± 3.2 |

#### Micro-benchmark tiêu biểu (`count=10`, `benchstat`)

| Benchmark | sec/op (± CI) | Throughput | allocs/op |
|---|---|---|---|
| `EntropyEstimate` | 5.930 µs (±3%) | 5.147 GiB/s | 0 |
| `BenchmarkIncompressibleChunkDecision/adaptive-raw` | 0.4805 ns (±0%) | — | 0 |
| `AdaptiveVsBaseline/Random_AdaptiveSkipZeroAlloc` | 5.921 µs (±0%) | 5.155 GiB/s | 0 |
| `AdaptiveVsBaseline/Random_BaselineCompressTo` | 10.53 µs (±20%) | 2.897 GiB/s | 1 |
| `BenchmarkTransferChunkCompression/pooled-writer-reused-output` | 43.29 µs (±0%) | — | 1 |

#### File đầu ra

* [`docs/nam/CMP-06_Benchmark_Report.md`](../../docs/nam/CMP-06_Benchmark_Report.md): báo cáo đầy đủ (kiến trúc, methodology, `count=10` `benchstat`, E2E localhost $n=20$ & WAN `tc netem` $n=10$, telemetry, 3 biểu đồ, phân tích, cross-review)
* [`docs/nam/assets/cmp_throughput_scaling.png`](../../docs/nam/assets/cmp_throughput_scaling.png), [`docs/nam/assets/cmp_cpu_scaling.png`](../../docs/nam/assets/cmp_cpu_scaling.png), [`docs/nam/assets/cmp_throughput_combined.png`](../../docs/nam/assets/cmp_throughput_combined.png), [`docs/nam/assets/cmp_cpu_combined.png`](../../docs/nam/assets/cmp_cpu_combined.png): bộ 4 biểu đồ đường (`1 → 1000 MiB`, vẽ **Mean ± 95% CI**, nhãn `Throughput`)
* [`docs/nam/assets/cmp.png`](../../docs/nam/assets/cmp.png), [`docs/nam/assets/cmp-wan.png`](../../docs/nam/assets/cmp-wan.png), [`docs/nam/assets/cmp_levels.png`](../../docs/nam/assets/cmp_levels.png): bộ biểu đồ bổ trợ (`200 MiB` & telemetry chuyển tầng)
* [`docs/01_Nam_CMP_Adaptive_Compression.md`](../../docs/01_Nam_CMP_Adaptive_Compression.md): `[x] CMP-06` đã tick với link đến báo cáo

#### Xác minh CI

* **CMP-06 (`93329f1`):** Run [`46231229378`](https://github.com/Horuzyn/Croc_Team-2/actions/runs/46231229378) — **success**
* **Nâng cấp Benchmark + Fix link (`215d5a9`):** Run [`46390265158`](https://github.com/Horuzyn/Croc_Team-2/actions/runs/46390265158) — **success** toàn bộ 6/6 jobs (`Detect changed paths`, `Docs & Markdown link check`, `Go race detector tests`, `Go vet & unit tests`, `Cross-platform smoke build`, `CI Gate`).
