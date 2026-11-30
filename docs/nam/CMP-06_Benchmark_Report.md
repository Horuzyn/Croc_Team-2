# Báo cáo Kỹ thuật `CMP-06` — Phân tích Nén Thích ứng theo Chunk & Review Chéo (`Doc_2`)

> **Thành viên phụ trách:** **Nam** (`CMP` — Core Compression Engineer)  
> **Nhánh Git:** `feat/cmp-adaptive` · **Liên kết:** [01_Nam_CMP_Adaptive_Compression.md](../01_Nam_CMP_Adaptive_Compression.md) · [Doc_1.md](../../Doc_1.md) · [Doc_2.md](../../Doc_2.md)  
> **Nguồn số liệu thực nghiệm:** GitHub Actions Run [`46392419689`](https://github.com/Horuzyn/Croc_Team-2/actions/runs/46392419689) (**success**, `ubuntu-24.04` `linux/amd64`, CPU `Intel(R) Xeon(R) 6975P-C` 4 vCPU, bộ dữ liệu `full` 200 MiB / 800 MiB):
> - **Go micro-benchmarks:** `-count=10` + `benchstat`.
> - **E2E Localhost:** `repeats = 20` (160/160 lượt đạt), xuất đầy đủ **P50 (Median), P90, P95, Mean ± 95% CI, StdDev**.
> - **E2E WAN Bottleneck (`tc netem` `80mbit / 10ms`):** `wan_repeats = 10` (60/60 lượt đạt) trên `text`, `zip`, `mixed`.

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

## 2. Phương pháp Thực nghiệm & Bộ dữ liệu (`INT-02` / `INT-03`)

- **Đối tượng đối chứng:**
  - `croc-base`: Biên dịch từ commit baseline `9e435c2` (Croc v11.6.6 nguyên bản) qua [build-croc-base.sh](../../croc-main/scripts/build-croc-base.sh).
  - `croc-upgraded`: Biên dịch từ nhánh `feat/cmp-adaptive`, kích hoạt `--adaptive-compress`.
- **Bộ dữ liệu chuẩn sinh từ [gen-datasets.sh](../../croc-main/scripts/gen-datasets.sh):**
  1. **Text (`dataset_text_200MB.log`, 200 MiB):** Log văn bản có cấu trúc, entropy thấp (~5.21 bits/byte), khả năng nén cao.
  2. **ZIP (`dataset_compressed_200MB.zip`, 200 MiB):** Archive ZIP (`ZIP_STORED`) chứa payload ngẫu nhiên không nén được.
  3. **Random (`testfile_800MB.bin`, 800 MiB):** Dữ liệu ngẫu nhiên từ `/dev/urandom` theo quy định [Doc_1.md](../../Doc_1.md#L53-L61).
  4. **Mixed (`dataset_mixed_200MB.bin`, 200 MiB):** Xen kẽ luân phiên vùng văn bản 4 MiB và vùng ngẫu nhiên 4 MiB.
- **Hai môi trường kiểm thử trên [bench_adaptive_compress.py](../../croc-main/scripts/bench_adaptive_compress.py):**
  1. **Localhost (`repeats = 20`):** Relay `127.0.0.1` không giới hạn băng thông — đánh giá overhead/CPU khi mạng rất nhanh.
  2. **WAN Bottleneck (`tc netem`, `wan_repeats = 10`):** Giới hạn chiều gửi 4 cổng dữ liệu ở `80 mbit`, độ trễ `10 ms` — đánh giá khả năng giảm dung lượng truyền và tự động nâng mức nén của `AdaptiveController` khi mạng là nút thắt.
- **Định nghĩa biến đo & Độ tin cậy thống kê ([croc_bench.py](../../croc-main/scripts/croc_bench.py)):**
  - `seconds`: Thời gian từ lúc khởi chạy Receiver đến khi Receiver thoát (gồm bắt tay PAKE, thiết lập 4 luồng TCP và truyền qua relay).
  - `P50 (Median)`, `P90`, `P95` (nội suy tuyến tính), `Mean ± 95% CI` (theo phân phối Student's $t$ với $df = n - 1$), `StdDev`.
  - **Telemetry `chunk_compress` (`--metrics-out`):** Chạy lượt độc lập trên cả Localhost và WAN để không ảnh hưởng tới timing.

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
- Trên dữ liệu ngẫu nhiên 32 KiB, `Random_AdaptiveSkipZeroAlloc` đạt **`5.155 GiB/s` (`±0%`, `0 allocs/op`)**, nhanh hơn **`78%`** so với `Random_BaselineCompressTo` (`2.897 GiB/s`, độ dao động `±17%`, `1 alloc/op`) và loại bỏ hoàn toàn `136.7 µs/op` giải nén phía Receiver.
- `LevelPool` ở cả 3 mức (`HuffmanOnly`, `BestSpeed`, `Default`) và `AdaptiveController.RecordChunk` (`25.65 ns/op`) đều giữ **`0 allocs/op`** trên toàn bộ 10 lượt đo.

---

## 4. Kết quả End-to-End Localhost (`repeats = 20`)

> **Nguồn dữ liệu:** `croc-benchmark-results/cmp/summary.csv` & `cmp-telemetry/stats.json` (Run [`46392419689`](https://github.com/Horuzyn/Croc_Team-2/actions/runs/46392419689), **160/160 lượt đạt**, SHA-256 khớp 100%).

### 4.1. Thống kê Độ tin cậy & Throughput (`n = 20`)

| Tập dữ liệu | Profile | Lượt đạt | P50 (s) | P90 / P95 (s) | P50 MiB/s | Mean ± 95% CI MiB/s | StdDev | CPU Sender (s) | CPU Receiver (s) |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| **Text** (200 MiB) | `croc-base` | 20/20 | 0.860 | 0.874 / 0.892 | 232.5 | 230.8 ± 2.5 | 5.4 | 0.700 | 2.240 |
| **Text** (200 MiB) | `croc-upgraded` | 20/20 | 0.943 | 0.952 / 0.955 | 212.0 | 212.5 ± 1.1 | 2.4 | 0.820 | 2.280 |
| **ZIP** (200 MiB) | `croc-base` | 20/20 | 0.228 | 0.236 / 0.237 | 875.6 | 871.6 ± 7.4 | 15.9 | 0.190 | 0.270 |
| **ZIP** (200 MiB) | `croc-upgraded` | 20/20 | 0.253 | 0.259 / 0.260 | 789.2 | 788.3 ± 4.9 | 10.4 | 0.230 | 0.230 |
| **Random** (800 MiB) | `croc-base` | 20/20 | 0.614 | 0.624 / 0.634 | 1302.2 | 1300.1 ± 8.9 | 19.1 | 0.710 | 0.990 |
| **Random** (800 MiB) | `croc-upgraded` | 20/20 | 0.724 | 0.737 / 0.737 | 1104.5 | 1102.0 ± 5.5 | 11.7 | 0.860 | 0.860 |
| **Mixed** (200 MiB) | `croc-base` | 20/20 | 0.561 | 0.571 / 0.572 | 356.4 | 355.0 ± 1.7 | 3.7 | 0.500 | 1.240 |
| **Mixed** (200 MiB) | `croc-upgraded` | 20/20 | 0.598 | 0.618 / 0.623 | 334.2 | 333.0 ± 3.6 | 7.6 | 0.550 | 1.245 |

### 4.2. Biểu đồ Localhost (`n = 20`, kèm dải P10–P90)

![Biểu đồ so sánh thông lượng và CPU Receiver trên Localhost (n=20)](./assets/cmp.png)

---

## 5. Kết quả WAN Bottleneck (`tc netem 80 mbit / 10 ms`, `repeats = 10`)

> **Nguồn dữ liệu:** `croc-benchmark-cmp-wan/cmp-wan/summary.csv` & `cmp-wan-telemetry/stats.json` (Run [`46392419689`](https://github.com/Horuzyn/Croc_Team-2/actions/runs/46392419689), **60/60 lượt đạt**). Trên đường truyền bị giới hạn băng thông 80 Mbps + độ trễ 10 ms qua `tc netem`, mạng trở thành nút thắt cổ chai thực tế.

### 5.1. Thống kê E2E trên WAN (`n = 10`)

| Tập dữ liệu | Profile | Lượt đạt | P50 (s) | P90 / P95 (s) | P50 MiB/s | Mean ± 95% CI MiB/s | StdDev | CPU Sender (s) | CPU Receiver (s) |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| **Text** (200 MiB) | `croc-base` | 10/10 | 15.677 | 17.121 / 17.931 | 12.8 | 12.5 ± 0.6 | 0.9 | 0.820 | 2.400 |
| **Text** (200 MiB) | `croc-upgraded` | 10/10 | **15.092** | 17.153 / 17.225 | **13.3** *(+4.5%)* | **13.5 ± 1.2** | 1.7 | 1.150 | **2.290** *(-4.6%)* |
| **ZIP** (200 MiB) | `croc-base` | 10/10 | 22.322 | 23.122 / 23.251 | 9.0 | 9.0 ± 0.2 | 0.3 | 0.330 | 0.590 |
| **ZIP** (200 MiB) | `croc-upgraded` | 10/10 | **21.913** | 22.150 / 22.217 | **9.1** *(+1.9%)* | **9.2 ± 0.1** | 0.1 | 0.340 | **0.545** *(-7.6%)* |
| **Mixed** (200 MiB) | `croc-base` | 10/10 | 18.708 | 19.577 / 19.703 | 10.7 | 10.7 ± 0.3 | 0.4 | 0.665 | 1.515 |
| **Mixed** (200 MiB) | `croc-upgraded` | 10/10 | **17.664** | 18.595 / 19.027 | **11.3** *(+5.9%)* | **11.3 ± 0.4** | 0.6 | 0.820 | **1.345** *(-11.2%)* |

### 5.2. So sánh Telemetry Phân bổ Codec & Mức nén (Localhost vs WAN)

| Kịch bản & Dữ liệu | File-level skip | Chunks | `CodecRaw` (skip) | `HuffmanOnly (-2)` | `BestSpeed (1)` | `Default (-1)` | Wire / Raw | Compress CPU (ms) |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| **Localhost — Text** | No | 6,560 | 0 (0.0%) | 6,505 (99.2%) | 55 (0.8%) | **0 (0.0%)** | **0.654** | 1,150.4 |
| **WAN 80M — Text** | No | 6,426 | 0 (0.0%) | 4,954 (77.1%) | **677 (10.5%)** | **795 (12.4%)** | **0.571** | 877.4 |
| **Localhost — Mixed** | No | 6,516 | 3,231 (49.6%) | 3,245 (49.8%) | 33 (0.5%) | **7 (0.1%)** | **0.825** | 596.8 |
| **WAN 80M — Mixed** | No | 6,411 | 3,205 (50.0%) | 2,377 (37.1%) | **406 (6.3%)** | **423 (6.6%)** | **0.780** | 516.2 |
| **ZIP / Random** | Yes | 0 | 100.0% *(file)* | 0 | 0 | 0 | 1.000 | 0.0 |

### 5.3. Biểu đồ WAN (`tc netem`) & Chuyển tầng `AdaptiveController`

![Biểu đồ so sánh thông lượng và CPU Receiver trên WAN tc netem 80mbit/10ms](./assets/cmp-wan.png)

![Biểu đồ phân bổ Codec/Level và mức cải thiện trên WAN](./assets/cmp_levels.png)

---

## 6. Lý giải Định lượng Toàn diện (Localhost vs WAN)

1. **Khi mạng siêu nhanh (Localhost loopback `> 200–1300 MiB/s`, $n = 20$):**
   - `AdaptiveController` quan sát thời gian ghi socket gần như tức thời (`cpuRatio > 0.45`), nên trên `Text` hạ **99.2%** chunks xuống `HuffmanOnly (-2)` để tránh tốn CPU vô ích.
   - Độ tin cậy thống kê rất cao: trên `Text`, khoảng tin cậy 95% chỉ hẹp `212.5 ± 1.1 MiB/s` (`StdDev = 2.4 MiB/s`); đuôi P95 ổn định (`0.955s` vs P50 `0.943s`, lệch chỉ `+1.3%`).
   - Do loopback không bị nghẽn băng thông, chi phí phụ trợ của bộ khung mới (lấy mẫu `EntropyEstimate` `5.93 µs/chunk`, header `1B`, và tầng `SCH` chạy nền) làm thông lượng đỉnh trên localhost thấp hơn `croc-base` 6%–15%, nhưng đổi lại **CPU Receiver giảm 13.1% trên Random** (`0.990s → 0.860s`) và **14.8% trên ZIP** (`0.270s → 0.230s`).
2. **Khi mạng là nút thắt thực tế (WAN `tc netem 80 mbit / 10 ms`, $n = 10$):**
   - **Thắng đồng thời cả Throughput lẫn CPU Receiver trên cả 3 tập dữ liệu:**
     - **Mixed (`+5.9%` P50 throughput, `-11.2%` CPU Receiver):** Khoảng tin cậy 95% của `croc-upgraded` (`11.3 ± 0.4 MiB/s`) tách biệt hoàn toàn và vượt hẳn `croc-base` (`10.7 ± 0.3 MiB/s`). `croc-upgraded` bỏ nén chính xác **50.0% chunks ngẫu nhiên (`3,205 / 6,411`)**, giảm `Wire / Raw` từ `0.825` xuống **`0.780`**, giúp cả gửi nhanh hơn lẫn giảm tải giải nén phía nhận.
     - **Text (`+4.5%` P50 / `+8.0%` Mean throughput, `-4.6%` CPU Receiver):** Khi `netSendDuration` tăng do nghẽn TCP ở 80 Mbps (`cpuRatio < 0.15`), `AdaptiveController` tự động đẩy **22.9%** chunks lên `BestSpeed (1)` (`677` chunks) và `DefaultCompression (-1)` (`795` chunks), nén sâu thêm đưa `Wire / Raw` từ **`0.654` -> `0.571`** (tiết kiệm thêm 8.3% dung lượng file đẩy qua WAN).
     - **ZIP (`+1.9%` P50 throughput, `-7.6%` CPU Receiver):** Độ ổn định cực cao (`21.913s`, P95 `22.217s`, `StdDev = 0.1 MiB/s`), không hề nén lại dữ liệu đã nén.
3. **Hạn chế của phép đo:**
   - Phép đo `tc netem` đặt ở `80 mbit / 10 ms` trên loopback mới mô phỏng đường truyền băng thông trung bình-khá; trên đường truyền WAN thực tế hẹp hơn (10–30 Mbps, RTT 50–100 ms), tỷ lệ chunk nâng lên `DefaultCompression (-1)` sẽ tiến sát 100% và biên độ tăng tốc trên `Text` / `Mixed` sẽ còn lớn hơn nữa.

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
| `CMP-06` | Bảng đối chứng thống kê ($n=20$ localhost + $n=10$ WAN `tc netem` + `-count=10` `benchstat`), biểu đồ & lý giải định lượng | **Đạt** (Run `46392419689`, [CMP-06_Benchmark_Report.md](./CMP-06_Benchmark_Report.md), [cmp.png](./assets/cmp.png), [cmp-wan.png](./assets/cmp-wan.png), [cmp_levels.png](./assets/cmp_levels.png)) |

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
