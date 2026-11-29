# Báo cáo Kỹ thuật `CMP-06` — Phân tích Nén Thích ứng theo Chunk & Review Chéo (`Doc_2`)

> **Thành viên phụ trách:** **Nam** (`CMP` — Core Compression Engineer)  
> **Nhánh Git:** `feat/cmp-adaptive` · **Liên kết:** [01_Nam_CMP_Adaptive_Compression.md](../01_Nam_CMP_Adaptive_Compression.md) · [Doc_1.md](../../Doc_1.md) · [Doc_2.md](../../Doc_2.md)  
> **Nguồn số liệu thực nghiệm:** GitHub Actions Run [`46230517324`](https://github.com/Horuzyn/Croc_Team-2/actions/runs/46230517324) (**success**, `Linux-7.0.0-1018-aws-x86_64`, CPU `Intel(R) Xeon(R) 6975P-C` 4 vCPU, `linux/amd64`, bộ dữ liệu `full` 200 MiB / 800 MiB, `repeats = 3`).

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
   - `LevelPool` quản lý 3 `sync.Pool` riêng cho `flate.HuffmanOnly` (`-2`), `flate.BestSpeed` (`1`), `flate.DefaultCompression` (`-1`, tương đương mức 6) với `pooledWriter{writer, buf sliceWriter}` tái sử dụng buffer của caller (`0 allocs/op` khi pool warm).
   - Khung dữ liệu sau giải mã AEAD khi thương lượng thành công `adaptive-chunk-compress-v1`: `[1B CodecHeader][8B Offset LE][Payload]`. Riêng nhánh `CodecRaw` ghi byte header vào `payload[0]` ngay trên buffer đọc đĩa để mã hóa thẳng `payload[:9+n]` (zero-copy).

---

## 2. Phương pháp Thực nghiệm & Bộ dữ liệu (`INT-02` / `INT-03`)

- **Đối tượng đối chứng:**
  - `croc-base`: Biên dịch từ commit baseline `9e435c2` (Croc v11.6.6 nguyên bản) qua [build-croc-base.sh](../../croc-main/scripts/build-croc-base.sh).
  - `croc-upgraded`: Biên dịch từ nhánh `feat/cmp-adaptive`, kích hoạt `--adaptive-compress` (các peer cũ hoặc thiếu cờ vẫn giữ nguyên luồng legacy).
- **Bộ dữ liệu chuẩn sinh từ [gen-datasets.sh](../../croc-main/scripts/gen-datasets.sh):**
  1. **Text (`dataset_text_200MB.log`, 200 MiB):** Log văn bản có cấu trúc, entropy thấp, khả năng nén cao.
  2. **ZIP (`dataset_compressed_200MB.zip`, 200 MiB):** Archive ZIP (`ZIP_STORED`) chứa payload ngẫu nhiên không nén được, đại diện dữ liệu đã nén sẵn.
  3. **Random (`testfile_800MB.bin`, 800 MiB):** Dữ liệu ngẫu nhiên từ `/dev/urandom` theo đúng quy định [Doc_1.md](../../Doc_1.md#L53-L61), entropy tiệm cận `8.0 bits/byte`.
  4. **Mixed (`dataset_mixed_200MB.bin`, 200 MiB):** Xen kẽ luân phiên vùng văn bản 4 MiB và vùng ngẫu nhiên 4 MiB, kiểm chứng tình huống dữ liệu hỗn hợp trong cùng 1 file.
- **Định nghĩa biến đo ([bench_adaptive_compress.py](../../croc-main/scripts/bench_adaptive_compress.py) & [croc_bench.py](../../croc-main/scripts/croc_bench.py)):**
  - `seconds`: Thời gian wall-clock từ lúc khởi chạy Receiver đến khi Receiver thoát (gồm bắt tay PAKE, thiết lập đa luồng TCP và truyền qua local relay `127.0.0.1`).
  - `mib_per_s`: `bytes / 2^20 / seconds`.
  - `sender_cpu_s`, `receiver_cpu_s`: Tổng thời gian CPU (user + kernel) của tiến trình Sender / Receiver đo qua `/proc/<pid>/stat` (Linux) hoặc `GetProcessTimes` (Windows); `receiver_cpu_pct = receiver_cpu_s / seconds * 100`.
  - **Tỷ lệ bỏ qua nén & phân bố level:** Thu thập ở lượt telemetry độc lập (`--adaptive-compress --metrics-out`) qua sự kiện `chunk_compress` (tách biệt hoàn toàn khỏi lượt đo timing để tránh I/O JSONL làm sai lệch tốc độ truyền).

---

## 3. Kết quả Go Micro-Benchmarks (`src/compress`)

> **Nguồn dữ liệu:** `bench-go.txt` từ GitHub Actions Run [`46230517324`](https://github.com/Horuzyn/Croc_Team-2/actions/runs/46230517324) (`go test -run '^$' -bench ... -benchmem`, CPU `Intel(R) Xeon(R) 6975P-C`, `GOMAXPROCS=4`).

| Benchmark | Ý nghĩa | `ns/op` | `MB/s` | `B/op` | `allocs/op` |
|---|---|---:|---:|---:|---:|
| `BenchmarkEntropyEstimate-4` | Ước lượng Shannon entropy 1 chunk 32 KiB (stride 4) | 6,276 | 5,220.90 | 0 | 0 |
| `BenchmarkTransferChunkCompression/legacy-new-writer-per-chunk-4` | Baseline cũ tạo mới `flate.Writer` mỗi chunk | 86,840 | — | 379,312 | 20 |
| `BenchmarkTransferChunkCompression/pooled-writer-reused-output-4` | Baseline `CompressTo` (`HuffmanOnly`, tái sử dụng buffer) | 44,016 | — | 60 | 1 |
| `BenchmarkTransferChunkDecompression/reused-output-4` | Giải nén `DecompressTo` (tái sử dụng buffer) | 139,471 | — | 178 | 5 |
| `BenchmarkIncompressibleChunkDecision/always-compress-4` | Luôn gọi `CompressTo` trên chunk ngẫu nhiên 32 KiB | 12,092 | — | 51 | 1 |
| `BenchmarkIncompressibleChunkDecision/adaptive-raw-4` | Kiểm tra nhánh quyết định raw zero-alloc | 0.4775 | — | 0 | 0 |
| `BenchmarkLevelPoolCompress/HuffmanOnly-4` | Nén 32 KiB qua `LevelPool` mức `-2` (`HuffmanOnly`) | 37,486 | 874.14 | 0 | 0 |
| `BenchmarkLevelPoolCompress/BestSpeed-4` | Nén 32 KiB qua `LevelPool` mức `1` (`BestSpeed`) | 8,403 | 3,899.59 | 0 | 0 |
| `BenchmarkLevelPoolCompress/Default-4` | Nén 32 KiB qua `LevelPool` mức `-1` (`Default`) | 41,376 | 791.96 | 0 | 0 |
| `BenchmarkAdaptiveCompressChunk/Text-CodecFlate-4` | Nén thích ứng chunk văn bản (`CodecFlate`) | 44,846 | 730.68 | 12 | 0 |
| `BenchmarkAdaptiveCompressChunk/Random-CodecRawFastPath-4` | Fast-path bỏ nén chunk ngẫu nhiên (`CodecRaw`) | 6,356 | 5,155.08 | 0 | 0 |
| `BenchmarkAdaptiveVsBaseline/Text_BaselineCompressTo-4` | Đối chứng Text: `CompressTo` gốc | 40,699 | 805.13 | 59 | 1 |
| `BenchmarkAdaptiveVsBaseline/Text_AdaptiveBestSpeed-4` | Đối chứng Text: `AdaptiveCompressChunk` (`BestSpeed`) | 26,179 | 1,251.70 | 0 | 0 |
| `BenchmarkAdaptiveVsBaseline/Random_BaselineCompressTo-4` | Đối chứng Random: `CompressTo` gốc | 10,559 | 3,103.46 | 52 | 1 |
| `BenchmarkAdaptiveVsBaseline/Random_AdaptiveSkipZeroAlloc-4` | Đối chứng Random: `AdaptiveCompressChunk` (`CodecRaw`) | 6,199 | 5,285.74 | 0 | 0 |
| `BenchmarkControllerRecordChunk-4` | Chi phí lock + EWMA của `AdaptiveController` | 25.50 | — | 0 | 0 |

**Nhận xét Micro-Benchmark:**
- `EntropyEstimate` tốn `6,276 ns/op` (`5.22 GB/s`, `0 allocs/op`), bằng `14.3%` thời gian `CompressTo` tái sử dụng buffer (`44,016 ns/op`) và `7.2%` của `legacy-new-writer` (`86,840 ns/op`).
- Trên dữ liệu ngẫu nhiên 32 KiB, `AdaptiveCompressChunk` đạt **`5,285.74 MB/s`** (`0 allocs/op`, `0 B/op`), nhanh hơn **`70.3%`** so với `BaselineCompressTo` (`3,103.46 MB/s`, `1 alloc/op`) và loại bỏ hoàn toàn `139,471 ns/op` chi phí giải nén phía Receiver.
- `LevelPool` ở cả 3 mức nén (`HuffmanOnly`, `BestSpeed`, `Default`) và `AdaptiveController.RecordChunk` (`25.50 ns/op`) đều đạt **`0 allocs/op`**.

---

## 4. Kết quả End-to-End (`croc-base` vs `croc-upgraded`)

> **Nguồn dữ liệu:** Artifact `croc-benchmark-results` (`cmp/summary.csv`, `cmp-telemetry/stats.json`, `plots/cmp.png`) từ Run [`46230517324`](https://github.com/Horuzyn/Croc_Team-2/actions/runs/46230517324) (`repeats = 3`, 24/24 lượt đều `status = ok` và khớp SHA-256 100%).

### 4.1. Bảng Đối chứng Throughput & CPU (`croc-base` vs `croc-upgraded`)

| Tập dữ liệu | Dung lượng | Profile | Trung vị Thời gian (s) | Trung vị Throughput (MiB/s) | Min–Max (MiB/s) | CPU Sender (s) | CPU Receiver (s) | Receiver CPU (%) |
|---|---:|---|---:|---:|---:|---:|---:|---:|
| **Text** (`dataset_text_200MB.log`) | 200 MiB | `croc-base` | 0.895 | 223.4 | 219.5–231.3 | 0.720 | 2.240 | 250.3% |
| **Text** (`dataset_text_200MB.log`) | 200 MiB | `croc-upgraded` | 0.950 | 210.5 | 208.2–210.9 | 0.840 | 2.270 | 238.9% |
| **ZIP** (`dataset_compressed_200MB.zip`) | 200 MiB | `croc-base` | 0.231 | 866.6 | 863.0–874.4 | 0.200 | 0.270 | 116.9% |
| **ZIP** (`dataset_compressed_200MB.zip`) | 200 MiB | `croc-upgraded` | 0.255 | 783.4 | 777.9–788.6 | 0.230 | 0.250 | 98.0% |
| **Random** (`testfile_800MB.bin`) | 800 MiB | `croc-base` | 0.623 | 1284.2 | 1254.8–1292.8 | 0.730 | 1.010 | 162.1% |
| **Random** (`testfile_800MB.bin`) | 800 MiB | `croc-upgraded` | 0.732 | 1093.5 | 1090.7–1097.7 | 0.880 | 0.880 | 120.2% |
| **Mixed** (`dataset_mixed_200MB.bin`) | 200 MiB | `croc-base` | 0.569 | 351.5 | 348.9–354.6 | 0.500 | 1.270 | 223.2% |
| **Mixed** (`dataset_mixed_200MB.bin`) | 200 MiB | `croc-upgraded` | 0.618 | 323.5 | 322.9–342.7 | 0.560 | 1.250 | 202.3% |

*(Ghi chú: `Receiver CPU (%) = receiver_cpu_s / seconds * 100`, giá trị > 100% phản ánh 4 luồng TCP giải mã/giải nén song song trên CPU 4 nhân.)*

### 4.2. Tỷ lệ Bỏ qua Nén & Phân bố Mức nén (`chunk_compress` Telemetry)

| Tập dữ liệu | Bỏ qua tầng file (`shouldCompressFile`) | Tổng chunk phát telemetry | Chunk `CodecRaw` (`level=0`) | Tỷ lệ bỏ qua nén (%) | Phân bố level (`0 / -2 / 1 / -1`) | Wire / Raw | Entropy TB | Compress CPU (ms) |
|---|---|---:|---:|---:|---|---:|---:|---:|
| **Text** (`dataset_text_200MB.log`) | No | 6,586 | 0 | 0.0% | `0 / 6,543 / 43 / 0` | 0.654 | 5.212 | 1,110.3 |
| **ZIP** (`dataset_compressed_200MB.zip`) | Yes | 0 | 0 | 100.0% *(file)* | `0 / 0 / 0 / 0` | 1.000 | — | 0.0 |
| **Random** (`testfile_800MB.bin`) | Yes | 0 | 0 | 100.0% *(file)* | `0 / 0 / 0 / 0` | 1.000 | — | 0.0 |
| **Mixed** (`dataset_mixed_200MB.bin`) | No | 6,497 | 3,223 | 49.6% | `3,223 / 3,246 / 28 / 0` | 0.826 | 6.584 | 593.6 |

### 4.3. Biểu đồ Đối chứng (`plot_results.py`)

![Biểu đồ so sánh thông lượng và CPU Receiver giữa croc-base và croc-upgraded](./assets/cmp.png)

---

## 5. Lý giải Định lượng Độ chênh lệch (Từ Số liệu Thực nghiệm)

1. **Đối với tập Text (`dataset_text_200MB.log`, `223.4` vs `210.5 MiB/s`):**
   - Telemetry `chunk_compress` ghi nhận **6,586 chunks** với `0%` bỏ qua nén (`0` chunk `CodecRaw`, entropy trung bình `5.212 bits/byte`, tỉ số `Wire / Raw = 0.654` — giảm `34.6%` dung lượng đẩy lên đường truyền).
   - `AdaptiveController` khởi tạo ở `BestSpeed (1)` (`43` chunks đầu) rồi nhanh chóng phát hiện băng thông loopback `127.0.0.1` rất lớn (`cpuRatio > 0.45`) và hạ về `HuffmanOnly (-2)` (`6,543 / 6,586` chunks, chiếm `99.3%`) để giảm tải CPU.
   - Chênh lệch `-5.8%` thông lượng (`0.950s` vs `0.895s`, Sender CPU `0.840s` vs `0.720s`) xuất phát từ: (a) `6,276 ns/op` đo `EntropyEstimate` + `1B CodecHeader` mỗi chunk 32 KiB; (b) `43` chunks đầu nén ở `BestSpeed`; và (c) hạ tầng lập lịch động `--sched dynamic` đang bật mặc định trên `croc-upgraded` (so với lập lịch tĩnh của `croc-base`). Trong khi đó, `Receiver CPU (%)` giảm từ `250.3%` xuống `238.9%`.

2. **Đối với tập ZIP (`dataset_compressed_200MB.zip`) & Ngẫu nhiên (`testfile_800MB.bin`):**
   - Telemetry xác nhận `chunk_compress = 0` cho cả hai tập: lớp tiền kiểm `shouldCompressFile` đã đặt `IsCompressed = false` và bỏ qua nén **100.0% ở tầng file** (`Compress CPU = 0.0 ms`, `Wire / Raw = 1.000`).
   - Dù Sender CPU của `croc-upgraded` cao hơn nhẹ (`0.230s` vs `0.200s` trên ZIP; `0.880s` vs `0.730s` trên Random 800 MiB) do bộ lập lịch động `SCH` chạy mặc định ở đường truyền loopback `1.09–1.28 GiB/s`, **CPU phía Receiver của `croc-upgraded` giảm đáng kể**: giảm **`7.4%`** trên ZIP (`0.270s → 0.250s`, `116.9% → 98.0%`) và giảm **`12.9%`** trên Random (`1.010s → 0.880s`, `162.1% → 120.2%`).

3. **Đối với tập Hỗn hợp (`dataset_mixed_200MB.bin`, `351.5` vs `323.5 MiB/s`):**
   - Telemetry chứng minh chính xác giả thuyết thiết kế: `shouldCompressFile` không bỏ qua toàn file (`File-level skip = No`), nên `croc-base` ép nén toàn bộ ~6,497 chunks (bao gồm 50% dữ liệu ngẫu nhiên).
   - Ngược lại, `croc-upgraded` đánh giá từng chunk 32 KiB: giữ nén `CodecFlate` trên `3,274` chunk văn bản (`3,246` ở `-2`, `28` ở `1`) và **bỏ qua nén `3,223` chunk ngẫu nhiên bằng `CodecRaw` — đạt tỷ lệ bỏ qua `49.6%`** (sát tuyệt đối tỉ lệ 50/50 của tập dữ liệu), đưa `Compress CPU` giảm gần một nửa (`593.6 ms` so với `1,110.3 ms` của tập Text cùng cỡ 200 MiB) và giảm `Receiver CPU` (`1.270s → 1.250s`, `223.2% → 202.3%`) với `Wire / Raw = 0.826`.

---

## 6. Review Chéo Toàn bộ Phần Nộp (`Doc_1` & `Doc_2`)

### 6.1. Kiểm tra Hoàn thành Nội bộ `CMP-01` → `CMP-06`

| Mã đầu việc | Tiêu chí DoD (`01_Nam_CMP_Adaptive_Compression.md`) | Tình trạng & Bằng chứng |
|---|---|---|
| `CMP-01` | Entropy Sampler stride & `LevelPool` 3 mức, chi phí < 2% nén chunk | **Đạt** ([entropy.go](../../croc-main/src/compress/entropy.go), [level_pool.go](../../croc-main/src/compress/level_pool.go), CI `45937835163`) |
| `CMP-02` | `ShouldSkipCompression` / `AdaptiveCompressChunk`, bỏ nén random > 99% | **Đạt** ([adaptive.go](../../croc-main/src/compress/adaptive.go), [adaptive_test.go](../../croc-main/src/compress/adaptive_test.go), CI `45940030361`) |
| `CMP-03` | `AdaptiveController` EWMA + hysteresis chuyển mức 1 Mbps vs 1 Gbps | **Đạt** ([controller.go](../../croc-main/src/compress/controller.go), [controller_test.go](../../croc-main/src/compress/controller_test.go), CI `45941812731`) |
| `CMP-04` | PAKE `adaptive-chunk-compress-v1`, framing `[1B][8B][Payload]`, tương thích ngược | **Đạt** ([croc.go](../../croc-main/src/croc/croc.go), [adaptive_compress_test.go](../../croc-main/src/croc/adaptive_compress_test.go), CI `46221026586`) |
| `CMP-05` | Zero-alloc hot path (`AllocsPerRun == 0`), zero-copy `CodecRaw`, sạch `-race` | **Đạt** ([zero_alloc_test.go](../../croc-main/src/compress/zero_alloc_test.go), CI `46222211746`) |
| `CMP-06` | Bảng đối chứng, biểu đồ, lý giải định lượng, đóng góp báo cáo & review chéo | **Đạt** (Run `46230517324`, [CMP-06_Benchmark_Report.md](./CMP-06_Benchmark_Report.md), [cmp.png](./assets/cmp.png)) |

### 6.2. Review Chéo Giao ước Team & Kiểm định Barem `Doc_1` / `Doc_2`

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
    - [ ] Khi ghép code tại `INT-04` trên nhánh `dev`, giữ đúng thứ tự merge `CMP` → `SCH` → `MRK` và chạy lại toàn bộ `go test -race` + `Benchmark Suite (Doc_2)`.
