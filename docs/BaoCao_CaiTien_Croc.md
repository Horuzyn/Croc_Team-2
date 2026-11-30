# Báo cáo Cải tiến Giao thức & Hiệu suất cho `croc` (`Croc_Team-2`)

> **Nhóm thực hiện:** `Croc_Team-2` (`Nguyễn Tiến Nam · Leader · CMP` · `Lương Hiển Long · Phó GOAT · MRK` · `Lê Bá Sơn · Phó GOAT · SCH` · `Lê Thành Đức · Phó GOAT · INT`)  
> **Nền tảng gốc:** `croc v11.6.6` ([croc-main](../croc-main)) · **Tài liệu kỹ thuật chi tiết:** [CMP](./01_Nam_CMP_Adaptive_Compression.md) · [SCH](./02_Son_SCH_Dynamic_Scheduling.md) · [MRK](./03_Long_MRK_Merkle_Resume.md) · [INT](./04_Duc_INT_Integration_Benchmark_Lab.md)

---

## 1. Bản đồ Pain-Points & Kiến trúc Tổng thể (`INT`)

| Thành viên | Pain-point của `croc v11.6.6` | Cải tiến triển khai | PAKE Feature Flag (tương thích ngược) |
|---|---|---|---|
| **Nam (`CMP`)** | Nén cả file theo mẫu `256 KiB` đầu với `HuffmanOnly` cố định → nén sai file hỗn hợp, tốn CPU vô ích hoặc nén yếu trên WAN | Nén thích ứng từng chunk `32 KiB` (Entropy + Compression Gate + `AdaptiveController`) | `adaptive-chunk-compress-v1` (`--adaptive-compress`) |
| **Sơn (`SCH`)** | Hàng đợi chung không đo tốc độ từng luồng TCP, không cướp chunk kẹt → nghẽn đuôi cuối phiên | Lập lịch động EWMA & Work-Stealing (`StreamTracker` + `Idempotent Receive`) | `dynamic-chunk-sched-v1` (`--sched dynamic`) |
| **Long (`MRK`)** | Resume chỉ quét byte `0x00`, hash cả file ở tận cuối → hỏng 1 chunk phải gửi lại 100% file | Cây Merkle `SHA-256` lá `32 KiB` + sửa chọn lọc chỉ chunk lỗi | `merkle-chunk-resume-v1` (`--merkle-resume`) |

* **Đường ống xử lý thống nhất tại `receiveData`:** `Giải mã AEAD → Chống ghi trùng SCH → Giải nén 1B CodecHeader (CMP) → Kiểm chứng Merkle (MRK)`. Khi kết nối với `croc-base` không hỗ trợ feature flag tương ứng, hệ thống tự fallback về hành vi gốc.

---

## 2. Cải tiến 1 (`CMP` — Nam): Nén Thích ứng theo Từng Chunk `32 KiB`

### 2.1. Vấn đề gốc, Tầm quan trọng & Giải pháp

