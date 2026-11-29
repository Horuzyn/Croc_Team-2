# Walkthrough — Triển khai `CMP-01` → `CMP-05` (`feat/cmp-adaptive`)

## 1. Các thay đổi đã thực hiện

### `CMP-01`: Entropy Sampler & Multi-level `flate` Pool
* [entropy.go](file:///d:/Ti%E1%BA%BFn%20Nam/UET/ltm/Croc_Team-2/croc-main/src/compress/entropy.go): `EntropyEstimate(data []byte) float64` ước lượng Shannon entropy với `stride = 4`, mảng tần suất `[256]uint32` trên stack (`0 allocs/op`).
* [entropy_test.go](file:///d:/Ti%E1%BA%BFn%20Nam/UET/ltm/Croc_Team-2/croc-main/src/compress/entropy_test.go): Unit tests cho Pure Text, JSON/Log, Random, All-Zeros, Single-Byte, Empty, Compressed stream và `BenchmarkEntropyEstimate`.
* [level_pool.go](file:///d:/Ti%E1%BA%BFn%20Nam/UET/ltm/Croc_Team-2/croc-main/src/compress/level_pool.go): `NewLevelPool()` và `(*LevelPool).CompressTo(dst, src, level)` quản lý 3 `sync.Pool` tách biệt (`flate.HuffmanOnly`, `flate.BestSpeed`, `flate.DefaultCompression`).
* [level_pool_test.go](file:///d:/Ti%E1%BA%BFn%20Nam/UET/ltm/Croc_Team-2/croc-main/src/compress/level_pool_test.go): Round-trip với `DecompressTo`, tái sử dụng buffer, `TestLevelPool_ConcurrentAccess`, và `BenchmarkLevelPoolCompress`.
* [CMP-01_Entropy_Sampler_Design.md](file:///d:/Ti%E1%BA%BFn%20Nam/UET/ltm/Croc_Team-2/croc-main/src/docs/CMP-01_Entropy_Sampler_Design.md): Tài liệu thiết kế ngắn.

### `CMP-02`: Quyết định Bỏ nén theo từng Chunk
* [adaptive.go](file:///d:/Ti%E1%BA%BFn%20Nam/UET/ltm/Croc_Team-2/croc-main/src/compress/adaptive.go):
  * Hằng số `CodecRaw (0x00)`, `CodecFlate (0x01)`, `EntropySkipThreshold = 7.5`, `MinCompressionSaving = 0.96`.
  * `ShouldSkipCompression(data []byte) bool` (fast path).
  * `AdaptiveCompressChunk(pool *LevelPool, dst, src []byte, level int) ChunkResult`: bỏ nén ngay nếu `entropy > 7.5` hoặc `len(src) == 0`; nếu thử nén mà `len(compressed) >= 0.96 * len(src)` thì trả về `CodecRaw` (zero-copy `src`) để Receiver không tốn CPU giải nén vô ích.
* [adaptive_test.go](file:///d:/Ti%E1%BA%BFn%20Nam/UET/ltm/Croc_Team-2/croc-main/src/compress/adaptive_test.go): Unit tests cho Pure Text, JSON/Log, Pre-compressed (`croc.go` nén level 6), Random, Skip Ratio (> 99% trên 1000 random chunks), Marginal Compression (ngưỡng 0.96), Empty, `TestShouldSkipCompression`, và `BenchmarkAdaptiveCompressChunk`.

### `CMP-03`: `AdaptiveController` (CPU vs Network Bottleneck + Hysteresis)
* [controller.go](file:///d:/Ti%E1%BA%BFn%20Nam/UET/ltm/Croc_Team-2/croc-main/src/compress/controller.go):
  * `AdaptiveController` thread-safe (`sync.Mutex`), khởi tạo ở `flate.BestSpeed` (`1`) với prior trung tính `1ms`.
  * `RecordChunk(compressDur, netSendDur time.Duration)`: cập nhật EWMA (`α = 0.3`), tính `cpuRatio = ewmaCompress / (ewmaCompress + ewmaNet)`.
  * Hạ 1 bậc (`DefaultCompression` -> `BestSpeed` -> `HuffmanOnly`) khi `cpuRatio > 0.45` đủ 5 lần liên tiếp (`hystThreshold = 5`); nâng 1 bậc khi `cpuRatio < 0.15` đủ 5 lần liên tiếp; dead zone `[0.15, 0.45]` reset bộ đếm hysteresis.
  * `RecommendLevel() int`: trả mức nén flate khuyến nghị cho chunk kế tiếp.
* [controller_test.go](file:///d:/Ti%E1%BA%BFn%20Nam/UET/ltm/Croc_Team-2/croc-main/src/compress/controller_test.go): 7 unit tests (`InitialState`, `SlowNetwork` gồm mô phỏng 1 Mbps, `FastNetwork` gồm mô phỏng 1 Gbps và kiểm tra bước từng bậc, `Stable`, `Hysteresis`, `Oscillation`, `ConcurrentAccess`) và `BenchmarkControllerRecordChunk`.
* [01_Nam_CMP_Adaptive_Compression.md](file:///d:/Ti%E1%BA%BFn%20Nam/UET/ltm/Croc_Team-2/docs/01_Nam_CMP_Adaptive_Compression.md): Đã đánh dấu hoàn thành `[x]` cho `CMP-01` → `CMP-05`.

### `CMP-04`: Tích hợp Per-Chunk Framing vào `sendData` / `receiveData`
* Merge `origin/feat/sch-workstealing` (`7b08f19`, gồm `INT-01..03` và `SCH-01..05`) vào `feat/cmp-adaptive`.
* [tailcat_negotiation.go](file:///d:/Ti%E1%BA%BFn%20Nam/UET/ltm/Croc_Team-2/croc-main/src/croc/tailcat_negotiation.go): Quảng bá `message.FeatureAdaptiveChunkCompressV1` (`adaptive-chunk-compress-v1`) trong `pakeFeatures()`.
* [upgrade_options.go](file:///d:/Ti%E1%BA%BFn%20Nam/UET/ltm/Croc_Team-2/croc-main/src/croc/upgrade_options.go): `initAdaptiveCompress()` và `useAdaptiveCompress()` khởi tạo và kiểm tra điều kiện kích hoạt `LevelPool` + `AdaptiveController` dùng chung cho mọi worker.
* [croc.go](file:///d:/Ti%E1%BA%BFn%20Nam/UET/ltm/Croc_Team-2/croc-main/src/croc/croc.go):
  * `sendData`: Nén thích ứng từng chunk (ngoại trừ small-file bundle `queue.progress != nil`), đóng gói `[1B CodecHeader][8B Offset LE][Payload]`, ghi `telemetry.ChunkCompress` (`Level = 0` khi `CodecRaw`), và feed `(compressDur, netSendDuration)` cho `AdaptiveController`.
  * `receiveData`: Giải mã `1B CodecHeader` (`CodecRaw` bỏ qua `DecompressTo`, `CodecFlate` giải nén `chunkData`), giữ nguyên nhánh legacy cho peer cũ hoặc `--no-compress`.
* [adaptive_compress_test.go](file:///d:/Ti%E1%BA%BFn%20Nam/UET/ltm/Croc_Team-2/croc-main/src/croc/adaptive_compress_test.go): `TestAdaptiveCompressFeatureNegotiation`, `TestAdaptiveCompressLiveMixedFileAndTelemetry` (truyền live qua relay file hỗn hợp 320 KiB text + 192 KiB random trên 2 workers, kiểm tra SHA-256 100% và `chunk_compress` JSONL), `TestAdaptiveCompressBackwardCompatibility`.
* [CMP-04_Adaptive_Integration_Design.md](file:///d:/Ti%E1%BA%BFn%20Nam/UET/ltm/Croc_Team-2/croc-main/src/docs/CMP-04_Adaptive_Integration_Design.md): Tài liệu thiết kế tích hợp.

### `CMP-05`: Tối ưu Bộ nhớ (Zero-alloc Hot Path) & Kiểm thử Race
* [level_pool.go](file:///d:/Ti%E1%BA%BFn%20Nam/UET/ltm/Croc_Team-2/croc-main/src/compress/level_pool.go): Pool struct `pooledWriter{writer, buf sliceWriter}` thay cho `bytes.NewBuffer(dst[:0])` mỗi chunk, đạt `0 allocs/op` khi pool đã warm và `dst` đủ capacity.
* [croc.go](file:///d:/Ti%E1%BA%BFn%20Nam/UET/ltm/Croc_Team-2/croc-main/src/croc/croc.go): `sendData` dùng buffer `1+8+chunkSize`; nhánh `CodecRaw` ghi header tại byte `0` và mã hóa thẳng `payload[:9+n]` (zero-copy, không qua `adaptiveFrame`).
* [zero_alloc_test.go](file:///d:/Ti%E1%BA%BFn%20Nam/UET/ltm/Croc_Team-2/croc-main/src/compress/zero_alloc_test.go), [race_detect_on_test.go](file:///d:/Ti%E1%BA%BFn%20Nam/UET/ltm/Croc_Team-2/croc-main/src/compress/race_detect_on_test.go), [race_detect_off_test.go](file:///d:/Ti%E1%BA%BFn%20Nam/UET/ltm/Croc_Team-2/croc-main/src/compress/race_detect_off_test.go):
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

#### Benchmark Suite (Doc_2) thành công

* Run [`46230517324`](https://github.com/Horuzyn/Croc_Team-2/actions/runs/46230517324) — **success** (`suite: adaptive-compress`, `dataset: full`, `repeats: 3`, CPU `Intel Xeon 6973P-C`)
* Artifact `crocs-benchmark-results` giải nén vào `results/crocs-benchmark-results/` (gitignored)

#### Dữ liệu E2E chính (Median throughput, MiB/s)

| Profile | Base | Upgraded | Δ |
|---|---|---|---|
| text 200 MiB | 223.4 | 210.5 | −5.8 % |
| zip 200 MiB | 866.6 | 783.4 | −9.6 % |
| random 800 MiB | 1 284.2 | 1 093.5 | −14.8 % |
| mixed 200 MiB | 351.5 | 323.5 | −8.0 % |

> [!NOTE] zip và random đều bị file-skip=100% (file được bỏ qua nén cấp chunk) — `Recv CPU` giảm rõ: zip 116.9 % → 98.0 %, random 162.1 % → 120.2 %.

#### Dữ liệu Telemetry chính

| Profile | Chunks | CodecRaw skip | Wire/Raw |
|---|---|---|---|
| text | 6 586 | 0 % | 0.654 |
| zip | 100 % file-skip | — | — |
| random | 100 % file-skip | — | — |
| mixed | 6 497 | 49.6 % | 0.826 |

#### Micro-benchmark tiêu biểu

| Benchmark | ns/op | MB/s | allocs/op |
|---|---|---|---|
| `EntropyEstimate` | 5 918 | 5 536 | 0 |
| `BenchmarkIncompressibleChunkDecision/adaptive-raw` | 0.45 | — | 0 |
| `AdaptiveVsBaseline/Random_AdaptiveSkipZeroAlloc` | 5 501 | 5 956 | 0 |
| `AdaptiveVsBaseline/Random_BaselineCompressTo` | 9 800 | 3 343 | 1 |
| `BenchmarkTransferChunkCompression/pooled-writer-reused-output` | 41 394 | — | 0 |

#### File đầu ra

* [`docs/nam/CMP-06_Benchmark_Report.md`](file:///d:/Ti%E1%BA%BFn%20Nam/UET/ltm/Croc_Team-2/docs/nam/CMP-06_Benchmark_Report.md): báo cáo đầy đủ (kiến trúc, methodology, bảng micro/E2E/telemetry, biểu đồ, phân tích, cross-review)
* [`docs/nam/assets/cmp.png`](file:///d:/Ti%E1%BA%BFn%20Nam/UET/ltm/Croc_Team-2/docs/nam/assets/cmp.png): biểu đồ throughput nhúng trong báo cáo
* [`docs/01_Nam_CMP_Adaptive_Compression.md`](file:///d:/Ti%E1%BA%BFn%20Nam/UET/ltm/Croc_Team-2/docs/01_Nam_CMP_Adaptive_Compression.md): `[x] CMP-06` đã tick với link đến báo cáo

#### Xác minh CI

* **CMP-06 (`93329f1`):** Run [`46231229378`](https://github.com/Horuzyn/Croc_Team-2/actions/runs/46231229378) — **success** toàn bộ:
  * `Docs & Markdown link check` (**success**)
  * `CI Gate` (**success**)
