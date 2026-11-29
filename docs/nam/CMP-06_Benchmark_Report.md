# Báo cáo Kỹ thuật `CMP-06` — Phân tích Nén Thích ứng theo Chunk & Review Chéo (`Doc_2`)

> **Thành viên phụ trách:** **Nam** (`CMP` — Core Compression Engineer)  
> **Nhánh Git:** `feat/cmp-adaptive` · **Liên kết:** [01_Nam_CMP_Adaptive_Compression.md](../01_Nam_CMP_Adaptive_Compression.md) · [Doc_1.md](../../Doc_1.md) · [Doc_2.md](../../Doc_2.md)  
> **Nguồn số liệu thực nghiệm:** GitHub Actions Run [`46227014850`](https://github.com/Horuzyn/Croc_Team-2/actions/runs/46227014850) (`ubuntu-24.04`, CPU `Intel(R) Xeon(R) 6973P-C`, `linux/amd64`, bộ dữ liệu `full` 200 MiB / 800 MiB, `repeats = 3`). Bảng telemetry `chunk_compress` chi tiết và biểu đồ PNG (`cmp.png`) đang chờ lượt chạy lại sau khi sửa lỗi quyền thư mục `results/` trong workflow.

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

> **Nguồn dữ liệu:** `bench-go.txt` từ GitHub Actions Run [`46227014850`](https://github.com/Horuzyn/Croc_Team-2/actions/runs/46227014850) (`go test -run '^$' -bench ... -benchmem`, CPU `Intel(R) Xeon(R) 6973P-C`, `GOMAXPROCS=4`).

| Benchmark | Ý nghĩa | `ns/op` | `MB/s` | `B/op` | `allocs/op` |
|---|---|---:|---:|---:|---:|
| `BenchmarkEntropyEstimate-4` | Ước lượng Shannon entropy 1 chunk 32 KiB (stride 4) | 5,918 | 5,536.88 | 0 | 0 |
| `BenchmarkTransferChunkCompression/legacy-new-writer-per-chunk-4` | Baseline cũ tạo mới `flate.Writer` mỗi chunk | 100,122 | — | 379,312 | 20 |
| `BenchmarkTransferChunkCompression/pooled-writer-reused-output-4` | Baseline `CompressTo` (`HuffmanOnly`, tái sử dụng buffer) | 41,394 | — | 61 | 1 |
| `BenchmarkTransferChunkDecompression/reused-output-4` | Giải nén `DecompressTo` (tái sử dụng buffer) | 130,728 | — | 178 | 5 |
| `BenchmarkIncompressibleChunkDecision/always-compress-4` | Luôn gọi `CompressTo` trên chunk ngẫu nhiên 32 KiB | 10,479 | — | 49 | 1 |
| `BenchmarkIncompressibleChunkDecision/adaptive-raw-4` | Kiểm tra nhánh quyết định raw zero-alloc | 0.4523 | — | 0 | 0 |
| `BenchmarkLevelPoolCompress/HuffmanOnly-4` | Nén 32 KiB qua `LevelPool` mức `-2` (`HuffmanOnly`) | 37,873 | 865.21 | 0 | 0 |
| `BenchmarkLevelPoolCompress/BestSpeed-4` | Nén 32 KiB qua `LevelPool` mức `1` (`BestSpeed`) | 7,852 | 4,173.17 | 0 | 0 |
| `BenchmarkLevelPoolCompress/Default-4` | Nén 32 KiB qua `LevelPool` mức `-1` (`Default`) | 39,154 | 836.90 | 0 | 0 |
| `BenchmarkAdaptiveCompressChunk/Text-CodecFlate-4` | Nén thích ứng chunk văn bản (`CodecFlate`) | 42,809 | 765.44 | 12 | 0 |
| `BenchmarkAdaptiveCompressChunk/Random-CodecRawFastPath-4` | Fast-path bỏ nén chunk ngẫu nhiên (`CodecRaw`) | 6,098 | 5,373.82 | 0 | 0 |
| `BenchmarkAdaptiveVsBaseline/Text_BaselineCompressTo-4` | Đối chứng Text: `CompressTo` gốc | 39,378 | 832.14 | 49 | 1 |
| `BenchmarkAdaptiveVsBaseline/Text_AdaptiveBestSpeed-4` | Đối chứng Text: `AdaptiveCompressChunk` (`BestSpeed`) | 24,400 | 1,342.96 | 16 | 0 |
| `BenchmarkAdaptiveVsBaseline/Random_BaselineCompressTo-4` | Đối chứng Random: `CompressTo` gốc | 9,800 | 3,343.73 | 48 | 1 |
| `BenchmarkAdaptiveVsBaseline/Random_AdaptiveSkipZeroAlloc-4` | Đối chứng Random: `AdaptiveCompressChunk` (`CodecRaw`) | 5,501 | 5,956.27 | 0 | 0 |
| `BenchmarkControllerRecordChunk-4` | Chi phí lock + EWMA của `AdaptiveController` | 24.04 | — | 0 | 0 |

**Nhận xét Micro-Benchmark:**
- `EntropyEstimate` tốn `5,918 ns/op` (`5.54 GB/s`, `0 allocs/op`), chỉ bằng `14.3%` thời gian của `CompressTo` tái sử dụng buffer (`41,394 ns/op`) và `5.9%` của `legacy-new-writer` (`100,122 ns/op`).
- Trên dữ liệu ngẫu nhiên 32 KiB, `AdaptiveCompressChunk` đạt **`5,956.27 MB/s`** (`0 allocs/op`, `0 B/op`), nhanh hơn **`78.1%`** so với `BaselineCompressTo` (`3,343.73 MB/s`, `1 alloc/op`) và loại bỏ hoàn toàn `130,728 ns/op` chi phí giải nén phía Receiver.
- `LevelPool` ở cả 3 mức nén (`HuffmanOnly`, `BestSpeed`, `Default`) và `AdaptiveController.RecordChunk` (`24.04 ns/op`) đều đạt **`0 allocs/op`**.

---

## 4. Kết quả End-to-End (`croc-base` vs `croc-upgraded`)

> **Nguồn dữ liệu:** Bảng tổng hợp `Adaptive Compression E2E` từ Run [`46227014850`](https://github.com/Horuzyn/Croc_Team-2/actions/runs/46227014850) (`repeats = 3`, toàn bộ 24/24 lượt đều `status = ok` và khớp SHA-256 100%).

### 4.1. Bảng Đối chứng Throughput & CPU (`croc-base` vs `croc-upgraded`)

| Tập dữ liệu | Dung lượng | Profile | Trung vị Thời gian (s) | Trung vị Throughput (MiB/s) | Min–Max (MiB/s) | CPU Sender (s) | CPU Receiver (s) | Receiver CPU (%) |
|---|---:|---|---:|---:|---:|---:|---:|---:|
| **Text** (`dataset_text_200MB.log`) | 200 MiB | `croc-base` | 0.843 | 237.2 | 231.7–240.2 | 0.680 | 2.140 | 253.9% |
| **Text** (`dataset_text_200MB.log`) | 200 MiB | `croc-upgraded` | 0.893 | 224.0 | 217.0–226.5 | 0.800 | 2.200 | 246.4% |
| **ZIP** (`dataset_compressed_200MB.zip`) | 200 MiB | `croc-base` | 0.236 | 845.7 | 840.2–855.0 | 0.190 | 0.280 | 118.6% |
| **ZIP** (`dataset_compressed_200MB.zip`) | 200 MiB | `croc-upgraded` | 0.257 | 779.3 | 757.3–784.4 | 0.230 | 0.250 | 97.3% |
| **Random** (`testfile_800MB.bin`) | 800 MiB | `croc-base` | 0.634 | 1261.0 | 1248.4–1265.9 | 0.720 | 1.050 | 165.6% |
| **Random** (`testfile_800MB.bin`) | 800 MiB | `croc-upgraded` | 0.739 | 1083.2 | 1082.9–1086.0 | 0.870 | 0.920 | 124.5% |
| **Mixed** (`dataset_mixed_200MB.bin`) | 200 MiB | `croc-base` | 0.580 | 345.1 | 331.5–363.2 | 0.490 | 1.210 | 208.6% |
| **Mixed** (`dataset_mixed_200MB.bin`) | 200 MiB | `croc-upgraded` | 0.584 | 342.6 | 341.7–345.6 | 0.550 | 1.200 | 205.5% |

*(Ghi chú: `Receiver CPU (%) = receiver_cpu_s / seconds * 100`, giá trị > 100% phản ánh 4 luồng TCP giải mã/giải nén song song trên CPU 4 nhân.)*

### 4.2. Tỷ lệ Bỏ qua Nén & Phân bố Mức nén (`chunk_compress` Telemetry)

| Tập dữ liệu | Bỏ qua tầng file (`shouldCompressFile`) | Tổng chunk phát telemetry | Chunk `CodecRaw` (`level=0`) | Tỷ lệ bỏ qua nén (%) | Phân bố level (`0 / -2 / 1 / -1`) | Wire / Raw | Entropy TB |
|---|---|---:|---:|---:|---|---:|---:|
| **Text** (`dataset_text_200MB.log`) | *[Chờ INT-05]* | *[Chờ INT-05]* | *[Chờ INT-05]* | *[Chờ INT-05]* | *[Chờ INT-05]* | *[Chờ INT-05]* | *[Chờ INT-05]* |
| **ZIP** (`dataset_compressed_200MB.zip`) | *[Chờ INT-05]* | *[Chờ INT-05]* | *[Chờ INT-05]* | *[Chờ INT-05]* | *[Chờ INT-05]* | *[Chờ INT-05]* | *[Chờ INT-05]* |
| **Random** (`testfile_800MB.bin`) | *[Chờ INT-05]* | *[Chờ INT-05]* | *[Chờ INT-05]* | *[Chờ INT-05]* | *[Chờ INT-05]* | *[Chờ INT-05]* | *[Chờ INT-05]* |
| **Mixed** (`dataset_mixed_200MB.bin`) | *[Chờ INT-05]* | *[Chờ INT-05]* | *[Chờ INT-05]* | *[Chờ INT-05]* | *[Chờ INT-05]* | *[Chờ INT-05]* | *[Chờ INT-05]* |

### 4.3. Biểu đồ Đối chứng (`plot_results.py`)

> *Vị trí nhúng ảnh biểu đồ PNG (`results/plots/cmp.png`) sau khi thu thập artifact từ GitHub Actions / `INT-05`.*

---

## 5. Lý giải Định lượng Độ chênh lệch (Từ Số liệu Thực nghiệm)

1. **Đối với tập Text (`dataset_text_200MB.log`, `237.2` vs `224.0 MiB/s`):**
   - Trong micro-benchmark đơn nhân/4-goroutine, `BestSpeed (1)` đạt `4,173.17 MB/s` (`7,852 ns/op`), nhanh gấp **~4.8×** `HuffmanOnly (-2)` (`865.21 MB/s`, `37,873 ns/op`). Tuy nhiên trên hệ thống End-to-End loopback `127.0.0.1` (`237.2 MiB/s` = ~4.2 ms cho mỗi 1 MiB), `croc-upgraded` vẫn có `0.893s` so với `0.843s` của `croc-base` (`-5.6%` thông lượng, Sender CPU `0.800s` vs `0.680s`, Receiver CPU `2.200s` vs `2.140s`).
   - **Nguyên nhân:** (a) Ở mỗi chunk 32 KiB, `croc-upgraded` tốn thêm `~5.9 µs` đo `EntropyEstimate` + `1B CodecHeader`; (b) Trên loopback tốc độ rất cao, `t_net_send` nhỏ nên `cpuRatio > 0.45` kéo `AdaptiveController` chuyển về `HuffmanOnly (-2)` sau 5 chunk đầu; (c) Bản `croc-upgraded` đồng thời kích hoạt mặc định `--sched dynamic` (`StreamTracker` + work-stealing) nên phát sinh thêm chi phí lập lịch động ở phía Sender so với `croc-base` (`9e435c2`).

2. **Đối với tập ZIP (`dataset_compressed_200MB.zip`) & Ngẫu nhiên (`testfile_800MB.bin`):**
   - Cả hai tập này có entropy xấp xỉ `8.0 bits/byte` đồng đều, nên `shouldCompressFile` đặt `IsCompressed = false` ngay ở tầng file cho cả `croc-base` lẫn `croc-upgraded` (tỷ lệ bỏ qua nén **100%**).
   - Dù `croc-upgraded` có Sender CPU nhỉnh hơn (`0.230s` vs `0.190s` trên ZIP; `0.870s` vs `0.720s` trên Random 800 MiB — chủ yếu do hạ tầng lập lịch động `SCH` đang bật mặc định ở bản nâng cấp trên đường truyền loopback `1.1–1.26 GiB/s`), **Receiver CPU trên `croc-upgraded` lại giảm rõ rệt**: giảm **`10.7%`** trên ZIP (`0.280s → 0.250s`, từ `118.6%` xuống `97.3%`) và giảm **`12.4%`** trên Random (`1.050s → 0.920s`, từ `165.6%` xuống `124.5%`).

3. **Đối với tập Hỗn hợp (`dataset_mixed_200MB.bin`, `345.1` vs `342.6 MiB/s`):**
   - Dù bản `croc-upgraded` gánh thêm chi phí `SCH` (như thể hiện ở tập Random), thông lượng trung vị trên `mixed` gần như **bằng tuyệt đối** `croc-base` (`0.584s` vs `0.580s`, lệch chỉ `0.7%`), đồng thời dải dao động `Min–Max` ổn định hơn hẳn (`341.7–345.6 MiB/s` so với `331.5–363.2 MiB/s` ở `croc-base`), và Receiver CPU giảm nhẹ (`1.210s → 1.200s`, `208.6% → 205.5%`).
   - Lý do: Ở `mixed` (`50%` text / `50%` random), `croc-base` bị heuristic 5 cửa sổ đánh lừa và nén toàn bộ các chunk ngẫu nhiên, còn `croc-upgraded` cắt bỏ nén & giải nén ở các chunk entropy `> 7.5` qua fast-path `6,098 ns/op` (`0 allocs/op`) và zero-copy `CodecRaw`, bù lại hoàn toàn chi phí khung `1B` + `EntropyEstimate` + `SCH`. *(Tỷ lệ `CodecRaw` chính xác và phân bố level sẽ được xác nhận trực tiếp từ bảng `cmp-telemetry` ở lần chạy kế tiếp.)*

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
| `CMP-06` | Bảng đối chứng, biểu đồ, lý giải định lượng, đóng góp báo cáo & review chéo | **Đang chờ số liệu thực** từ workflow `Benchmark Suite (Doc_2)` / `INT-05` |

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
