<!--
File gốc của BaoCao_ThuHoach.pdf (INT-06). Dòng "include" kéo nguyên văn một đoạn từ báo cáo của từng
thành viên, nên ai sửa bài mình thì chỉ cần build lại: python docs/duc/baocao.py build
Các ô đánh dấu ĐIỀN / CHƯA DÁN phải thay hết trước khi nộp; lệnh check sẽ báo nếu còn sót.
-->

<div class="cover" markdown="1">

<p class="cover-school">Môn Lập trình mạng (Network Programming) · Mã học phần INT</p>

<p class="cover-title">BÁO CÁO THU HOẠCH</p>

<p class="cover-subtitle">Lab: Phân tích kiến trúc mạng phân tầng và giao thức truyền dữ liệu với croc<br>và ba nâng cấp giao thức cho croc</p>

**Nhóm:** [ĐIỀN: số nhóm]

| Họ và tên | MSSV | Phụ trách |
|---|---|---|
| [ĐIỀN: họ tên Nam] | [ĐIỀN: MSSV] | Nâng cấp 1: nén thích ứng theo chunk (`CMP`) |
| [ĐIỀN: họ tên Sơn] | [ĐIỀN: MSSV] | Nâng cấp 2: lập lịch chunk động (`SCH`); Bài 2 |
| [ĐIỀN: họ tên Long] | [ĐIỀN: MSSV] | Nâng cấp 3: resume kiểm chứng Merkle (`MRK`); Bài 4 |
| [ĐIỀN: họ tên Đức] | [ĐIỀN: MSSV] | Tích hợp, bộ đo, benchmark, báo cáo (`INT`); Bài 1, Bài 3 |

**Mã nguồn:** <https://github.com/Horuzyn/Croc_Team-2> (thư mục `croc-main/`, fork của croc v11.6.6)

**Ngày nộp:** [ĐIỀN: ngày nộp]

</div>

# Mục lục

<!-- toc -->

# Giới thiệu và phân công

Báo cáo gồm hai phần:

- **Phần A** trả lời 12 câu hỏi C1.1 → C4.3 của đề Lab (`Doc_1`). Mỗi câu kèm ảnh hoặc log do nhóm tự chạy.
- **Phần B** trình bày ba nâng cấp nhóm đã cài vào croc (`Doc_2`). Mỗi nâng cấp có: vấn đề của croc gốc, thiết kế, cách đo, số liệu, phân tích và hạn chế.

| Thành viên | Việc chính | Phần trong báo cáo |
|---|---|---|
| Nam | `CMP-01` → `CMP-06`: đo entropy từng chunk, bỏ nén chunk không nén được, chọn mức nén theo nút thắt CPU hay mạng | B.2 |
| Sơn | `SCH-01` → `SCH-06`: đo tốc độ từng luồng TCP, work-stealing, nhận chunk trùng an toàn | A.2, B.3 |
| Long | `MRK-01` → `MRK-06`: cây Merkle SHA-256 cho từng chunk 32 KiB, resume kiểm chứng, sửa đúng chunk hỏng | A.4, B.4 |
| Đức | `INT-01` → `INT-06`: cờ CLI và telemetry dùng chung, bộ dữ liệu, script đo, tích hợp 3 nhánh, benchmark chính thức, ghép báo cáo | A.1, A.3, B.1, B.5 |

# Phần A. Trả lời câu hỏi Lab (`Doc_1`)

## A.1. Bài 1: Bắt tay, báo hiệu và SPAKE2 (C1.1 – C1.3)

<!-- include baocao/Bai1.md from="### Thiết lập" -->

## A.2. Bài 2: Giám sát socket tầng giao vận (C2.1 – C2.3)

*Phần của Sơn, trích từ [SCH-06 §4](../son/SCH-06_Benchmark_Report.md).*

<!-- include ../son/SCH-06_Benchmark_Report.md from="### 4.1." to="## 5." level=3 -->

## A.3. Bài 3: Wireshark, LAN trực tiếp và qua Relay (C3.1 – C3.3)

<!-- include baocao/Bai3.md from="### Thiết lập" -->

## A.4. Bài 4: Chịu lỗi, resume và toàn vẹn dữ liệu (C4.1 – C4.3)

*Phần của Long, trích từ [MRK-06 Phần I](../long/MRK-06_Merkle_Resume_Report.md).*

<!-- include ../long/MRK-06_Merkle_Resume_Report.md from="### 1. Thiết lập" to="## Phần II" level=3 -->

# Phần B. Ba nâng cấp cho croc (`Doc_2`)

## B.1. Tổng quan và cách đo chung

Cả ba nâng cấp đều **tùy chọn và tự thương lượng**. Trong bước bắt tay PAKE, mỗi bên gửi danh sách tính năng mình hỗ trợ. Một tính năng chỉ bật khi **cả hai bên** cùng có. Gặp peer là croc gốc, bản nâng cấp tự quay về hành vi của croc 11.6.6, nên vẫn truyền được với croc gốc theo cả hai chiều (kiểm ở mục B.5).

