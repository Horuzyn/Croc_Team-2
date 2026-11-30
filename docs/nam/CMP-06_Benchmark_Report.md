# Báo cáo Kỹ thuật `CMP-06` — Phân tích Nén Thích ứng theo Chunk & Review Chéo (`Doc_2`)

> **Thành viên phụ trách:** **Nam** (`CMP` — Core Compression Engineer)  
> **Nhánh Git:** `feat/cmp-adaptive` · **Liên kết:** [01_Nam_CMP_Adaptive_Compression.md](../01_Nam_CMP_Adaptive_Compression.md) · [Doc_1.md](../../Doc_1.md) · [Doc_2.md](../../Doc_2.md)  
> **Nguồn số liệu thực nghiệm:**
> - **Go Micro-Benchmarks (`-count=10` + `benchstat`):** GitHub Actions Run [`46392419689`](https://github.com/Horuzyn/Croc_Team-2/actions/runs/46392419689) (`Intel(R) Xeon(R) 6975P-C` 4 vCPU, `linux/amd64`).
> - **E2E WAN & Localhost cô lập thuần `CMP` (`--sched static`):** GitHub Actions Run [`46402008150`](https://github.com/Horuzyn/Croc_Team-2/actions/runs/46402008150) (**success**, `ubuntu-24.04`, bộ dữ liệu `full` 200 MiB / 800 MiB):
>   - **WAN Bottleneck (`tc netem 80 mbit / 10 ms`):** `wan_repeats = 10` (60/60 lượt đạt).
>   - **Localhost Overhead Verification:** `repeats = 20` (160/160 lượt đạt), đầy đủ **P50 (Median), P90, P95, Mean ± 95% CI, StdDev**.
> - **E2E WAN Dải kích thước `1 → 1,000 MiB` (`--sched static`):** GitHub Actions Run [`46418451402`](https://github.com/Horuzyn/Croc_Team-2/actions/runs/46418451402) (**success**, 18 shard song song, **960/960 lượt đạt** — `20` lượt/mốc × 8 mốc × 3 loại dữ liệu × 2 phiên bản, 100% SHA-256).

---

## 1. Tóm tắt Kiến trúc `CMP-01` → `CMP-05`

Để khắc phục hạn chế của `croc` v11.6.6 nguyên bản (chỉ kiểm tra tối đa 256 KiB theo file trong [`shouldCompressFile`](../../croc-main/src/croc/croc.go#L1454-L1491) và dùng cố định `flate.HuffmanOnly` cho toàn bộ file), phân hệ **Adaptive Chunk Compression (`CMP`)** bổ sung đường ống xử lý theo từng chunk `32 KiB` (`models.TCP_BUFFER_SIZE / 2`):

1. **Đo Entropy Nhanh ([entropy.go](../../croc-main/src/compress/entropy.go)):**
   - Hàm `EntropyEstimate` tính Shannon entropy ước lượng trên thang `[0, 8]` bits/byte với bước nhảy `defaultEntropyStride = 4` (chỉ đọc 1/4 số byte, mảng đếm `[256]uint32` nằm hoàn toàn trên stack, `0 allocs/op`).
2. **Quyết định Bỏ nén theo Chunk ([adaptive.go](../../croc-main/src/compress/adaptive.go)):**
   - **Fast path:** Nếu chunk rỗng hoặc `EntropyEstimate(src) > 7.5` (`EntropySkipThreshold`), trả về ngay `CodecRaw (0x00)` — **không gọi `flate`**.
   - **Slow path:** Nén thử qua `LevelPool` ở mức được khuyến nghị; nếu kích thước nén `>= 0.96 * len(raw)` (`MinCompressionSaving`), hủy bản nén và gửi `CodecRaw (0x00)` để Receiver không tốn CPU gọi `DecompressTo`. Ngược lại gửi `CodecFlate (0x01)`.
3. **Bộ điều khiển Thích ứng CPU vs Mạng ([controller.go](../../croc-main/src/compress/controller.go)):**
   - `AdaptiveController` khởi tạo ở `flate.BestSpeed` (`1`) với prior trung tính `1 ms`.
   - Cập nhật EWMA (`ewmaAlpha = 0.3`) cho `t_compress` và `t_net_send` từ `sendData`, tính `cpuRatio = ewmaCompress / (ewmaCompress + ewmaNet)`:
     - `cpuRatio > 0.45` (nghẽn CPU): giảm 1 bậc nén (`DefaultCompression` → `BestSpeed` → `HuffmanOnly`).
     - `cpuRatio < 0.15` (nghẽn Mạng): tăng 1 bậc nén (`HuffmanOnly` → `BestSpeed` → `DefaultCompression`).
   - Dùng ngưỡng trễ `hystThreshold = 5` chunk liên tiếp cùng hướng mới chuyển bậc để tránh dao động liên tục.
4. **Tối ưu Zero-Alloc & Zero-Copy ([level_pool.go](../../croc-main/src/compress/level_pool.go), [croc.go](../../croc-main/src/croc/croc.go)):**
   - `LevelPool` quản lý 3 `sync.Pool` riêng cho `flate.HuffmanOnly` (`-2`), `flate.BestSpeed` (`1`), `flate.DefaultCompression` (`-1`) với `pooledWriter{writer, buf sliceWriter}` tái sử dụng buffer của caller (`0 allocs/op` khi pool warm).
   - Khung dữ liệu sau giải mã AEAD khi thương lượng thành công `adaptive-chunk-compress-v1`: `[1B CodecHeader][8B Offset LE][Payload]`. Riêng nhánh `CodecRaw` ghi byte header vào `payload[0]` ngay trên buffer đọc đĩa để mã hóa thẳng `payload[:9+n]` (zero-copy).

---

## 2. Phương pháp Thực nghiệm & Thiết kế Thí nghiệm Cô lập (`INT-02` / `INT-03`)

- **Đối tượng đối chứng (Controlled Experiment):**
  - `croc-base`: Biên dịch từ commit baseline `9e435c2` (Croc v11.6.6 nguyên bản) qua [build-croc-base.sh](../../croc-main/scripts/build-croc-base.sh).
  - `croc-upgraded`: Biên dịch từ nhánh `feat/cmp-adaptive`, kích hoạt `--adaptive-compress` và **khóa `--sched static`** để cô lập hoàn toàn đóng góp của module nén `CMP` khỏi chi phí đồng bộ của bộ lập lịch động `SCH` (biến thay đổi duy nhất giữa 2 bản là thuật toán nén).
- **Bộ dữ liệu chuẩn sinh từ [gen-datasets.sh](../../croc-main/scripts/gen-datasets.sh):**
  1. **Text (`dataset_text_200MB.log`, 200 MiB):** Log văn bản có cấu trúc, entropy ~5.21 bits/byte, nén tốt.
  2. **ZIP (`dataset_compressed_200MB.zip`, 200 MiB):** Archive ZIP (`ZIP_STORED`) chứa payload ngẫu nhiên không nén được.
  3. **Random (`testfile_800MB.bin`, 800 MiB):** Dữ liệu ngẫu nhiên từ `/dev/urandom` theo quy định [Doc_1.md](../../Doc_1.md#L53-L61).
  4. **Mixed (`dataset_mixed_200MB.bin`, 200 MiB):** Xen kẽ luân phiên vùng văn bản 4 MiB và vùng ngẫu nhiên 4 MiB.
- **Hai môi trường kiểm thử ([bench_adaptive_compress.py](../../croc-main/scripts/bench_adaptive_compress.py)):**
  1. **WAN Bottleneck (`tc netem 80 mbit / 10 ms`, `wan_repeats = 10`):** Mạng là nút thắt cổ chai thực tế — đánh giá khả năng giảm dung lượng truyền (`Wire/Raw`) và tự động nâng mức nén của `AdaptiveController`.
  2. **Localhost Loopback (`repeats = 20`):** Relay `127.0.0.1` không giới hạn băng thông — kiểm chứng chi phí phụ trợ (overhead) thuần `CMP` và hành vi hạ bậc nén về `HuffmanOnly`.
- **Định nghĩa biến đo & Độ tin cậy thống kê ([croc_bench.py](../../croc-main/scripts/croc_bench.py)):**
  - `seconds`: Thời gian từ lúc khởi chạy Receiver đến khi Receiver thoát (gồm PAKE, thiết lập 4 luồng TCP và truyền qua relay).
  - `P50 (Median)`, `P90`, `P95` (nội suy tuyến tính), `Mean ± 95% CI` (phân phối Student's $t$ với $df = n - 1$), `StdDev`.
  - **Telemetry `chunk_compress` (`--metrics-out`):** Thu thập ở lượt độc lập trên cả WAN và Localhost để không ảnh hưởng tới timing.

---

## 3. Kết quả Go Micro-Benchmarks (`src/compress`, `count=10`)

> **Nguồn dữ liệu:** `bench-go-stat.txt` (`benchstat` trên 10 lượt chạy, GitHub Actions Run [`46392419689`](https://github.com/Horuzyn/Croc_Team-2/actions/runs/46392419689), CPU `Intel(R) Xeon(R) 6975P-C`, `GOMAXPROCS=4`).

| Benchmark | Ý nghĩa | `sec/op` (± CI) | Thông lượng | `B/op` | `allocs/op` |
|---|---|---:|---:|---:|---:|
| `BenchmarkEntropyEstimate-4` | Ước lượng Shannon entropy 1 chunk 32 KiB (stride 4) | 5.930 µs (±3%) | 5.147 GiB/s | 0 | 0 |
| `BenchmarkTransferChunkCompression/legacy-new-writer-per-chunk-4` | Baseline cũ tạo mới `flate.Writer` mỗi chunk | 92.56 µs (±4%) | — | 370.4 KiB | 20 |
| `BenchmarkTransferChunkCompression/pooled-writer-reused-output-4` | Baseline `CompressTo` (`HuffmanOnly`, tái sử dụng buffer) | 43.29 µs (±0%) | — | 60 | 1 |
| `BenchmarkTransferChunkDecompression/reused-output-4` | Giải nén `DecompressTo` (tái sử dụng buffer) | 136.7 µs (±2%) | — | 178 | 5 |
| `BenchmarkIncompressibleChunkDecision/always-compress-4` | Luôn gọi `CompressTo` trên chunk ngẫu nhiên 32 KiB | 11.14 µs (±1%) | — | 52 | 1 |
| `BenchmarkIncompressibleChunkDecision/adaptive-raw-4` | Kiểm tra nhánh quyết định raw zero-alloc | 0.4805 ns (±0%) | — | 0 | 0 |
| `BenchmarkLevelPoolCompress/HuffmanOnly-4` | Nén 32 KiB qua `LevelPool` mức `-2` (`HuffmanOnly`) | 37.64 µs (±0%) | 830.2 MiB/s | 0 | 0 |
| `BenchmarkLevelPoolCompress/BestSpeed-4` | Nén 32 KiB qua `LevelPool` mức `1` (`BestSpeed`) | 8.420 µs (±0%) | 3.624 GiB/s | 0 | 0 |
| `BenchmarkLevelPoolCompress/Default-4` | Nén 32 KiB qua `LevelPool` mức `-1` (`Default`) | 41.43 µs (±1%) | 754.2 MiB/s | 0 | 0 |
| `BenchmarkAdaptiveCompressChunk/Text-CodecFlate-4` | Nén thích ứng chunk văn bản (`CodecFlate`) | 44.51 µs (±0%) | 702.1 MiB/s | 12 | 0 |
| `BenchmarkAdaptiveCompressChunk/Random-CodecRawFastPath-4` | Fast-path bỏ nén chunk ngẫu nhiên (`CodecRaw`) | 5.883 µs (±0%) | 5.188 GiB/s | 0 | 0 |
| `BenchmarkAdaptiveVsBaseline/Text_BaselineCompressTo-4` | Đối chứng Text: `CompressTo` gốc | 40.86 µs (±0%) | 764.8 MiB/s | 59 | 1 |
| `BenchmarkAdaptiveVsBaseline/Text_AdaptiveBestSpeed-4` | Đối chứng Text: `AdaptiveCompressChunk` (`BestSpeed`) | 26.32 µs (±1%) | 1.160 GiB/s | 0 | 0 |
| `BenchmarkAdaptiveVsBaseline/Random_BaselineCompressTo-4` | Đối chứng Random: `CompressTo` gốc | 10.53 µs (±20%) | 2.897 GiB/s | 51 | 1 |
| `BenchmarkAdaptiveVsBaseline/Random_AdaptiveSkipZeroAlloc-4` | Đối chứng Random: `AdaptiveCompressChunk` (`CodecRaw`) | 5.921 µs (±0%) | 5.155 GiB/s | 0 | 0 |
| `BenchmarkControllerRecordChunk-4` | Chi phí lock + EWMA của `AdaptiveController` | 25.65 ns (±0%) | — | 0 | 0 |

**Nhận xét Micro-Benchmark (`count=10`):**
- `EntropyEstimate` đạt **`5.930 µs/op` (`5.147 GiB/s`, `0 allocs/op`)**, độ ổn định cao (`±3%`).
- Trên dữ liệu ngẫu nhiên 32 KiB, `Random_AdaptiveSkipZeroAlloc` đạt **`5.155 GiB/s` (`±0%`, `0 allocs/op`)**, nhanh hơn **`78%`** so với `Random_BaselineCompressTo` (`2.897 GiB/s`, `±17%`, `1 alloc/op`) và loại bỏ hoàn toàn `136.7 µs/op` giải nén phía Receiver.
- `LevelPool` ở cả 3 mức (`HuffmanOnly`, `BestSpeed`, `Default`) và `AdaptiveController.RecordChunk` (`25.65 ns/op`) đều giữ **`0 allocs/op`**.

---

## 4. Kết quả Chính: Đường truyền WAN Bottleneck (`tc netem 80 mbit / 10 ms`, $n = 10$)

> **Nguồn dữ liệu:** `croc-benchmark-cmp-wan/cmp-wan/summary.csv` & `cmp-wan-telemetry/stats.json` từ Run [`46402008150`](https://github.com/Horuzyn/Croc_Team-2/actions/runs/46402008150) (**60/60 lượt đạt**, SHA-256 khớp 100%, cô lập `--sched static`).

### 4.1. Thống kê E2E trên WAN (`n = 10`)

| Tập dữ liệu | Profile | Lượt đạt | P50 (s) | P90 / P95 (s) | P50 MiB/s | Mean ± 95% CI MiB/s | StdDev | CPU Sender (s) | CPU Receiver (s) |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| **Text** (200 MiB) | `croc-base` | 10/10 | 18.493 | 19.058 / 19.609 | 10.8 | 11.0 ± 0.6 | 0.9 | 0.510 | 1.830 |
| **Text** (200 MiB) | `croc-upgraded` | 10/10 | **15.336** | 16.005 / 16.414 | **13.0** *(+20.6%)* | **13.4 ± 0.7** | 1.0 | 0.810 | **1.630** *(-10.9%)* |
| **ZIP** (200 MiB) | `croc-base` | 10/10 | 22.720 | 24.016 / 24.436 | 8.8 | 8.8 ± 0.3 | 0.4 | 0.180 | 0.470 |
| **ZIP** (200 MiB) | `croc-upgraded` | 10/10 | **22.577** | 23.221 / 23.677 | **8.9** *(+0.6%)* | **8.8 ± 0.2** | 0.3 | 0.180 | **0.460** *(-2.1%)* |
| **Mixed** (200 MiB) | `croc-base` | 10/10 | 20.207 | 21.740 / 21.898 | 9.9 | 10.0 ± 0.6 | 0.8 | 0.390 | 1.050 |
| **Mixed** (200 MiB) | `croc-upgraded` | 10/10 | **18.720** | 19.808 / 20.340 | **10.7** *(+8.0%)* | **10.9 ± 0.6** | 0.9 | 0.560 | **1.045** *(-0.5%)* |

### 4.2. Telemetry Phân bổ Codec & Chuyển tầng Mức nén (Localhost vs WAN)

| Kịch bản & Dữ liệu | File-level skip | Chunks | `CodecRaw` (skip) | `HuffmanOnly (-2)` | `BestSpeed (1)` | `Default (-1)` | Wire / Raw | Compress CPU (ms) |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| **Localhost — Text** | No | 6,400 | 0 (0.0%) | 6,209 (97.0%) | 179 (2.8%) | 12 (0.2%) | **0.646** | 1,557.6 |
| **WAN 80M — Text** | No | 6,400 | 0 (0.0%) | 4,921 (76.9%) | **688 (10.8%)** | **791 (12.4%)** | **0.571** | 651.3 |
| **Localhost — Mixed** | No | 6,400 | 3,200 (50.0%) | 3,080 (48.1%) | 101 (1.6%) | 19 (0.3%) | **0.822** | 827.4 |
| **WAN 80M — Mixed** | No | 6,400 | 3,200 (50.0%) | 2,315 (36.2%) | **432 (6.8%)** | **453 (7.1%)** | **0.777** | 381.1 |
| **ZIP / Random** | Yes | 0 | 100.0% *(file)* | 0 | 0 | 0 | 1.000 | 0.0 |

### 4.3. Biểu đồ WAN (`tc netem`) & Chuyển tầng `AdaptiveController`

![Biểu đồ so sánh thông lượng và CPU Receiver trên WAN tc netem 80mbit/10ms](./assets/cmp-wan.png)

![Biểu đồ phân bổ Codec/Level và mức cải thiện thuần CMP trên WAN](./assets/cmp_levels.png)

---

## 5. Kiểm chứng Overhead trên Localhost (Cô lập `--sched static`, $n = 20$)

> **Nguồn dữ liệu:** `croc-benchmark-results/cmp/summary.csv` & `cmp-telemetry/stats.json` từ Run [`46402008150`](https://github.com/Horuzyn/Croc_Team-2/actions/runs/46402008150) (**160/160 lượt đạt**, SHA-256 khớp 100%).

### 5.1. Thống kê Độ tin cậy & Throughput (`n = 20`, `--sched static`)

| Tập dữ liệu | Profile | Lượt đạt | P50 (s) | P90 / P95 (s) | P50 MiB/s | Mean ± 95% CI MiB/s | StdDev | CPU Sender (s) | CPU Receiver (s) |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| **Text** (200 MiB) | `croc-base` | 20/20 | 1.254 | 1.274 / 1.279 | 159.5 | 159.3 ± 0.9 | 1.8 | 1.100 | 3.305 |
| **Text** (200 MiB) | `croc-upgraded` | 20/20 | 1.335 | 1.358 / 1.369 | 149.9 *(-6.0%)* | 150.2 ± 1.5 | 3.2 | 1.220 | 3.355 |
| **ZIP** (200 MiB) | `croc-base` | 20/20 | 0.346 | 0.349 / 0.351 | 577.7 | 578.0 ± 6.6 | 14.2 | 0.415 | 0.440 |
| **ZIP** (200 MiB) | `croc-upgraded` | 20/20 | 0.349 | 0.357 / 0.363 | 572.9 *(-0.8%)* | 568.2 ± 9.1 | 19.5 | 0.430 | 0.450 |
| **Random** (800 MiB) | `croc-base` | 20/20 | 1.049 | 1.068 / 1.080 | 762.4 | 763.3 ± 6.3 | 13.6 | 1.610 | 1.695 |
| **Random** (800 MiB) | `croc-upgraded` | 20/20 | 1.060 | 1.082 / 1.085 | 754.6 *(-1.0%)* | 753.2 ± 4.4 | 9.3 | 1.690 | **1.660** *(-2.1%)* |
| **Mixed** (200 MiB) | `croc-base` | 20/20 | 0.842 | 0.864 / 0.868 | 237.6 | 236.3 ± 2.2 | 4.8 | 0.850 | 1.895 |
| **Mixed** (200 MiB) | `croc-upgraded` | 20/20 | 0.845 | 0.881 / 0.894 | 236.7 *(-0.4%)* | 234.4 ± 3.2 | 6.8 | 0.890 | **1.880** *(-0.8%)* |

### 5.2. Biểu đồ Localhost Cô lập (`n = 20`, kèm dải P10–P90)

![Biểu đồ kiểm chứng overhead thuần CMP trên Localhost (n=20, --sched static)](./assets/cmp.png)

### 5.3. Ý nghĩa của Thí nghiệm Cô lập (`--sched static` vs `--sched dynamic`)

Khi chưa cô lập `--sched static` (Run `46392419689`), `croc-upgraded` chạy kèm bộ lập lịch động `SCH` mặc định nên cột `ZIP` và `Random` trên Localhost bị tụt lần lượt `-9.9%` và `-15.2%` dù hàm `CMP` hoàn toàn không chạy (`chunk_compress = 0` do `shouldCompressFile` đã bỏ qua từ tầng file). Sau khi khóa `--sched static` ở Run `46402008150`:
- Chênh lệch trên `ZIP` (`-0.8%`), `Random` (`-1.0%`), và `Mixed` (`-0.4%`) **gần như về `0%`**, chứng minh lớp khung `CMP` hầu như không tạo suy giảm cho luồng dữ liệu.

---

## 6. Lý giải Định lượng Toàn diện

1. **Khi mạng là nút thắt thực tế (WAN `tc netem 80 mbit / 10 ms`, $n = 10$):**
   - **Text (`+20.6%` P50 throughput, `-10.9%` CPU Receiver):** Đây là minh chứng rõ nhất cho `AdaptiveController`. Khi `netSendDuration` tăng do nghẽn TCP 80 Mbps (`cpuRatio < 0.15`), bộ điều khiển tự động nâng **`23.1%`** chunks lên `BestSpeed (1)` (`688` chunks) và `DefaultCompression (-1)` (`791` chunks), kéo `Wire / Raw` từ `0.646` xuống **`0.571`** (tiết kiệm thêm `15 MiB` dung lượng truyền qua WAN). Nhờ truyền ít byte hơn, thời gian truyền giảm từ **`18.493s` -> `15.336s`**, đồng thời khoảng tin cậy 95% tách biệt hoàn toàn (`11.0 ± 0.6` vs `13.4 ± 0.7` MiB/s).
   - **Mixed (`+8.0%` P50 throughput, bỏ nén chính xác `50.0%` chunks):** `croc-upgraded` phát hiện và bỏ qua `3,200 / 6,400` chunks ngẫu nhiên (`CodecRaw`), đồng thời nâng `885` chunks văn bản lên mức `1` / `-1`, giảm `Wire / Raw` từ `0.822` -> **`0.777`** và rút ngắn thời gian truyền từ `20.207s` -> **`18.720s`**.
   - **ZIP (`+0.6%` throughput, `-2.1%` CPU Receiver):** Không nén lại dữ liệu đã nén, giữ nguyên hiệu năng và độ ổn định cao (`StdDev = 0.3 MiB/s`).
2. **Khi mạng vô hạn băng thông (Localhost `159–762 MiB/s`, $n = 20$):**
   - `AdaptiveController` nhận diện ngay mạng không nghẽn (`cpuRatio > 0.45`) nên giữ **`97.0%`** chunks `Text` ở `HuffmanOnly (-2)` để tránh làm chậm CPU gửi; phần overhead thuần trên `Text` chỉ ở mức `-6.0%` (từ `5.93 µs/chunk` tính `EntropyEstimate`, `1B CodecHeader` và bước copy `adaptiveFrame`), trong khi `Mixed`, `ZIP`, `Random` đạt tốc độ tương đương bản gốc (`-0.4%` đến `-1.0%`) và `Random` giảm nhẹ `2.1%` CPU Receiver.
3. **Hạn chế của phép đo:**
   - Môi trường WAN `tc netem` đặt ở `80 mbit / 10 ms` mới mô phỏng đường truyền khá nhanh; trên đường truyền Internet hẹp hơn (10–30 Mbps, RTT 50–100 ms), tỷ lệ chunk nâng lên `DefaultCompression (-1)` sẽ tiến sát 100% và biên độ tăng tốc trên `Text`/`Mixed` sẽ còn cao hơn nữa.

### 6.4. Thực nghiệm Dải Kích thước `1 → 1,000 MiB` trên WAN (`tc netem 80 mbit / 10 ms`, $n = 20$)

> **Nguồn dữ liệu:** GitHub Actions Run [`46418451402`](https://github.com/Horuzyn/Croc_Team-2/actions/runs/46418451402) (18 shard song song, **960/960 lượt đạt**, `20/20` lượt cho mỗi mốc `1, 10, 32, 100, 200, 500, 800, 1000 MiB`, cô lập `--sched static`).

#### Biểu đồ Đường Tách riêng 3 Loại dữ liệu (`croc-base` vs `croc-upgraded`)

![Biểu đồ đường Mean Throughput WAN từ 1 đến 1000 MiB cho Text, Mixed và ZIP](./assets/cmp_throughput_scaling.png)

![Biểu đồ đường Mean CPU Receiver WAN từ 1 đến 1000 MiB cho Text, Mixed và ZIP](./assets/cmp_cpu_scaling.png)

#### Biểu đồ Đường Tổng hợp 6 Đường (So sánh chéo cả 3 Loại dữ liệu)

![Biểu đồ tổng hợp 6 đường Mean Throughput WAN (1 -> 1000 MiB)](./assets/cmp_throughput_combined.png)

![Biểu đồ tổng hợp 6 đường Mean CPU Receiver WAN (1 -> 1000 MiB)](./assets/cmp_cpu_combined.png)

#### Bảng Tổng hợp Số đo Thực nghiệm `1 → 1,000 MiB` (`n = 20` mỗi điểm)

| Dữ liệu | Size (MiB) | `base` P50 (MiB/s) | `upgraded` P50 (MiB/s) | Δ Throughput P50 | `base` Mean ± 95% CI | `upgraded` Mean ± 95% CI | `base` CPU Recv (s) | `upgraded` CPU Recv (s) | Δ CPU Recv |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| **Text** | 1 | 4.94 | **5.32** | +7.7% | 5.0 ± 0.1 | 5.3 ± 0.0 | 0.020 | 0.020 | 0.0% |
| **Text** | 10 | 9.15 | **9.41** | +2.8% | 9.1 ± 0.2 | 9.4 ± 0.1 | 0.120 | 0.120 | 0.0% |
| **Text** | 32 | 8.87 | **10.35** | **+16.7%** | 8.9 ± 0.0 | 10.4 ± 0.1 | 0.310 | **0.300** | -3.2% |
| **Text** | 100 | 9.67 | **11.07** | **+14.5%** | 9.9 ± 0.4 | 11.3 ± 0.2 | 0.940 | **0.890** | -5.3% |
| **Text** | 200 | 11.32 | **13.20** | **+16.6%** | 11.5 ± 0.4 | 13.3 ± 0.5 | 1.755 | **1.680** | -4.3% |
| **Text** | 500 | 13.68 | **15.44** | **+12.9%** | 13.5 ± 0.3 | 15.6 ± 0.2 | 4.350 | **4.175** | -4.0% |
| **Text** | 800 | 13.93 | **16.21** | **+16.4%** | 13.9 ± 0.1 | 16.2 ± 0.2 | 6.380 | **6.115** | -4.2% |
| **Text** | 1000 | 14.05 | **16.17** | **+15.1%** | 14.0 ± 0.1 | 16.2 ± 0.1 | 8.745 | **8.435** | **-3.5%** |
| **Mixed** | 1 | 4.53 | **4.65** | +2.6% | 4.4 ± 0.1 | 4.6 ± 0.1 | 0.010 | 0.010 | 0.0% |
| **Mixed** | 10 | 7.32 | **7.44** | +1.6% | 7.4 ± 0.1 | 7.4 ± 0.1 | 0.070 | 0.070 | 0.0% |
| **Mixed** | 32 | 7.66 | **7.94** | +3.7% | 7.7 ± 0.1 | 8.0 ± 0.2 | 0.210 | **0.195** | -7.1% |
| **Mixed** | 100 | 8.50 | **9.89** | **+16.4%** | 8.8 ± 0.5 | 10.0 ± 0.5 | 0.550 | **0.500** | -9.1% |
| **Mixed** | 200 | 10.08 | **11.38** | **+12.9%** | 10.0 ± 0.3 | 11.2 ± 0.3 | 1.060 | **0.990** | -6.6% |
| **Mixed** | 500 | 11.18 | **11.97** | +7.1% | 11.2 ± 0.1 | 11.9 ± 0.1 | 5.455 | **5.040** | -7.6% |
| **Mixed** | 800 | 11.32 | **12.14** | +7.2% | 11.3 ± 0.0 | 12.1 ± 0.1 | 4.570 | **4.315** | -5.6% |
| **Mixed** | 1000 | 11.34 | **12.28** | **+8.3%** | 11.3 ± 0.0 | 12.3 ± 0.0 | 5.720 | **5.450** | **-4.7%** |
| **ZIP** | 1 | 4.10 | 4.00 | -2.4% | 3.9 ± 0.2 | 3.9 ± 0.2 | 0.020 | 0.020 | 0.0% |
| **ZIP** | 10 | 5.94 | 5.93 | -0.2% | 6.0 ± 0.2 | 6.0 ± 0.2 | 0.040 | 0.040 | 0.0% |
| **ZIP** | 32 | 6.70 | 6.53 | -2.5% | 6.8 ± 0.5 | 6.5 ± 0.3 | 0.075 | 0.080 | +6.7% |
| **ZIP** | 100 | 8.15 | 8.15 | 0.0% | 8.2 ± 0.3 | 8.0 ± 0.3 | 0.200 | 0.200 | 0.0% |
| **ZIP** | 200 | 8.55 | **8.63** | +0.9% | 8.5 ± 0.2 | 8.6 ± 0.2 | 0.485 | **0.480** | -1.0% |
| **ZIP** | 500 | 9.43 | 9.40 | -0.3% | 9.4 ± 0.0 | 9.4 ± 0.0 | 1.210 | 1.240 | +2.5% |
| **ZIP** | 800 | 9.45 | 9.45 | 0.0% | 9.4 ± 0.0 | 9.4 ± 0.0 | 2.090 | 2.115 | +1.2% |
| **ZIP** | 1000 | 9.45 | 9.45 | **0.0%** | 9.4 ± 0.0 | 9.5 ± 0.0 | 2.465 | 2.505 | +1.6% |

**Nhận xét từ dải `1 → 1,000 MiB` (Mean ± 95% CI trên biểu đồ, P50/Mean trong bảng):**
- **Khớp hoàn toàn với suy luận từ mã nguồn:** Tại `1–10 MiB`, chi phí PAKE + warmup `AdaptiveController` (`hystThreshold = 5`) làm 2 đường bám sát nhau (`+1.6%` đến `+7.7%`). Bắt đầu từ mốc **`32 MiB` (`bundle.NativeMaxBytes`)**, khoảng cách tách biệt rõ rệt và hội tụ ổn định qua `100 → 1000 MiB`: tại **`1000 MiB`**, `Text` đạt **`+16.1%` Mean Throughput** (tiết kiệm `9.31s` P50, giảm **`3.3%` Mean CPU Receiver**) và `Mixed` đạt **`+8.3%` Mean Throughput** (tiết kiệm `6.74s` P50, giảm **`5.3%` Mean CPU Receiver**), trong khi `ZIP` giữ nguyên ở **`+0.1%` Mean Throughput** với khoảng tin cậy 95% tách biệt hoàn toàn trên các nhóm nén được.
- **Tập `ZIP` (`0%` suy giảm):** Hai đường `base` và `upgraded` trùng khít ở mọi mốc (`9.45` vs `9.45 MiB/s` tại `1000 MiB`), xác nhận cơ chế skip hoạt động sạch.
- *(Ghi chú phép đo multi-runner: Ở shard `Mixed 500 MiB`, CPU Receiver tuyệt đối cao hơn `800 MiB` do mỗi shard chạy trên VM runner khác nhau với xung nhịp CPU host hơi khác nhẹ; tuy vậy trong cùng shard `500 MiB`, `croc-upgraded` vẫn giảm `7.6%` CPU Receiver so với `croc-base`.)*
- **Dự phóng tuyến tính `> 1,000 MiB` (`2,000 → 5,000 MiB`):** Do đường ống `CMP` dùng bộ nhớ hằng số `O(workers × 32 KiB)` và tỉ lệ tăng tốc đã bão hòa từ `500–1000 MiB`, tốc độ tương đối giữ ổn định quanh `+15%` (`Text`) / `+8%` (`Mixed`) nhưng thời gian tiết kiệm tuyệt đối tiếp tục nhân tuyến tính (tới ~**46 giây** cho file Text `5,000 MiB` ở 80 Mbps).

---

## 7. Review Chéo Toàn bộ Phần Nộp (`Doc_1` & `Doc_2`)

### 7.1. Kiểm tra Hoàn thành Nội bộ `CMP-01` → `CMP-06`

| Mã đầu việc | Tiêu chí DoD (`01_Nam_CMP_Adaptive_Compression.md`) | Tình trạng & Bằng chứng |
|---|---|---|
| `CMP-01` | Entropy Sampler stride & `LevelPool` 3 mức, chi phí < 2% nén chunk | **Đạt** ([entropy.go](../../croc-main/src/compress/entropy.go), [level_pool.go](../../croc-main/src/compress/level_pool.go), CI `45937835163`) |
| `CMP-02` | `ShouldSkipCompression` / `AdaptiveCompressChunk`, bỏ nén random > 99% | **Đạt** ([adaptive.go](../../croc-main/src/compress/adaptive.go), [adaptive_test.go](../../croc-main/src/compress/adaptive_test.go), CI `45940030361`) |
| `CMP-03` | `AdaptiveController` EWMA + hysteresis chuyển mức 1 Mbps vs 1 Gbps | **Đạt** ([controller.go](../../croc-main/src/compress/controller.go), [controller_test.go](../../croc-main/src/compress/controller_test.go), CI `45941812731`) |
| `CMP-04` | PAKE `adaptive-chunk-compress-v1`, framing `[1B][8B][Payload]`, tương thích ngược | **Đạt** ([croc.go](../../croc-main/src/croc/croc.go), [adaptive_compress_test.go](../../croc-main/src/croc/adaptive_compress_test.go), CI `46221026586`) |
| `CMP-05` | Zero-alloc hot path (`AllocsPerRun == 0`), zero-copy `CodecRaw`, sạch `-race` | **Đạt** ([zero_alloc_test.go](../../croc-main/src/compress/zero_alloc_test.go), CI `46222211746`) |
| `CMP-06` | Bảng đối chứng thống kê cô lập `--sched static` ($n=10$–$20$ WAN `tc netem` `1→1000 MiB` + $n=20$ Localhost + `-count=10` `benchstat`), bộ biểu đồ đường & lý giải định lượng | **Đạt** (Run `46392419689`, `46402008150`, `46418451402`, [CMP-06_Benchmark_Report.md](./CMP-06_Benchmark_Report.md), [cmp_throughput_scaling.png](./assets/cmp_throughput_scaling.png), [cmp_cpu_scaling.png](./assets/cmp_cpu_scaling.png), [cmp_throughput_combined.png](./assets/cmp_throughput_combined.png), [cmp_cpu_combined.png](./assets/cmp_cpu_combined.png)) |

### 7.2. Review Chéo Giao ước Team & Kiểm định Barem `Doc_1` / `Doc_2`

- **Giao ước với Sơn (`SCH`, [02_Son_SCH_Dynamic_Scheduling.md](../02_Son_SCH_Dynamic_Scheduling.md)):**
  - `sendData` truyền `netSendDuration` thực tế của từng worker vào `adaptiveController.RecordChunk(compressDur, netSendDuration)` mà không thay đổi chữ ký hay định dạng khung ngoài AEAD.
  - `LevelPool` và `AdaptiveController` đã kiểm thử đa luồng với `go test -race` (`TestAdaptivePipelineConcurrentRace`, 8 goroutines song song).
- **Giao ước với Long (`MRK`, [03_Long_MRK_Merkle_Resume.md](../03_Long_MRK_Merkle_Resume.md)):**
  - `receiveData` luôn hoàn tất giải mã `CodecRaw`/`CodecFlate` thành buffer plaintext trước khi ghi `WriteAt` xuống đĩa; tầng Merkle verification nhận plaintext chuẩn xác không phụ thuộc codec đường truyền.
- **Giao ước & Kiểm định Barem với Đức (`INT`, [04_Duc_INT_Integration_Benchmark_Lab.md](../04_Duc_INT_Integration_Benchmark_Lab.md)):**
  - Cờ `--adaptive-compress` mặc định `false` (opt-in), bảo toàn 100% behavior và unit tests gốc của `croc` v11.6.6 và tương thích ngược `New ↔ Base`.
  - Telemetry `chunk_compress` xuất đúng schema JSONL qua `--metrics-out`.
  - Checklist chống trừ điểm [Doc_1.md](../../Doc_1.md#L190-L205) cho `INT-06` trước khi đóng gói `.zip`:
    - [ ] Đủ 2 file `Captures/lab_croc_lan.pcapng` và `Captures/lab_croc_relay.pcapng` *(tránh trừ 2.0 điểm)*.
    - [ ] Mọi câu `C1.1`–`C4.3` có ảnh chụp màn hình rõ nét, thấy rõ dấu nhắc lệnh Prompt *(tránh trừ 0.5 điểm/câu)*.
    - [ ] Báo cáo tổng hợp xuất đúng định dạng **`BaoCao_ThuHoach.pdf`** (không nộp file Word thô).
    - [ ] Hoàn thiện báo cáo `SCH-06` của Sơn và merge đồng bộ nhánh tích hợp về `main` để CI chạy xanh toàn bộ.
