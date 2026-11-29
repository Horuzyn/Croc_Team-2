# Báo cáo Kỹ thuật `CMP-06` — Phân tích Nén Thích ứng theo Chunk & Review Chéo (`Doc_2`)

> **Thành viên phụ trách:** **Nam** (`CMP` — Core Compression Engineer)  
> **Nhánh Git:** `feat/cmp-adaptive` · **Liên kết:** [01_Nam_CMP_Adaptive_Compression.md](../01_Nam_CMP_Adaptive_Compression.md) · [Doc_1.md](../../Doc_1.md) · [Doc_2.md](../../Doc_2.md)  
> **Trạng thái số liệu:** Đã hoàn tất khung phân tích, phương pháp đo, giải thích định lượng và checklist review chéo; **bảng số liệu thực nghiệm & biểu đồ PNG đang chờ kết quả chạy từ workflow `Benchmark Suite (Doc_2)` / `INT-05`**.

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

> **Nguồn dữ liệu:** `results/bench-go.txt` từ workflow [benchmark.yml](../../.github/workflows/benchmark.yml) (`go test -run '^$' -bench ... -benchmem`).

| Benchmark | Ý nghĩa | `ns/op` | `MB/s` | `B/op` | `allocs/op` |
|---|---|---:|---:|---:|---:|
| `BenchmarkEntropyEstimate` | Chi phí ước lượng entropy 1 chunk 32 KiB (stride 4) | *[Chờ số liệu]* | *[Chờ số liệu]* | *[Chờ số liệu]* | *[Chờ số liệu]* |
| `BenchmarkTransferChunkCompression` | Baseline `CompressTo` (`HuffmanOnly`) 32 KiB | *[Chờ số liệu]* | *[Chờ số liệu]* | *[Chờ số liệu]* | *[Chờ số liệu]* |
| `BenchmarkIncompressibleChunkDecision` | Baseline nén thử dữ liệu ngẫu nhiên 32 KiB | *[Chờ số liệu]* | *[Chờ số liệu]* | *[Chờ số liệu]* | *[Chờ số liệu]* |
| `BenchmarkLevelPoolCompress` (`HuffmanOnly` / `BestSpeed` / `Default`) | Nén 32 KiB qua `LevelPool` đa mức | *[Chờ số liệu]* | *[Chờ số liệu]* | *[Chờ số liệu]* | *[Chờ số liệu]* |
| `BenchmarkAdaptiveCompressChunk` (Text vs Random) | Fast-path bỏ nén vs slow-path nén thích ứng | *[Chờ số liệu]* | *[Chờ số liệu]* | *[Chờ số liệu]* | *[Chờ số liệu]* |
| `BenchmarkAdaptiveVsBaseline` | Đối chứng trực tiếp Adaptive vs `CompressTo` | *[Chờ số liệu]* | *[Chờ số liệu]* | *[Chờ số liệu]* | *[Chờ số liệu]* |
| `BenchmarkControllerRecordChunk` | Chi phí lock + EWMA của `AdaptiveController` | *[Chờ số liệu]* | — | *[Chờ số liệu]* | *[Chờ số liệu]* |

---

## 4. Kết quả End-to-End (`croc-base` vs `croc-upgraded`)

> **Nguồn dữ liệu:** `results/cmp/summary.csv`, `results/cmp-telemetry/summary.md`, và `results/plots/cmp.png` từ workflow `Benchmark Suite (Doc_2)` (`repeats = 3`, lấy trung vị).

### 4.1. Bảng Đối chứng Throughput & CPU (`croc-base` vs `croc-upgraded`)

| Tập dữ liệu | Dung lượng | Profile | Trung vị Thời gian (s) | Trung vị Throughput (MiB/s) | Min–Max (MiB/s) | CPU Sender (s) | CPU Receiver (s) | Receiver CPU (%) |
|---|---:|---|---:|---:|---:|---:|---:|---:|
| **Text** (`dataset_text_200MB.log`) | 200 MiB | `croc-base` | *[Chờ INT-05]* | *[Chờ INT-05]* | *[Chờ INT-05]* | *[Chờ INT-05]* | *[Chờ INT-05]* | *[Chờ INT-05]* |
| **Text** (`dataset_text_200MB.log`) | 200 MiB | `croc-upgraded` | *[Chờ INT-05]* | *[Chờ INT-05]* | *[Chờ INT-05]* | *[Chờ INT-05]* | *[Chờ INT-05]* | *[Chờ INT-05]* |
| **ZIP** (`dataset_compressed_200MB.zip`) | 200 MiB | `croc-base` | *[Chờ INT-05]* | *[Chờ INT-05]* | *[Chờ INT-05]* | *[Chờ INT-05]* | *[Chờ INT-05]* | *[Chờ INT-05]* |
| **ZIP** (`dataset_compressed_200MB.zip`) | 200 MiB | `croc-upgraded` | *[Chờ INT-05]* | *[Chờ INT-05]* | *[Chờ INT-05]* | *[Chờ INT-05]* | *[Chờ INT-05]* | *[Chờ INT-05]* |
| **Random** (`testfile_800MB.bin`) | 800 MiB | `croc-base` | *[Chờ INT-05]* | *[Chờ INT-05]* | *[Chờ INT-05]* | *[Chờ INT-05]* | *[Chờ INT-05]* | *[Chờ INT-05]* |
| **Random** (`testfile_800MB.bin`) | 800 MiB | `croc-upgraded` | *[Chờ INT-05]* | *[Chờ INT-05]* | *[Chờ INT-05]* | *[Chờ INT-05]* | *[Chờ INT-05]* | *[Chờ INT-05]* |
| **Mixed** (`dataset_mixed_200MB.bin`) | 200 MiB | `croc-base` | *[Chờ INT-05]* | *[Chờ INT-05]* | *[Chờ INT-05]* | *[Chờ INT-05]* | *[Chờ INT-05]* | *[Chờ INT-05]* |
| **Mixed** (`dataset_mixed_200MB.bin`) | 200 MiB | `croc-upgraded` | *[Chờ INT-05]* | *[Chờ INT-05]* | *[Chờ INT-05]* | *[Chờ INT-05]* | *[Chờ INT-05]* | *[Chờ INT-05]* |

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