| Nâng cấp | Cờ dòng lệnh | Tên tính năng khi thương lượng | Mặc định |
|---|---|---|---|
| 1. Nén thích ứng theo chunk | `--adaptive-compress` (bên gửi) | `adaptive-chunk-compress-v1` | Tắt |
| 2. Lập lịch chunk động | `--sched static\|dynamic` | `dynamic-chunk-sched-v1` | `dynamic` |
| 3. Resume kiểm chứng Merkle | `--merkle-resume` | `merkle-chunk-resume-v1` | Tắt |

Cờ chung `--metrics-out FILE` ghi telemetry dạng JSONL. Mỗi nâng cấp có một loại sự kiện: `chunk_compress`, `stream_stat`, `merkle_verify`. Các script đo đọc file này.

**Bộ đo chung (INT-02, INT-03).**

- `croc-base`: build từ croc 11.6.6 gốc (commit `9e435c2`).
- `croc-upgraded`: build từ nhánh đã tích hợp.
- Bộ dữ liệu: text 200 MiB, ZIP 200 MiB, ngẫu nhiên 800 MiB (`/dev/urandom`, đúng quy định của đề), mixed 200 MiB. Mỗi file có SHA-256 đối chứng.
- Script: `bench_adaptive_compress.py`, `bench_dynamic_sched.py`, `bench_merkle_resume.py`, `plot_results.py` trong `croc-main/scripts/`.
- Mỗi lượt truyền có relay riêng. Thời gian đo từ lúc chạy receiver đến khi receiver thoát, gồm cả bắt tay. Lượt nào sai SHA-256 thì bị loại khỏi thống kê.

<!-- include INT-04_05_Ket_Qua.md from="**Điều kiện đo:**" to="### 3.1." -->

Nam đo thêm nâng cấp 1 trên GitHub Actions: Linux, `tc netem` giả lập WAN, nhiều lượt hơn. Các số đó ghi rõ nguồn trong mục B.2.

## B.2. Nâng cấp 1: Nén thích ứng theo từng chunk (Nam)

*Trích từ [CMP-06](../nam/CMP-06_Benchmark_Report.md).*

**Vấn đề của croc gốc.** croc 11.6.6 quyết định nén **một lần cho cả file** bằng cách đọc mẫu tối đa 256 KiB đầu file, rồi nén mọi chunk ở cùng một mức `HuffmanOnly`. File trộn lẫn phần nén được và phần không nén được sẽ bị quyết định sai cho một trong hai phần. Mức nén cũng không đổi theo việc nút thắt nằm ở CPU hay ở mạng.

<!-- include ../nam/CMP-06_Benchmark_Report.md from="> **Nguồn số liệu thực nghiệm:**" to="## 7." level=3 -->

## B.3. Nâng cấp 2: Lập lịch chunk động giữa các luồng TCP (Sơn)

*Trích từ [SCH-06](../son/SCH-06_Benchmark_Report.md); thiết kế chi tiết ở [SCH-01](../son/SCH-01_Dynamic_Scheduler_Plan.md) → [SCH-05](../son/SCH-05_Idempotent_Receive_Plan.md).*

**Vấn đề của croc gốc.** croc gửi một file qua 4 kết nối TCP dữ liệu song song, mỗi chunk 32 KiB. Các luồng lấy offset kế tiếp từ một hàng đợi chung, nên luồng chậm tự nhận ít chunk hơn. Nhưng **chunk mà luồng chậm đang giữ thì không ai lấy lại được**. Ở cuối file, khi các luồng nhanh đã hết việc, cả lượt truyền phải chờ luồng chậm gửi xong chunk cuối của nó. croc gốc cũng không đo tốc độ từng luồng, nên không biết luồng nào đang nghẽn.

**Thiết kế.**

| Thành phần | Vai trò |
|---|---|
| `StreamTracker` (SCH-02) | Đo thông lượng từng luồng bằng EWMA, xếp luồng vào nhóm nhanh, bình thường, chậm so với trung vị. Phát hiện luồng treo giữa lệnh gửi. Ghi `stream_stat` mỗi 200 ms. |
| `adaptiveChunkScheduler` (SCH-01, SCH-03) | Cấp chunk theo thứ tự: chunk cần gửi lại → chunk đang bay quá lâu (quá 3 lần trung vị) → chunk mới → ở cuối phiên, lấy lại ngay chunk của luồng chậm. |
| Bảo vệ luồng chậm (SCH-03) | Luồng chậm phải nghỉ một khoảng ngắn giữa các chunk và không được nhận chunk mới khi file sắp hết. Nếu không còn luồng khỏe thì bỏ mọi hạn chế, để không bị kẹt. |
| Tích hợp bên gửi (SCH-04) | Thương lượng `dynamic-chunk-sched-v1`; peer cũ thì dùng `static`. Có API `ReenqueueRanges` để nâng cấp 3 xin gửi lại chunk hỏng. Cờ thử nghiệm `--debug-throttle-worker <id>:<tốc độ>` bóp một luồng. |
| Bên nhận idempotent (SCH-05) | Chunk bị gửi hai lần do work-stealing chỉ được ghi đĩa và tính tiến độ **một lần**. |