* **Vấn đề cụ thể cần giải quyết:** Hàm `shouldCompressFile` ([croc.go](../croc-main/src/croc/croc.go#L1454-L1491)) đọc mẫu tối đa `256 KiB` để bật/tắt nén cho **cả file**, còn [compress.go](../croc-main/src/compress/compress.go) dùng cứng một mức `flate.HuffmanOnly` (`-2`). Khi file trộn lẫn phần văn bản và phần nhị phân/nén sẵn, hoặc khi truyền qua đường truyền WAN hẹp, cơ chế cố định này **nén sai phần không nén được** (đốt CPU) hoặc **nén chưa đủ sâu** (lãng phí băng thông).
* **Tầm quan trọng thực tế:** Trong công việc hàng ngày (đồng bộ thư mục mã nguồn, log, bản sao lưu hỗn hợp, artifact CI/CD qua Internet/VPN/Relay), phần dữ liệu hỗn hợp và đường truyền giới hạn băng thông là phổ biến nhất; tối ưu ở tầng chunk vừa rút ngắn thời gian chờ vừa giảm tải CPU và lưu lượng Relay.
* **Giải pháp kỹ thuật (thêm mới & sửa đổi tường minh):** Kích hoạt opt-in bằng `--adaptive-compress` (giữ nguyên nhánh cũ khi peer không hỗ trợ `adaptive-chunk-compress-v1`), xử lý theo từng chunk `32 KiB`:
  * **Thêm mới [entropy.go](../croc-main/src/compress/entropy.go):** `EntropyEstimate` ước lượng Shannon entropy (stride 4, `0 allocs/op`); nếu `> 7.5 bits/byte`, đi thẳng nhánh bỏ nén (`CodecRaw`).
  * **Thêm mới [adaptive.go](../croc-main/src/compress/adaptive.go):** `AdaptiveCompressChunk` nén thử bằng mức gợi ý; nếu dung lượng giảm `< 4%` (`compressed >= 0.96 * raw`), hủy bản nén và gắn `CodecRaw (0x00)` để máy nhận không tốn CPU giải nén.
  * **Thêm mới [controller.go](../croc-main/src/compress/controller.go) & [level_pool.go](../croc-main/src/compress/level_pool.go):** `AdaptiveController` đo EWMA tỉ lệ `t_compress / (t_compress + t_net_send)` với ngưỡng trễ `hystThreshold = 5` chunk để tự chuyển 3 `sync.Pool` (`LevelPool`, `0 allocs/op`) giữa `HuffmanOnly (-2)` ↔ `BestSpeed (1)` ↔ `DefaultCompression (-1)`.
  * **Sửa `sendData` / `receiveData` ([croc.go](../croc-main/src/croc/croc.go)):** Thay khung cũ bằng `[1B CodecHeader][8B Offset LE][Payload]` (`0x00` bỏ giải nén, `0x01` gọi `DecompressTo`) và phản hồi `t_net_send` về `AdaptiveController`.

### 2.2. Kết quả Thực nghiệm (Môi trường giả lập WAN `80 Mbps / trễ 10 ms` qua Linux `tc netem`, dải `1 → 1,000 MiB`, $n = 20$, cô lập `--sched static`)

#### Biểu đồ Tổng hợp 6 Đường (So sánh chéo 3 Loại dữ liệu)

![Tổng hợp Mean Throughput WAN 6 đường](./nam/assets/cmp_throughput_combined.png)

![Tổng hợp Mean CPU Receiver WAN 6 đường](./nam/assets/cmp_cpu_combined.png)

#### Biểu đồ Tách riêng Từng Loại dữ liệu (`croc-base` vs `croc-upgraded`)

![Mean Throughput WAN theo kích thước 1 đến 1000 MiB](./nam/assets/cmp_throughput_scaling.png)

![Mean CPU Receiver WAN theo kích thước 1 đến 1000 MiB](./nam/assets/cmp_cpu_scaling.png)

#### Bảng Tổng hợp Kết quả Nổi bật (trạng thái ổn định tại `1000 MiB` & biên độ dải `≥ 32 MiB`)

| Tập dữ liệu | Biên độ tăng TP (`32 → 1000 MiB`) | Mean TP `1000M` (`base → upgraded`) | Thời gian `1000M` (`base → upgraded`) | Kết quả nổi bật (`1000M`) |
|---|---|---|---|---|
| **Text** | `+13.4% → +16.5%` | `13.95 → 16.19 MiB/s` | `71.710s → 61.763s` | **`+16.1%` TP**, **`-3.3%` CPU Recv** |
| **Mixed** (50/50) | `+4.3% → +13.1%` *(đỉnh ở `100M`)* | `11.32 → 12.26 MiB/s` | `88.348s → 81.597s` | **`+8.3%` TP**, **`-5.3%` CPU Recv** |
| **ZIP** (nén sẵn) | `-4.2% → +0.6%` | `9.44 → 9.45 MiB/s` | `105.935s → 105.817s` | **`+0.1%` TP** (bảo toàn hiệu năng) |

#### Nhận xét từ Biểu đồ

* **Xu hướng đồ thị có sự tương đồng cao:** Cả 2 đồ thị tổng hợp lẫn 2 đồ thị tách riêng đều giữ cùng một quy luật trên toàn dải `1 → 1,000 MiB`: từ mốc `32 MiB` trở lên, đường `croc-upgraded` tách rõ lên trên ở `Mean Throughput` và nằm đều phía dưới ở `Mean CPU Receiver` trên hai nhóm nén được, với dải tin cậy `95% CI` hẹp không chồng lấn.
* **Giải pháp thể hiện rõ nhất ở nhóm `Text` và bứt phá từ mốc `≥ 32 MiB`:** Nhờ `100%` chunk nén được và vượt qua pha khởi động PAKE lẫn `hystThreshold = 5`, cải tiến nhảy vọt ngay từ `32 MiB` (`+16.5%`), đạt đỉnh `%` / ROI của `Mixed` ở `100–200 MiB` (`+11.5% → +13.1%`, `-9.1%` CPU Recv), và đạt **trạng thái ổn định tốc độ cao nhất + tiết kiệm thời gian tuyệt đối lớn nhất tại `800–1,000 MiB`** (`Text +16.1%–+16.4%`, tiết kiệm **`9.95s`**).
* **Hai khoảng còn lại không tách mạnh bằng do bản chất dữ liệu & pha khởi động:** Trên **`ZIP`** (`+0.1%`), entropy đã bão hòa nên cả hai phiên bản đều bỏ qua bước nén khiến 2 đường trùng khít (không đốt CPU thừa); trên **`Mixed`** (`+8.3%` tại `1000M`), một nửa payload là byte ngẫu nhiên không rút gọn được băng thông nên mức tăng tốc giảm một nửa so với `Text`, bù lại giảm **`-5.3%` CPU Receiver** nhờ bỏ giải nén trọn 50% chunk `CodecRaw` (còn ở đoạn nhỏ `1–10 MiB`, thời gian bắt tay PAKE cố định lấn át nên chưa phân tách rõ).

### 2.3. Trade-off

![Phân tích Trade-off CMP: CPU Sender vs Thời gian tiết kiệm](./nam/assets/cmp_tradeoff.png)

`CMP` đánh đổi **CPU phía Sender** (khi `AdaptiveController` nâng bậc nén trên WAN) và **overhead đo entropy + `1B CodecHeader`** (`0.003%` wire) trên mạng siêu nhanh không nghẽn:

* **Chi phí đánh đổi thực đo:** Tại `1000 MiB` WAN, `Mean CPU Sender` tăng **`+1.64s`** trên `Text` (`2.37s → 4.02s`) và **`+1.01s`** trên `Mixed` (`1.81s → 2.82s`); trên Localhost mạng không nghẽn ($n=20$), `Text 200 MiB` chậm **`-6.0%`** (`+0.081s`), còn `ZIP/Random/Mixed` chỉ lệch $\le 1.0\%$.
* **Có xứng đáng không & vì sao:** **Hoàn toàn xứng đáng**, vì trong phiên WAN dài `62–88s`, Sender chỉ mượn `< 3%` CPU đang nhàn rỗi chờ TCP (`+1.01–1.64s`) để tiết kiệm **`6.75–9.95s` thời gian truyền thật** (**ROI `6.1×–6.7×`**) và giảm `3.3–5.3%` CPU Receiver; mạng LAN siêu nhanh hoặc máy yếu có thể tắt hoàn toàn do cờ `--adaptive-compress` là opt-in.

### 2.4. Kết luận

Nén thích ứng theo chunk `32 KiB` xử lý đúng điểm mù của cơ chế nén cả file trong `croc v11.6.6`: tăng tới **`+16.1%` Throughput**, giảm **`3.3%–5.3%` CPU Receiver** trên đường truyền WAN và giữ nguyên hiệu năng (**`+0.1%`**) trên dữ liệu nén sẵn mà không phá vỡ tương thích ngược với `croc-base`.

*(Chi tiết micro-benchmark `benchstat` và bảng 48 hàng `1 → 1,000 MiB` xem thêm tại [CMP-06_Benchmark_Report.md](./nam/CMP-06_Benchmark_Report.md).)*

---

## 3. Cải tiến 2 (`SCH` — Lê Bá Sơn): Lập lịch Chunk Động & Work-Stealing đa luồng TCP

### 3.1. Vấn đề gốc, Tầm quan trọng & Giải pháp

* **Vấn đề cụ thể cần giải quyết:** Cơ chế `requestedChunkQueue` trong [chunk_queue.go](../croc-main/src/croc/chunk_queue.go) phát tuần tự từng offset `32 KiB` cho các worker TCP một cách mù: không đo tốc độ thực tế từng kết nối, không hạ tải luồng đang nghẽn và không cướp lại chunk bị giữ lâu (`work-stealing`). Chỉ cần `1` trong `4` luồng TCP bị bóp băng thông hoặc rớt gói, các luồng nhanh xong sớm vẫn phải đứng chờ luồng chậm chốt mảnh cuối (**nghẽn đuôi — tail latency**).
* **Tầm quan trọng thực tế:** Khi truyền file đa luồng qua Wi-Fi không ổn định, 4G/5G hoặc Relay Internet có độ trễ lệch pha giữa các socket TCP, hiệu suất cả phiên bị ghìm đúng bằng tốc độ luồng yếu nhất; triệt tiêu nghẽn đuôi trực tiếp rút ngắn thời gian chờ hoàn tất file cho người dùng.
* **Giải pháp kỹ thuật (thêm mới & sửa đổi tường minh):** Chọn chế độ qua `--sched dynamic|static` (thương lượng PAKE `dynamic-chunk-sched-v1`, tự động fallback về tuần tự với `croc-base`):
  * **Thêm mới [stream_metrics.go](../croc-main/src/croc/stream_metrics.go):** `StreamTracker` tính thông lượng EWMA và độ trễ gửi của từng `workerID` (`RecordSendSample`), tự phân tầng `Fast / Normal / Slow` (`ClassifyWorker`) so với trung vị toàn pool và xuất snapshot JSONL (`stream_stat`).
  * **Thêm mới [chunk_scheduler.go](../croc-main/src/croc/chunk_scheduler.go):** `adaptiveChunkScheduler` (cài đặt `ChunkScheduler`) ưu tiên cấp chunk cho luồng `Fast`, áp dụng cooldown giảm tải luồng `Slow`, kích hoạt **work-stealing** (`Steal` theo `midStealThreshold` / `endgameStealThreshold` dựa trên `inflightChunkState` + `pagedChunkBitset`), và mở `ReenqueueRanges` phục vụ `MRK`.
  * **Sửa [chunk_queue.go](../croc-main/src/croc/chunk_queue.go) & [croc.go](../croc-main/src/croc/croc.go):** Nối `newChunkSchedulerByMode` vào `startSenderUnit` / `sendData`, truyền `netSendDuration` cho `CMP`, đồng thời bổ sung **Idempotent Receive** (`unmarkReceivedChunkRanges` và bitmap chống cộng đúp/ghi đè sai nếu bản sao steal đến sau).

### 3.2. Kết quả Thực nghiệm (GitHub Actions Ubuntu Linux, loopback `127.0.0.1`, `4` luồng TCP bóp Worker 0 ở `32 KiB/s` & `512 KiB/s` qua `--debug-throttle-worker`, dải `1 → 1,000 MiB`, $n = 20$)

#### Biểu đồ Scaling Thời gian, Thông lượng & Hành vi từng Luồng TCP

![Mean Transfer Time Scaling 1 đến 1000 MiB](./son/assets/sch06/sch_time_scaling.png)

![Mean Throughput Scaling 1 đến 1000 MiB](./son/assets/sch06/sch_throughput_scaling.png)

![Per-Stream Behavior tại 800 MiB khi bóp Worker 0 ở 32 KiB/s](./son/assets/sch06/sch_streams_32k.png)

![Per-Stream Behavior tại 800 MiB khi bóp Worker 0 ở 512 KiB/s](./son/assets/sch06/sch_streams_512k.png)

#### Bảng Tổng hợp Kết quả Nổi bật (`--sched dynamic` vs `--sched static`, $n = 20$)

| Mức bóp W0 | Kích thước | `croc-base` *(không bóp)* | `--sched static` | `--sched dynamic` | Chênh lệch (`dyn` vs `static`) |
|---|---|---|---|---|---|
| **`32 KiB/s`** | `10 MiB` | `0.097s` (`102.9 MiB/s`) | `1.093s` (`9.15 MiB/s`) | **`0.101s`** (`99.55 MiB/s`) | **`-90.8%` thời gian** (`10.9× TP`) |
| **`32 KiB/s`** | `100 MiB` | `0.155s` (`645.8 MiB/s`) | `1.103s` (`90.66 MiB/s`) | **`0.167s`** (`603.09 MiB/s`) | **`-84.9%` thời gian** (`6.7× TP`) |
| **`32 KiB/s`** | `800 MiB` | `0.574s` (`1,394.5 MiB/s`) | `1.184s` (`675.76 MiB/s`) | **`0.677s`** (`1,185.42 MiB/s`) | **`-42.8%` thời gian** (`1.75× TP`) |
| **`32 KiB/s`** | `1,000 MiB` | `1.153s` (`882.7 MiB/s`) | `1.436s` (`726.69 MiB/s`) | `1.407s` (`722.95 MiB/s`) | `+2.0%` *(VM chạm ngưỡng cache)* |
| **`512 KiB/s`** | `100 MiB` | `0.190s` (`527.7 MiB/s`) | `0.237s` (`423.87 MiB/s`) | **`0.213s`** (`471.30 MiB/s`) | **`-10.1%` thời gian** (`+11.2% TP`) |
| **`512 KiB/s`** | `800 MiB` | `0.605s` (`1,323.7 MiB/s`) | `0.615s` (`1,301.04 MiB/s`) | `0.702s` (`1,140.17 MiB/s`) | **`+14.1%` chậm hơn** (`-12.4% TP`) |
| **`512 KiB/s`** | `1,000 MiB` | `1.255s` (`797.0 MiB/s`) | `1.287s` (`777.12 MiB/s`) | `1.544s` (`648.48 MiB/s`) | **`+20.0%` chậm hơn** (`-16.6% TP`) |

#### Nhận xét từ Biểu đồ

* **Xu hướng đồ thị nhất quán giữa thời gian và thông lượng:** Ở kịch bản nghẽn nặng `32 KiB/s` (`1 → 800 MiB`), đường `dynamic` bám sát mốc trần không nghẽn `croc-base` với `95% CI` hẹp, trong khi `static` bị giữ dưới bức tường tail latency `~1.1s`; trên `sch_streams_32k.png`, các luồng khỏe `W1–W3` cướp chunk của `W0` và kết thúc ở `~0.38s` thay vì treo chờ tới `0.80s`.
* **Giải pháp thể hiện rõ nhất ở nghẽn lệch mạnh (`32 KiB/s`) trong dải `1 → 800 MiB`:** Nhờ giảm tải luồng chậm và work-stealing kịp thời các mảnh cuối, `--sched dynamic` rút ngắn thời gian truyền **`42.8% → 90.8%`** và tăng thông lượng **`1.75× → 10.9×`** (`100 MiB`: `1.103s → 0.167s`; `800 MiB`: `1.184s → 0.677s`).
* **Hai vùng còn lại giảm biên độ thắng hoặc đảo chiều do giới hạn bộ nhớ VM & lock overhead:** Tại `32 KiB/s` mốc `1,000 MiB`, VM hết RAM page-cache làm mốc nền `croc-base` vọt lên `1.153s` khiến mức rút ngắn còn `+2.0%`; còn tại `512 KiB/s` (mỗi chunk `32 KiB` chỉ trễ `~0.06s`), `static` gần như không kẹt đuôi nên từ `500 → 1,000 MiB` chi phí mutex + `StreamTracker` làm `dynamic` chậm hơn **`11.4% → 20.0%`**.

### 3.3. Trade-off

![Phân tích Trade-off SCH: CPU Sender Overhead vs Wall-Time Saved](./son/assets/sch06/sch_tradeoff.png)

`SCH` đánh đổi **CPU phía Sender** (tính EWMA trong `StreamTracker`, khóa mutex điều phối hàng chục nghìn chunk, kiểm tra steal) và **nguy cơ gửi trùng một ít chunk khi steal** để đổi lấy việc xóa tail latency khi một luồng TCP bị nghẽn:

* **Chi phí đánh đổi thực đo:** Tại `800 MiB` (`32 KiB/s`), `Mean Sender CPU` tăng **`+0.12s`** (`0.591s → 0.708s`); trên loopback siêu nhanh không kẹt đuôi (`512 KiB/s`), chi phí CPU tăng `+0.07–0.24s` ở dải `500–1,000 MiB` (`1000M`: `2.030s → 2.268s`) và làm wall time chậm **`11.4%–20.0%`**.
* **Có xứng đáng không & vì sao:** **Xứng đáng cho đúng bài toán nghẽn đa luồng**, vì tại `32 KiB/s` chỉ tốn thêm `0.12s` CPU để tiết kiệm **`0.51s` wall time** ở `800 MiB` (**ROI `4.4×`**, dải `10–200 MiB` đạt **`> 20×`**); khi chạy mạng LAN/loopback đồng đều siêu nhanh (`> 1 GiB/s`), chỉ cần đặt `--sched static` để tránh hoàn toàn chi phí điều phối.

### 3.4. Kết luận

Lập lịch động EWMA kết hợp work-stealing loại bỏ điểm nghẽn đuôi đa luồng TCP của `croc v11.6.6`: rút ngắn **`42.8% → 90.8%`** thời gian truyền (`1 → 800 MiB`) khi một luồng bị bóp xuống `32 KiB/s`, đồng thời duy trì tùy chọn `--sched static|dynamic` và cung cấp sẵn API `ReenqueueRanges` cho `MRK` mà vẫn tương thích ngược với `croc-base`.

*(Chi tiết nhật ký socket `ss` và phân tích stream bổ sung xem thêm tại [SCH-06_Benchmark_Report.md](./son/SCH-06_Benchmark_Report.md).)*

---

## 4. Cải tiến 3 (`MRK` — Lương Hiển Long): Resume Kiểm chứng Cây Merkle & Sửa Chọn lọc

### 4.1. Vấn đề gốc, Tầm quan trọng & Giải pháp

* **Vấn đề cụ thể cần giải quyết:** Cơ chế resume của `croc v11.6.6` (`utils.MissingChunksFile` trong [croc.go](../croc-main/src/croc/croc.go)) chỉ quét các chunk chứa toàn byte `0x00` và kiểm tra hash cả file một lần ở tận cuối phiên. Khi file tải dở có dù chỉ 1 chunk bị hỏng dữ liệu trên đĩa, hệ thống không phát hiện ra lúc resume và đến cuối phiên sai hash buộc phải **gửi lại toàn bộ 100% file** thêm một vòng.
* **Tầm quan trọng thực tế:** Trong thực tế truyền tệp dung lượng lớn (VM image, bản sao lưu, bộ dữ liệu AI) qua mạng chập chờn hoặc ổ đĩa ghi lỗi ngầm, việc chỉ vì vài chục KiB lỗi mà mất thêm hàng chục phút tải lại cả gigabyte là lãng phí lớn về thời gian và băng thông.
* **Giải pháp kỹ thuật (thêm mới & sửa đổi tường minh):** Kích hoạt tùy chọn qua `--merkle-resume` (thương lượng PAKE `merkle-chunk-resume-v1`, peer cũ tự fallback về kiểm hash cuối file):
  * **Thêm mới [merkle.go](../croc-main/src/merkle/merkle.go):** Dựng cây Merkle nhị phân `SHA-256` theo từng lá `32 KiB` (`RFC 6962`: tiền tố `0x00` cho lá, `0x01` cho nút cha), hỗ trợ `VerifyChunk`.
  * **Thêm mới [resume.go](../croc-main/src/merkle/resume.go):** `ScanResumeFile` dùng worker pool `runtime.NumCPU()` đọc và băm song song phần đã có trên đĩa, trả về hợp nhất `missing ∪ corrupt` để xin bù ngay trong 1 lượt.
  * **Thêm mới [merkle_resume.go](../croc-main/src/croc/merkle_resume.go) & sửa [croc.go](../croc-main/src/croc/croc.go):** Chia lô `TypeMerkleManifest` (`4,096` lá/bản tin), kiểm chứng từng chunk ngay sau bước giải nén `CMP` và lọc trùng `SCH`, rồi gửi `TypeChunkRepairRequest` nối thẳng vào `SCH.ReenqueueRanges` (+ `unmarkReceivedChunkRanges`, tối đa `3` vòng sửa).

### 4.2. Kết quả Thực nghiệm (GitHub Actions Ubuntu Linux, relay loopback `127.0.0.1`, file ngẫu nhiên `10 → 1,000 MiB`, cắt `kill` tại `~50%` và lật 1 byte ở `{0, 3}` chunks — riêng `800 MiB` quét `{0, 1, 3, 5}` chunks, cô lập `--sched static`, $n = 20$)

#### Biểu đồ Line Graph Scaling `10 → 1,000 MiB` & Quét `0–5` Chunk hỏng (`800 MiB`)

![MRK Wire Resent Scaling 10 đến 1000 MiB](./long/assets/mrk_resend_scaling.png)

![MRK Resume Time Scaling 10 đến 1000 MiB](./long/assets/mrk_time_scaling.png)

![MRK Corrupt Chunk Sweep tại 800 MiB](./long/assets/mrk_corrupt_sweep_800m.png)

#### Bảng Tổng hợp Kết quả Nổi bật (`n = 20`)

| Chunk hỏng | Size (`MiB`) | Vòng (`base → upg`) | Wire gửi lại (`base → upg`) | Thời gian (`base → upg`) | Kết quả nổi bật |
|---:|---:|---:|---:|---:|---|
| **`0`** | `100` | `1 → 1` | `49.4 → 49.4 MiB` (`49.4%`) | `0.366s → 0.387s` | Không lỗi: `+0.021s` (`+5.8%`) |
| **`0`** | `800` | `1 → 1` | `399.3 → 401.4 MiB` (`50.2%`) | `1.238s → 1.610s` | Chi phí `+2.10 MiB`, `+0.373s` (`+30.1%`) |
| **`0`** | `1,000` | `1 → 1` | `499.1 → 501.6 MiB` (`50.2%`) | `1.141s → 1.566s` | Chi phí `+2.52 MiB` (`0.25%`), `+0.425s` (`+37.3%`) |
| **`3`** | `100` | **`2 → 1`** | `149.5 → 49.8 MiB` | `0.440s → 0.389s` | **Tiết kiệm `+99.8 MiB`**, nhanh hơn **`+11.6%`** |
| **`3`** | `500` | **`2 → 1`** | `750.0 → 250.6 MiB` | `0.921s → 0.741s` | **Tiết kiệm `+499.3 MiB`**, nhanh hơn **`+19.5%`** |
| **`1 / 3 / 5`** | `800` | **`2 → 1`** | `~1,200 → 401 MiB` (`50.1%`) | `1.62–2.24s → 1.32–1.60s` | **Tiết kiệm `+798.5–+799.1 MiB`**, nhanh hơn **`+18.1%–+28.7%`** |
| **`3`** | `1,000` | **`2 → 1`** | `1,500.6 → 501.7 MiB` | `1.941s → 1.572s` | **Tiết kiệm `+998.9 MiB` (~1 GiB)**, nhanh hơn **`+19.0%`** |

#### Nhận xét từ Biểu đồ

* **Xu hướng đồ thị tách thành hai trạng thái ổn định trên toàn dải `10 → 1,000 MiB`:** Trên `mrk_resend_scaling.png` và `mrk_corrupt_sweep_800m.png`, `croc-upgraded` giữ lượng dữ liệu gửi lại quanh **`49.8%–51.6%` (`1` vòng)** bất kể kích thước hay số chunk hỏng (`1, 3, 5`), trong khi `croc-base` nhảy thẳng lên **`149.2%–150.8%` (`2` vòng)** ngay khi phát sinh lỗi.
* **Giải pháp thể hiện rõ nhất khi có từ `1` chunk hỏng trở lên (đặc biệt dải `500 → 1,000 MiB`):** Nhờ `ScanResumeFile` phát hiện đúng các chunk lật bit ngay lúc bắt đầu, `croc-upgraded` tránh hoàn toàn vòng 2 tải lại 100% file — tiết kiệm **`+499.3 → +998.9 MiB`** lưu lượng mạng và rút ngắn **`18.1%–28.7%`** thời gian khôi phục ngay trên loopback (`800M 3 corrupt`: `2.244s → 1.600s`).
* **Khoảng `0` chunk hỏng không chênh lưu lượng và lộ chi phí băm `SHA-256`:** Khi file sạch hoàn toàn, cả hai bản chỉ cần tải `~50%` phần thiếu trong `1` vòng; `croc-upgraded` không phát sinh lợi ích sửa lỗi mà cộng thêm chi phí truyền manifest và băm lá (`+0.6% → +5.8%` ở `10–100 MiB`; `+0.136s → +0.425s` tương đương `+22.4% → +37.3%` ở `500–1,000 MiB`).

### 4.3. Trade-off

![Phân tích Trade-off MRK: Chi phí băm & CPU khi sạch vs Lợi ích cứu truyền lại](./long/assets/mrk_tradeoff.png)

`MRK` đánh đổi **thời gian/CPU băm `SHA-256` trên đĩa và từng chunk** cùng **dung lượng Merkle manifest** (`~0.25%` file) trong kịch bản sạch `0` lỗi để đổi lấy khả năng sửa chọn lọc khi gặp chunk hỏng:

* **Chi phí đánh đổi thực đo:** Khi `0` chunk hỏng, `croc-upgraded` tăng **`+0.373s`** (`+2.13s` CPU tổng, `+2.10 MiB` wire) ở `800 MiB` và **`+0.425s`** (`+2.49s` CPU tổng, **`+2.52 MiB`** wire — `0.25%` file) ở `1,000 MiB`.
* **Có xứng đáng không & vì sao:** **Hoàn toàn xứng đáng**, vì chi phí bảo hiểm cố định chỉ `< 0.43s` trên loopback (`0.25%` lưu lượng), nhưng khi có dù chỉ `1` chunk lỗi đã cứu tới **`+799 → +999 MiB`** (**`~396×` wire ROI** ở `1,000 MiB`, ROI thời gian **`1.7×`** trên loopback và hàng trăm giây trên WAN thật); cờ `--merkle-resume` cho phép bật/tắt tùy ngữ cảnh.

### 4.4. Kết luận

Resume kiểm chứng bằng cây Merkle `SHA-256` thu hẹp phạm vi bảo vệ toàn vẹn của `croc v11.6.6` từ cả file xuống từng chunk `32 KiB`: giảm lưu lượng gửi lại khi có lỗi từ **`~150%` (`2` vòng) xuống `~50%` (`1` vòng)**, tiết kiệm tới **`+998.9 MiB`** tại `1,000 MiB`, rút ngắn **`18.1%–28.7%`** thời gian khôi phục ở dải `500–1,000 MiB` và vẫn tương thích ngược hoàn toàn với `croc-base`.

*(Chi tiết thiết kế RFC 6962 và thực nghiệm Bài 4 xem thêm tại [MRK-06_Merkle_Resume_Report.md](./long/MRK-06_Merkle_Resume_Report.md).)*

---

## 5. Tổng kết Chung & Hướng Phát triển

### 5.1. Bảng Tổng hợp 3 Cải tiến (`n = 20`)

| Cải tiến | Pain-point của `croc v11.6.6` | Hiệu quả định lượng thực đo | Trade-off & Phạm vi tối ưu |
|---|---|---|---|
| **1. `CMP`** *(Nam)* | Nén cả file theo `256 KiB` đầu với `HuffmanOnly` cố định | **`+16.1%` TP** (`Text 1000M`), **`-3.3%–-5.3%` CPU Recv**, giữ nguyên **`+0.1%`** trên `ZIP` (WAN `80mbit/10ms`) | Tốn `+1.01–1.64s` CPU Sender (**ROI `6.1×–6.7×`**); LAN không nghẽn tắt qua `--adaptive-compress` |
| **2. `SCH`** *(Sơn)* | Hàng đợi tĩnh không đo luồng TCP → kẹt đuôi khi 1 luồng chậm | Rút ngắn **`42.8% → 90.8%`** thời gian (`32 KiB/s`, `1 → 800 MiB`, `1,185 MiB/s`) | Tăng `+0.12s` CPU (`800M`, **ROI `4.4×`**); mạng đều siêu nhanh (`512k ≥ 500M`) chậm `-11.4%→-20%` → chuyển `--sched static` |
| **3. `MRK`** *(Long)* | Resume chỉ quét `0x00`, sai hash cuối gửi lại `100%` file | Giảm wire resend **`~150% (2r) → ~50% (1r)`**, cứu **`+799–999 MiB`**, nhanh hơn **`18.1%–28.7%`** | File sạch `800–1,000M` chậm thêm **`+0.37–0.43s`** (`0.25%` wire); xứng đáng với **`~396×` wire ROI**, opt-in `--merkle-resume` |

### 5.2. Kiểm chứng Tích hợp & Tương thích ngược (`INT-04` — Lê Thành Đức)

Toàn bộ 3 nhánh nâng cấp được ghép vào đường ống thống nhất tại `receiveData` (`AEAD → Lọc trùng SCH → Giải nén 1B CodecHeader CMP → Kiểm chứng Merkle MRK`) và xác minh xanh 100% qua [integration_upgrade_test.go](../croc-main/src/croc/integration_upgrade_test.go) (`go test -race`):

* **`TestUpgradeAllFeaturesTogether`:** Chạy đồng thời cả `CMP + SCH + MRK`, ghi đủ 3 sự kiện telemetry (`chunk_compress`, `stream_stat`, `merkle_verify`) và khớp SHA-256.
* **`TestUpgradeMerkleRepairsChunkCorruptedInTransit`:** Bơm lỗi chunk ngay lúc truyền ở chế độ `--sched dynamic --adaptive-compress`, hoàn tất sửa chọn lọc `32 KiB` trong đúng `1` vòng nhờ `SCH.unmarkReceivedChunkRanges` + `ReenqueueRanges`.
* **`TestUpgradeFallsBackWithLegacyPeer` & `TestUpgradeCompatWithCrocBase`:** Xác nhận fallback mượt về `static` / không Merkle khi gặp peer cũ và truyền nhận thông suốt hai chiều **`New ↔ Base`** với binary `croc-base v11.6.6` thật.

### 5.3. Hạn chế Phép đo & Hướng Phát triển

* **Hạn chế phép đo:** Bộ scaling `n = 20` chạy trên GitHub Actions Ubuntu loopback (dùng `tc netem` giả lập WAN cho `CMP`, `--debug-throttle-worker` cho `SCH`, `CountingProxy` cho `MRK`), nên độ biến động phần cứng VM ở mốc `1,000 MiB` (`SCH 32k` & `MRK 0c/3c`) có thể ảnh hưởng cục bộ tới thời gian tường tuyệt đối.
* **Hướng phát triển:** (1) Bổ sung codec `zstd` tốc độ cao cho `CMP`; (2) Thêm bộ chuyển chế độ tự động `static ↔ dynamic` dựa trên độ lệch tốc độ giữa các socket để vừa cứu nghẽn `32 KiB/s` vừa triệt tiêu overhead trên LAN gigabit; (3) Cache cục bộ danh sách lá Merkle khi truyền tệp đa gigabyte để giảm thời gian quét lại đĩa.
