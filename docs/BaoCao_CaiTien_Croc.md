# Báo cáo Cải tiến Giao thức & Hiệu suất cho `croc` (`Croc_Team-2`)

> **Nhóm thực hiện:** `Croc_Team-2` (`Nam · CMP` · `Sơn · SCH` · `Long · MRK` · `Đức · INT`)  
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

## 3. Cải tiến 2 (`SCH` — Sơn): Lập lịch Chunk Động & Work-Stealing đa luồng TCP

> **[Đang chờ hoàn thiện theo chuẩn mẫu Cải tiến 1]** — Sẽ điền đầy đủ theo đúng khung: Pain-point (tail latency khi luồng TCP nghẽn) & nơi sửa/thêm (`stream_metrics.go`, `chunk_scheduler.go`, `croc.go`) → Biểu đồ (`sch.png`, `streams-32k.png`, `streams-512k.png`) & Bảng nổi bật (`-32.5%` ở `32 KiB/s`) + 3 gạch nhận xét → Trade-off (cạnh tranh/gửi trùng & giới hạn đo) → Kết luận.

---

## 4. Cải tiến 3 (`MRK` — Long): Resume Kiểm chứng Cây Merkle & Sửa Chọn lọc

> **[Đang chờ hoàn thiện theo chuẩn mẫu Cải tiến 1]** — Sẽ điền đầy đủ theo đúng khung: Pain-point (hỏng chunk âm thầm dẫn tới truyền lại 100% file) & nơi sửa/thêm (`src/merkle/`, `file_manifest.go`, `croc.go` ↔ `SCH.ReenqueueRanges`) → Biểu đồ (`mrk.png`) & Bảng nổi bật (`149% / 2 vòng` → `48–50% / 1 vòng`, tiết kiệm `~800 MiB`) + 3 gạch nhận xét → Trade-off (chi phí băm `+0.28s` khi 0 chunk hỏng) → Kết luận.

---

## 5. Tổng kết Chung & Hướng Phát triển

> **[Đang chờ hoàn thiện sau khi ghép Cải tiến 2 & 3]** — Bảng tổng hợp 3 cải tiến (*Pain-point → Cải tiến → Mức tăng/tiết kiệm → Đánh đổi*), kiểm chứng tích hợp `INT-04`, hạn chế phép đo và hướng phát triển.