<!-- include ../son/SCH-06_Benchmark_Report.md from="## 2. Thiết kế" to="Tái tạo hai hình" level=3 -->

## B.4. Nâng cấp 3: Resume kiểm chứng bằng cây Merkle (Long)

*Trích từ [MRK-06 Phần II](../long/MRK-06_Merkle_Resume_Report.md).*

<!-- include ../long/MRK-06_Merkle_Resume_Report.md from="### 1. Vấn đề" to="## Phần III" level=3 -->

## B.5. Tích hợp và tương thích ngược (Đức)

*Trích từ [INT-04](INT-04_05_Ket_Qua.md).*

<!-- include INT-04_05_Ket_Qua.md from="## 1. Bản đã kiểm thử" to="## 3. INT-05" level=3 -->

# Kết luận

## Kết quả chính

| Nâng cấp | Tình huống có lợi | Kết quả đo | Cái giá phải trả |
|---|---|---|---|
| 1. Nén thích ứng | Mạng chậm hơn CPU; dữ liệu nén được hoặc trộn lẫn | WAN 80 Mbit/s, RTT 10 ms: text **+20,6%** thông lượng (P50), mixed **+8,0%**, ZIP không đổi | Trên localhost text chậm hơn 6,0%, do đo entropy và nén từng chunk. Các loại dữ liệu khác lệch ≤ 1% |
| 2. Lập lịch động | Một luồng TCP bị nghẽn | Một luồng bị bóp 32 KiB/s: thời gian **giảm 32,5%**, ngang croc gốc không bị bóp. Bóp 512 KiB/s: giảm 4,5% | Chunk bị lấy lại có thể đi trên dây hai lần. CPU bên gửi tăng nhẹ (0,80 → 0,84 s ở mức bóp 32 KiB/s) |
| 3. Resume Merkle | Cắt kết nối, file dở dang có chunk hỏng | 1–5 chunk hỏng: chỉ gửi lại **47,7–49,9%** file trong 1 vòng; croc gốc gửi lại **148,6–149,3%** trong 2 vòng. Resume nhanh hơn 26–29% | Không có chunk hỏng thì chậm hơn khoảng 0,27 s, do phải băm lại phần đã có |

Cả ba nâng cấp chạy cùng nhau mà không xung đột. Gặp croc gốc thì tự lùi về hành vi cũ, và đã truyền được với binary croc 11.6.6 thật theo cả hai chiều.

Về Lab: TCP chỉ lo việc truyền tin cậy **trong một kết nối đang sống**. Những việc vượt quá một kết nối thì tầng ứng dụng phải tự làm: chia file ra nhiều luồng, nhận biết luồng nghẽn, nhớ đã nhận đến đâu sau khi tiến trình chết, kiểm tra từng chunk trên đĩa. Ba nâng cấp của nhóm đều thuộc nhóm việc này.

## Hạn chế

- Phần lớn số đo chạy trên **một máy**: relay localhost, hoặc VM của GitHub Actions có `tc netem` giả lập WAN. Chưa đo trên Internet thật có mất gói.
- Nâng cấp 2: luồng chậm được giả lập bằng giới hạn tốc độ ở tầng ứng dụng, chỉ áp được cho bản nâng cấp. croc gốc chỉ có số không bóp để tham chiếu. Script đã có chế độ bóp bằng `tc` cho cả hai bản (`--throttle tc`), nhưng chưa chạy.
- Nâng cấp 2 và 3 chỉ chạy 3 lượt mỗi cấu hình. CPU trên Windows đo với độ phân giải khoảng 15,6 ms, nên chênh lệch CPU nhỏ chưa đủ tin cậy.

## Hướng phát triển

- Đo lại cả ba nâng cấp giữa hai máy thật, trên đường truyền có RTT lớn và mất gói. Bóp băng thông bằng `tc` cho cả croc gốc.
- Cho ngưỡng "chunk bay quá lâu" của nâng cấp 2 tự điều chỉnh theo RTT, thay vì cố định 3 lần trung vị.
- Nâng cấp 3: lưu cây Merkle đã kiểm xuống đĩa, để lần resume sau khỏi băm lại phần đã đúng. Với file rất lớn, gửi manifest dần theo đoạn thay vì gửi một lần lúc đầu.
- Nâng cấp 1: thử thêm bộ nén nhanh hơn `flate` (ví dụ zstd), chọn qua cùng cơ chế thương lượng.

# Phụ lục

## Tái hiện số liệu

<!-- include INT-04_05_Ket_Qua.md from="## 4. Tái hiện toàn bộ" skip=1 -->

## Tệp nộp kèm

- `BaoCao_ThuHoach.pdf`: báo cáo này.
- `Captures/lab_croc_lan.pcapng`: Bài 3, kịch bản A (LAN trực tiếp).
- `Captures/lab_croc_relay.pcapng`: Bài 3, kịch bản B (qua Relay).
