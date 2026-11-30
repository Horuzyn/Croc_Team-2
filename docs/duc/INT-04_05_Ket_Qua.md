# INT-04 & INT-05: Tích hợp và kết quả benchmark chính thức

> **Phụ trách:** Đức (`INT`) · **Nhánh:** `feat/update_duc` · **Ngày đo:** 29/11/2026
>
> Số liệu ở đây dành cho **Nam (`CMP-06`)**, **Sơn (`SCH-06`)** và **Long (`MRK-06`)** phân tích, và cho phần benchmark của báo cáo chung (`INT-06`).

## 1. Bản đã kiểm thử

Nhánh `feat/update_duc` gộp phần của cả 4 người:

| Nhánh gộp vào | Nội dung |
|---|---|
| `main` (PR #1) | Sơn: SCH-01 → SCH-05 |
| `feat/cmp-adaptive` | Nam: CMP-01 → CMP-06 |
| `duc` | Đức: INT-01 → INT-03 |
| `LongMRK` | Long: MRK-01 → MRK-05 |

Khi gộp `LongMRK`, có 8 chỗ xung đột trong `croc.go` và `tailcat_negotiation.go`. 7 chỗ chỉ là hai bên cùng thêm dòng. Chỗ còn lại cần thêm code nối trong `receiveData` (commit `d40bd46`):

- Kiểm tra Merkle (`verifyIncomingChunk`) chạy trên dữ liệu **đã giải nén** (`chunkData` của CMP-04), **sau** bước lọc chunk trùng của SCH-05.
- Trước mỗi lượt sửa chunk hỏng, gọi `unmarkReceivedChunkRanges` (API Sơn mở ở SCH-04/05). Thiếu lời gọi này thì ở chế độ dynamic, chunk gửi lại bị coi là trùng và lượt sửa **treo vĩnh viễn**. Test 3 ở mục 2 bắt đúng lỗi này.

## 2. INT-04: Kiểm thử tích hợp

File [`integration_upgrade_test.go`](../../croc-main/src/croc/integration_upgrade_test.go) có 4 test:

| Test | Kiểm tra gì |
|---|---|
| `TestUpgradeAllFeaturesTogether` | Bật cả CMP + SCH + MRK, truyền 2 file (log nén được và dữ liệu ngẫu nhiên), luồng 0 bị bóp 256 KiB/s. Hai bên thương lượng đủ 3 tính năng, có đủ 3 sự kiện `chunk_compress`, `stream_stat`, `merkle_verify`, SHA-256 khớp. |
| `TestUpgradeFallsBackWithLegacyPeer` | Bản mới với một peer tắt tính năng, cả hai chiều. Thương lượng lùi về `static`, không bật Merkle, file vẫn đúng. |
| `TestUpgradeMerkleRepairsChunkCorruptedInTransit` | Một chunk hỏng **trong lúc truyền** khi đang bật dynamic + nén thích ứng. Đúng 1 vòng sửa, gửi lại đúng 32 KiB, file đúng. |
| `TestUpgradeCompatWithCrocBase` | Ma trận **New↔Base với binary croc-base thật**: bản mới gửi → croc-base nhận, và croc-base gửi → bản mới nhận. Chỉ chạy khi đặt `CROC_BASE_BIN`; CI tự bỏ qua. |

Cách chạy (trong `croc-main/`):

```bash
go test ./src/croc -run TestUpgrade                       # 3 test đầu
CROC_BASE_BIN=bin/croc-base go test ./src/croc -run TestUpgrade   # thêm ma trận New↔Base
CGO_ENABLED=1 go test -race ./src/croc -run TestUpgrade
```

**Kết quả trên máy Windows 11 (29/11):**

- 4/4 test đạt khi chạy 3 lần liên tiếp. `-race` đạt, không có data race.
- Toàn bộ `go test ./...` (kể cả `-race` cho `compress`, `merkle`, `telemetry`, `croc`): danh sách test hỏng **giống hệt `main` trước khi gộp**. Đó toàn là test có sẵn không chạy được trên Windows (symlink, installer…), việc gộp không thêm lỗi nào.
- CI GitHub trên `feat/update_duc`: Go vet & unit, Go race detector, Cross-platform smoke build, Docs check đều đạt.

## 3. INT-05: Benchmark chính thức

**Điều kiện đo:**

- `croc-base` (upstream 11.6.6, commit `9e435c2`) so với `croc-upgraded` (build từ `feat/update_duc`), mỗi cấu hình **3 lượt, lấy trung vị**.
- Relay riêng trên `127.0.0.1`, 4 luồng dữ liệu, **không giới hạn băng thông mạng**.
- Windows 11, 24 luồng CPU. Bộ dữ liệu INT-02: text/zip/mixed 200 MiB, random 800 MiB.
- Mọi lượt truyền đều đạt, SHA-256 khớp 100%.
- Dữ liệu thô: `croc-main/tmp/results/int05-20261129/` (không đưa lên git). Bảng tổng hợp: [`assets/int05/`](assets/int05/cmp_summary.csv).

### 3.1. Nén thích ứng (CMP) — cho Nam

![Nén theo dữ liệu](assets/int05/cmp.png)

| Dữ liệu | base MiB/s | upgraded MiB/s | Chênh | CPU sender base → upgraded (s) | CPU receiver base → upgraded (s) |
|---|---|---|---|---|---|
| Text 200 MiB | 361,3 | 374,9 | +3,8% | 0,484 → 0,703 | 1,516 → 1,469 |
| ZIP 200 MiB | 589,6 | 577,5 | −2,1% | 0,188 → 0,219 | 0,453 → 0,438 |
| Random 800 MiB | 850,7 | 822,7 | −3,3% | 0,828 → 0,797 | 1,359 → 1,266 |
| Mixed 200 MiB | 455,9 | 438,1 | −3,9% | 0,391 → 0,578 | 1,000 → 0,953 |

**Lưu ý khi phân tích:**

- Trên localhost, mạng không phải nút thắt. Vì vậy bản nâng cấp gần như không đổi thông lượng (±4%). Lợi ích chính của nén thích ứng (tránh nén dữ liệu không nén được, chọn mức nén theo nút thắt CPU/mạng) sẽ lộ rõ hơn trên đường truyền chậm.
- CPU receiver giảm nhẹ ở mọi loại dữ liệu (−3% đến −7%).
- CPU sender **tăng** với text và mixed, do lấy mẫu entropy và nén theo từng chunk.
- CPU đo bằng `GetProcessTimes`, độ phân giải khoảng 15,6 ms, nên chênh lệch dưới 0,05 s chưa đủ tin cậy.

### 3.2. Lập lịch động (SCH) — cho Sơn

Luồng 0 bị bóp bằng `--debug-throttle-worker 0:<rate>` (chỉ tác dụng ở sender). File 800 MiB.

![Lập lịch chunk](assets/int05/sch.png)

| Luồng bị bóp | static (s) | dynamic (s) | Nhanh hơn | Chunk lấy lại (dynamic) |
|---|---|---|---|---|
| 512 KiB/s | 0,990 | 0,945 | 4,5% | 17 |
| 32 KiB/s | 1,373 | 0,927 | **32,5%** | 4 |
| *(tham chiếu) croc-base không bóp* | 0,938 | | | |

**Lưu ý khi phân tích:**

- Ở chế độ static, các luồng vẫn lấy chunk từ một hàng đợi chung (giống croc gốc), nên luồng chậm tự nhận ít chunk. Dynamic chỉ hơn ở **đoạn cuối file**: lấy lại chunk 32 KiB đang kẹt ở luồng chậm. Luồng càng chậm thì chunk kẹt càng lâu, nên 32 KiB/s chênh rõ còn 512 KiB/s gần như không.
- Khi bị bóp, dynamic xong nhanh ngang croc-base **không bị bóp**: luồng chậm gần như không làm chậm cả lượt truyền.
- croc-base không có cờ bóp luồng nên chỉ có số không bóp. Muốn bóp cả croc-base thì dùng `bench_dynamic_sched.py --throttle tc` (Linux, root). Cách này chưa chạy thử trên máy thật.
- Mẫu `stream_stat` từng luồng: [`assets/int05/sch_streams.csv`](assets/int05/sch_streams.csv). Trên localhost, `throughput_bps` do croc ước lượng rất lớn (lệnh gửi trả về ngay khi vào bộ đệm socket), nên đừng dùng nó làm thông lượng thật.

### 3.3. Resume kiểm chứng Merkle (MRK) — cho Long

Cắt kết nối (kill cả hai bên) khi đã nhận khoảng 50% file 800 MiB, lật 1 byte trong N chunk đã nhận, rồi resume.

![Resume sau khi cắt](assets/int05/mrk.png)

| Chunk hỏng | base: gửi lại | upgraded: gửi lại | base: số vòng | upgraded: số vòng | Resume base → upgraded (s) |
|---|---|---|---|---|---|
| 0 | 49,0% file | 49,4% file | 1 | 1 | 1,29 → 1,57 |
| 1 | **148,6%** | **47,7%** | 2 | 1 | 2,30 → 1,64 |
| 3 | **148,7%** | **49,2%** | 2 | 1 | 2,21 → 1,64 |
| 5 | **149,3%** | **49,9%** | 2 | 1 | 2,20 → 1,63 |

**Lưu ý khi phân tích:**

- Khoảng 49% là phần file còn thiếu sau khi cắt, bên nào cũng phải gửi.
- Khi có chunk hỏng, croc-base không nhận ra lúc resume (nó chỉ tìm chunk toàn byte 0). Đến cuối, hash cả file sai, nên croc-base phải **gửi lại toàn bộ 800 MiB lần nữa**: tổng khoảng 149%, mất 2 vòng.
- Bản nâng cấp kiểm cây Merkle, xin thêm đúng N chunk hỏng (N × 32 KiB), xong trong 1 vòng. Tiết kiệm khoảng **795–807 MiB mỗi lần** và resume nhanh hơn 26–29%.
- Khi không có chunk hỏng, bản nâng cấp chậm hơn khoảng 0,3 s. Đó là chi phí dựng và kiểm cây Merkle.
- Lệnh tái hiện: `python scripts/bench_merkle_resume.py --new bin/croc-upgraded --corrupt-chunks 0 1 3 5 --repeats 3`. Kịch bản Bài 4 (MRK-06) dùng được script này: `--cut ss` cho `ss -K` trên Linux, `--corrupt FILE --chunks N` để làm hỏng file bằng tay.

## 4. Tái hiện toàn bộ

```bash
cd croc-main
bash scripts/build-croc-base.sh                 # bin/croc-base
go build -o bin/croc-upgraded .                 # từ feat/update_duc
bash scripts/gen-datasets.sh --out-dir tmp/datasets
python scripts/bench_adaptive_compress.py --new bin/croc-upgraded --types text zip random mixed --repeats 3 --out OUT/cmp
python scripts/bench_dynamic_sched.py     --new bin/croc-upgraded --repeats 3 --out OUT/sch
python scripts/bench_merkle_resume.py     --new bin/croc-upgraded --corrupt-chunks 0 1 3 5 --repeats 3 --out OUT/mrk
python scripts/plot_results.py --input OUT --out OUT/plots
```