## 5. Lý giải Định lượng Độ chênh lệch

1. **Đối với tập Text (`dataset_text_200MB.log`):**
   - Trong môi trường local relay `127.0.0.1` băng thông rất lớn, thời gian ghi socket `t_net_send` cho mỗi chunk 32 KiB rất nhỏ so với thời gian nén `t_compress`, khiến `cpuRatio = ewmaCompress / (ewmaCompress + ewmaNet)` nhanh chóng vượt `0.45`.
   - Sau `hystThreshold = 5` chunk, `AdaptiveController` tự động hạ mức từ `BestSpeed (1)` xuống `HuffmanOnly (-2)` (cùng mức nén nhanh nhất như `croc-base`) để tránh biến CPU thành nút thắt cổ chai. Ngược lại, khi truyền qua mạng WAN băng thông hẹp (`cpuRatio < 0.15`), bộ điều khiển tự nâng lên `BestSpeed (1)` / `Default (-1)` để tiết kiệm byte đẩy lên đường truyền.
   - Chi phí phụ thêm của nhánh adaptive trên tập Text thuần chỉ gồm bước `EntropyEstimate` (stride 4) và `1 byte CodecHeader` mỗi chunk 32 KiB (`1 / 32768 ≈ 0.003%` overhead đường truyền), trong khi `LevelPool` giữ `0 allocs/op` trên hot path.

2. **Đối với tập ZIP (`dataset_compressed_200MB.zip`) & Ngẫu nhiên (`testfile_800MB.bin`):**
   - Cả hai tập dữ liệu này có entropy đồng đều xấp xỉ `8.0 bits/byte` trên toàn file, nên lớp tiền kiểm `shouldCompressFile` (lấy mẫu 5 cửa sổ rải đều theo file đối với file lớn) đặt `IsCompressed = false` ngay từ bước chuẩn bị manifest.
   - Nhờ giữ nguyên cơ chế bỏ qua tầng file này kết hợp với fast-path `EntropyEstimate > 7.5` khi `IsCompressed == true`, `croc-upgraded` đạt tỷ lệ bỏ qua nén **100%** ở hai tập này, tránh hoàn toàn việc gọi `flate` trên Sender lẫn `DecompressTo` trên Receiver. Mức tiêu thụ CPU và thông lượng tương đương `croc-base` (chỉ sai khác do nhiễu hệ điều hành và bắt tay PAKE).

3. **Đối với tập Hỗn hợp (`dataset_mixed_200MB.bin`) — Trường hợp bộc lộ rõ giá trị Per-Chunk:**
   - Tập `mixed` xen kẽ 4 MiB văn bản và 4 MiB dữ liệu ngẫu nhiên; phần lớn các cửa sổ mẫu của `shouldCompressFile` rơi vào vùng văn bản nên `croc-base` bật `IsCompressed = true` và **ép nén toàn bộ 100% chunk**, bao gồm cả 100 MiB dữ liệu ngẫu nhiên (Receiver cũng buộc phải giải nén vô ích toàn bộ các chunk này).
   - `croc-upgraded` đánh giá entropy cho từng chunk 32 KiB: các chunk văn bản được nén bằng `CodecFlate`, còn toàn bộ các chunk thuộc vùng ngẫu nhiên bị chặn ngay tại `EntropyEstimate > 7.5` và gửi theo đường zero-copy `CodecRaw (0x00)` (tỷ lệ bỏ qua nén kỳ vọng `~50%`), giúp giảm đáng kể tổng CPU ở cả Sender và Receiver mà vẫn giữ nguyên mức tiết kiệm băng thông trên phần văn bản.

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
