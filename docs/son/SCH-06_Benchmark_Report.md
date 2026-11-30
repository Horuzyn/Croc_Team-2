# SCH-06 — Thông lượng từng luồng, Work-Stealing và Bài 2

> **Phụ trách:** Sơn · **Ngày:** 30/11/2026 · **Nhánh:** `feat/sch-06-report`
>
> **Bàn giao:** [INT-06](../duc/INT-06_BaoCao_KhungSuon.md) · [Task SCH](../02_Son_SCH_Dynamic_Scheduling.md) · [Doc_1](../../Doc_1.md) · [Doc_2](../../Doc_2.md)

**Kết luận:** SCH-06 đủ đầu vào để thực hiện: SCH-01–05 và INT-04–05 đã có trong commit `70338b0`. Số liệu INT-05 cho thấy dynamic giảm thời gian truyền **4,54%** khi worker 0 bị bóp 512 KiB/s và **32,47%** khi bị bóp 32 KiB/s. Phần bàn giao này có đồ thị từng worker, lời giải C2.1–C2.3, ảnh terminal thật và log kiểm chứng.

**Giới hạn nộp Lab:** phép đo socket bổ sung dùng **hai tiến trình trên cùng một máy Linux**, receiver nối loopback; chưa thay thế thực nghiệm giữa hai máy A/B theo Doc_1. INT-06 cần đối chiếu ảnh hai máy của nhóm hoặc chạy lại hướng dẫn §5 trước khi nộp cuối. Không có kết quả WAN, packet loss hoặc BDP thực nghiệm trong tài liệu này.

## 1. Điều kiện bắt đầu và nguồn bằng chứng

| Đầu vào | Bằng chứng có sẵn | Kết luận |
|---|---|---|
| SCH-01–05 | [Scheduler](../../croc-main/src/croc/chunk_scheduler.go), [tracker](../../croc-main/src/croc/stream_metrics.go), [live TCP tests](../../croc-main/src/croc/dynamic_sched_test.go) | Có mã và test |
| Tích hợp INT-04 | [Kết quả tích hợp](../duc/INT-04_05_Ket_Qua.md), [integration tests](../../croc-main/src/croc/integration_upgrade_test.go) | Đã tích hợp CMP/SCH/MRK |
| Benchmark INT-05 | [sch_summary.csv](../duc/assets/int05/sch_summary.csv), [sch_streams.csv](../duc/assets/int05/sch_streams.csv) | Có 3 lượt/cấu hình; 192 mẫu stream của 12 lượt static/dynamic |
| Hạ tầng | [bench_dynamic_sched.py](../../croc-main/scripts/bench_dynamic_sched.py) | Có thể tái hiện |
| Nơi nhận báo cáo | [Khung INT-06](../duc/INT-06_BaoCao_KhungSuon.md) | Chờ ghép bài |

CSV là nguồn đã commit từ INT-05. JSONL gốc của Đức không có trong Git; báo cáo không tuyên bố đã kiểm lại JSONL đó. Số lần truyền đạt và SHA-256 của INT-05 dẫn theo kết quả Đức công bố. Lượt lab Linux ở §4 được chạy và kiểm SHA-256 riêng.

## 2. Thiết kế và ý nghĩa phép đo

Static đã dùng **hàng đợi chung**: worker xong chunk sẽ lấy chunk tiếp theo. Vì vậy không mô tả baseline là chia cố định 25% file cho mỗi luồng. Điểm yếu còn lại là chunk đang giữ bởi worker chậm có thể kéo dài đuôi phiên.

Dynamic bổ sung đo EWMA tốc độ từng worker, phân loại theo pool, cooldown cho luồng chậm và cấp bản sao chunk quá hạn cho worker khác. Scheduler giới hạn một primary và một stealer cho mỗi chunk; receiver chỉ cộng tiến độ một lần nhờ cơ chế idempotent. Cơ chế này giảm chờ chunk ở tầng ứng dụng, không thay thuật toán retransmission của TCP. Peer không hỗ trợ `dynamic-chunk-sched-v1` được fallback static.

INT-05 chạy Windows 11, relay `127.0.0.1`, 4 data streams, file ngẫu nhiên **838.860.800 byte = 800 MiB**, 3 lượt/cấu hình. Cờ `--debug-throttle-worker 0:<rate>` chỉ bóp worker 0 phía sender. `croc-base` không có cờ này nên số base là tham chiếu **không bóp**, không phải đối chứng bị bóp tương đương.

- `seconds`: từ khi khởi chạy receiver tới khi receiver thoát, gồm bắt tay.
- `t_seconds`: từ **mẫu telemetry đầu tiên** của từng lượt, không cùng mốc với `seconds`.
- `throughput_bps`: **byte/s** ước lượng từ thời gian gửi ở ứng dụng; biểu đồ đổi sang MiB/s bằng cách chia `2^20`. Đây không phải bit/s hoặc goodput đo trên dây.
- `inflight`: trạng thái chunk đang gửi tại lúc lấy mẫu; không phải tổng byte TCP chưa ACK.
- `stolen_chunks`: số lần cấp chunk theo cơ chế steal, cộng dồn theo worker được cấp. Tổng một lượt = tổng **giá trị lớn nhất của từng worker**, không cộng mọi hàng CSV. Không suy ra số byte trùng thực tế từ bộ đếm này.

## 3. Kết quả Benchmark #2 của Doc_2

### 3.1. Thời gian hoàn thành và chi phí

![Tổng hợp INT-05](../duc/assets/int05/sch.png)

| Worker 0 | Static (s) | Dynamic (s) | Thời gian tiết kiệm | Giảm thời gian | Static → Dynamic (MiB/s) | Median steal |
|---|---:|---:|---:|---:|---:|---:|
| 512 KiB/s | 0,990162 | 0,945211 | 0,044951 s | **4,5398%** | 807,9485 → 846,3720 | 17 |
| 32 KiB/s | 1,372796 | 0,927087 | 0,445709 s | **32,4672%** | 582,7523 → 862,9180 | 4 |

`Giảm thời gian = (T_static − T_dynamic) / T_static × 100%`. Đây khác phần trăm tăng thông lượng. Base không bóp có median 0,937807 s, 853,0540 MiB/s; dynamic trong hai cấu hình trên ở gần mức tham chiếu đó, chưa đủ để kết luận nhanh hơn base nói chung.

Khi worker 0 bị bóp mạnh, thời gian gửi một chunk 32 KiB có thể kéo dài khoảng một giây; các luồng nhanh hoàn thành phần lớn file trước. Việc lấy lại chunk ở đuôi vì thế có giá trị lớn hơn so với mức bóp 512 KiB/s. Đây là cách giải thích phù hợp với dữ liệu và cơ chế scheduler, không phải kết quả đo riêng từng nguyên nhân.

Chi phí CPU cũng cần ghi nhận: tại 32 KiB/s, CPU sender median tăng từ 0,796875 lên 0,843750 s; receiver từ 1,343750 lên 1,375000 s. Tại 512 KiB/s, sender giữ 0,734375 s, receiver từ 1,281250 lên 1,296875 s. Độ phân giải CPU Windows khoảng 15,6 ms và chỉ có 3 lượt; không kết luận chắc từ chênh nhỏ.

### 3.2. Đồ thị từng luồng TCP theo thời gian

![Worker throughput, inflight và steal ở 512 KiB/s](assets/sch06/streams-512k.png)

![Worker throughput, inflight và steal ở 32 KiB/s](assets/sch06/streams-32k.png)

Mỗi hình gồm static/dynamic với **cùng trục thời gian**. Màu đỏ là worker 0 bị bóp; xanh lam, xanh lá, tím là worker 1–3. Đường đậm là lượt 1, đường nhạt là lượt 2–3; không gộp các lượt thành một đường trung bình. Trục tốc độ dùng log để nhìn được luồng chậm. Đồ thị inflight dịch mỗi worker thêm `0,035 × worker_id` để các đường 0/1 không che nhau. Đường nối/bậc chỉ hỗ trợ đọc các mẫu rời rạc, không xác định thời điểm chuyển trạng thái chính xác giữa hai mẫu.

**Quan sát có thể kiểm lại từ CSV:**

- Static/32k, lượt 1: tại `t=0,400452 s`, worker 1–3 đã `inflight=0`, trong khi worker 0 vẫn bằng 1 đến mẫu `0,800392 s`; flush cuối ở `0,803130 s`. Tốc độ ước lượng cũ của worker rảnh vẫn còn cao, nên cần đọc cùng inflight.
- Dynamic/32k, lượt 1: flush cuối ở `0,384609 s`, mọi worker về `inflight=0`; maxima steal của worker 0–3 là `0/0/1/2`, tổng **3**. Tổng các lượt là **3, 5, 4**, median **4**. Không lấy số 4 của median gán cho riêng lượt 1.
- 512k: flush cuối static ở `0,425758–0,427298 s`, dynamic ở `0,391931–0,404319 s`. Tổng steal dynamic là **17, 12, 17**, median **17**.

Các mốc flush trên có gốc thời gian là mẫu đầu, không dùng thay thời gian end-to-end trong bảng §3.1. Độ phân giải 200 ms làm phiên dưới một giây có ít mẫu.

**Giới hạn diễn giải:** worker nhanh có giá trị hàng chục nghìn MiB/s vì ghi vào socket buffer trả về rất nhanh. Spike của worker 0 ở flush cuối không chứng minh đường truyền bị bóp đã phục hồi: tracker cập nhật/trả trạng thái khi chunk hoàn tất hoặc bị hủy chờ. Không tích phân đường EWMA để tính tổng byte, không suy ra >85% chunk của worker nhanh từ CSV này. Tiêu chí >85% được kiểm riêng bằng `LastSenderWorkerChunks()` và bộ đếm receiver trong `TestSCH05_SingleStreamThrottled512KBpsFastStreamsCarryOver85Percent`.

Tái tạo hai hình, từ thư mục gốc repo:

```bash
python3 -m venv /tmp/sch06-plot-env
/tmp/sch06-plot-env/bin/pip install matplotlib
MPLCONFIGDIR=/tmp/sch06-mpl /tmp/sch06-plot-env/bin/python docs/son/plot_sch06.py
```

Script [plot_sch06.py](plot_sch06.py) đọc trực tiếp CSV đã commit. Muốn đo lại thay vì vẽ lại, dùng script benchmark của Đức và lưu vào thư mục kết quả mới; không trộn kết quả Linux mới vào bảng Windows này.

## 4. Bài 2 — Quan sát socket và trả lời C2.1–C2.3

### 4.1. Thiết lập và bằng chứng

Binary được build từ `70338b0eccc9a671ca91aa576bded193fdb8fd3d`, Go 1.27.3 linux/amd64. Sender và receiver là hai tiến trình trên `sonsiunhan-MSI`, local relay nhúng ở sender, cổng TCP `19009–19013`; `--local`, `--no-compress`, `--sched dynamic`. Sender dùng `--throttleUpload 25M` để kéo dài cửa sổ quan sát. Đây là giới hạn upload tổng, khác phép bóp riêng worker của INT-05.

![Terminal thực: 5 TCP receiver và UDP discovery sender, có username/hostname](assets/sch06/lab-sockets.png)

Ảnh chụp **terminal xterm/bash thật trên display ảo Xvfb**, lúc tiến trình Croc đang chạy; không dựng ảnh từ văn bản. Prompt `sonsiunhan@sonsiunhan-MSI` và giờ chụp `2026-11-30T19:49:35+07:00` hiện trong ảnh. [Transcript nguyên gốc](assets/sch06/terminal.txt) giữ cả ký tự điều khiển terminal. [Snapshot socket](assets/sch06/sockets.txt) được lấy riêng ngay trước ảnh nên Recv-Q/Send-Q có thể khác; các endpoint và PID giống nhau.

Bằng chứng bổ sung: [sender.log](assets/sch06/sender.log), [receiver.log](assets/sch06/receiver.log), [lab.json](assets/sch06/lab.json) chứa lệnh, PID, commit, hash binary và hash file. Dữ liệu ngẫu nhiên từ `/dev/urandom`; hai tiến trình thoát mã **0**, SHA-256 nguồn/đích cùng là:

```text
0b5f1e5239fe889725ab806e7312f13134fa136a378ee159da955b3af54496af
```

File đích được cấp trước kích thước 838.860.800 byte; dòng `stat` trong ảnh chỉ xác nhận kích thước logic, không chứng minh đã truyền xong. Kết quả hoàn tất dựa trên exit code, log 100% và SHA-256 sau khi hai tiến trình thoát.

### 4.2. C2.1 — Đếm và liệt kê TCP ESTABLISHED

Phạm vi đếm là **receiver PID 299030**, tránh đếm cả hai đầu cùng một kết nối khi chạy trên một máy. Kết quả đúng **5 socket TCP ESTABLISHED** (`ss` viết tắt `ESTAB`):

| # | Local endpoint (receiver) | Peer endpoint (relay trong sender) | Vai trò |
|---|---|---|---|
| 1 | `127.0.0.1:58996` | `127.0.0.1:19009` | Control: bắt tay, metadata, điều khiển phiên |
| 2 | `127.0.0.1:38586` | `127.0.0.1:19010` | Data stream |
| 3 | `127.0.0.1:39098` | `127.0.0.1:19011` | Data stream |
| 4 | `127.0.0.1:41972` | `127.0.0.1:19012` | Data stream |
| 5 | `127.0.0.1:45118` | `127.0.0.1:19013` | Data stream |

Đây là số tại thời điểm chụp và cấu hình `--transfers 4`, không khẳng định mọi phiên Croc luôn có 5 socket. Không đếm LISTEN, TIME_WAIT, UDP hoặc socket của tiến trình khác. Không ánh xạ worker ID vào từng cổng ở lab này vì không thu telemetry mapping trong cùng lượt.

### 4.3. C2.2 — Vì sao truyền một file qua nhiều TCP?

**Băng thông/tắc nghẽn.** Các worker xử lý chunk song song, mỗi kết nối có trạng thái TCP riêng. Khi một worker chậm, worker khác vẫn lấy việc trong hàng đợi chung; dynamic còn lấy lại chunk quá hạn. Nhiều kết nối có thể tận dụng tài nguyên tốt hơn khi một kết nối chưa lấp đầy đường truyền, nhưng tổng thông lượng vẫn bị giới hạn bởi bottleneck chung. Tăng số luồng cũng tăng socket buffer, CPU và cạnh tranh với lưu lượng khác; không bảo đảm tăng tuyến tính hoặc công bằng hơn.

**Head-of-Line Blocking.** TCP cung cấp luồng byte có thứ tự: mất đoạn trước có thể khiến dữ liệu sau trong cùng kết nối chờ được giao cho ứng dụng. Kết nối khác vẫn có thể tiến triển. Croc ghi chunk theo offset nên nhận được chunk của các luồng khác trước; tuy nhiên hoàn tất cả file vẫn phải chờ đủ chunk. Work-stealing giảm điểm chờ ở tầng ứng dụng, không xóa HOL bên trong mỗi TCP. Cơ sở giao thức: [RFC 9293 §2.2](https://www.rfc-editor.org/rfc/rfc9293.html#section-2.2); cách áp dụng vào Croc được suy luận từ scheduler và receiveData trong repo.

**Bandwidth-Delay Product.** `BDP = băng thông × RTT`: ví dụ 100 Mbit/s và RTT 100 ms cần khoảng **1,25 MB** dữ liệu đang bay để lấp đầy đường truyền. Một luồng bị giới hạn cửa sổ hiệu dụng 256 KiB có mức trần xấp xỉ `256 KiB / 0,1 s = 2,5 MiB/s`; nhiều luồng có thể tăng tổng cửa sổ. Tuy nhiên một TCP được cấu hình đủ cửa sổ, congestion window và buffer cũng có thể sử dụng hết băng thông. Window scaling hỗ trợ cửa sổ nhận lớn: [RFC 7323 §1–2](https://www.rfc-editor.org/rfc/rfc7323.html). Đây là ví dụ tính toán, không phải cấu hình đã đo ở §3 hoặc §4.

Ảnh §4.1 chứng minh sự tồn tại song song của 4 data streams; không tự chứng minh tốc độ WAN, BDP hoặc hiệu quả khi mất gói. Cần đo RTT, congestion window và lưu lượng thực để kiểm các giả thuyết đó.

### 4.4. C2.3 — UDP dùng làm gì, cổng nào?

Ảnh và snapshot ghi **hai socket UDP UNCONN ở sender PID 299014**: `0.0.0.0:9999` (IPv4) và `[::]:9999` (IPv6). `UNCONN` là trạng thái bình thường của UDP discovery, không có nghĩa là TCP bị lỗi.

**Đối chiếu đề:** Doc_1 và mô tả task ghi UDP 9009, nhưng phiên bản đang kiểm chứng dùng **UDP 9999**. [broadcastOnLocalNetwork trong croc.go](../../croc-main/src/croc/croc.go) truyền `peerdiscovery.Settings` mà không đặt `Port`; [go.mod](../../croc-main/go.mod) pin `peerdiscovery v1.7.6`, hàm `initialize` của thư viện mặc định `Port="9999"`. Có thể xác nhận mã dependency bằng lệnh ở §5. Cổng TCP relay mặc định là 9009; trong lab đổi thành 19009. Hai không gian cổng TCP/UDP tách biệt.

Sender quảng bá payload `"croc" + localRelayPort` qua multicast; IPv4 mặc định `239.255.255.250`, IPv6 `ff02::c`. Các peer có thể phát hiện địa chỉ/cổng local relay khi chưa biết IP nhau. UDP phù hợp vì gửi datagram tới nhóm, không phải thiết lập kết nối với từng peer trước; quảng bá có thể lặp lại khi mất gói. TCP cần biết endpoint và thiết lập kết nối, không cung cấp multicast discovery tương đương. Cơ sở multicast: [RFC 1112 §2](https://www.rfc-editor.org/rfc/rfc1112.html). Payload file vẫn đi qua các luồng dữ liệu đã thương lượng và mã hóa.

Trong ảnh dùng thêm `ss -uapn`: `-a` cần thiết để thấy UDP chưa connect; riêng `ss -tupn` mặc định có thể không hiện các socket đó. Receiver của lab được chỉ định `--ip` để kết nối ổn định trên cùng máy, nên UDP minh chứng được lấy ở sender vẫn bật discovery. UDP Tailcat/WireGuard là một cơ chế khác; không dùng nó để giải thích socket discovery 9999 này.

## 5. Tái hiện Bài 2 và bàn giao INT-06

Chạy từ `croc-main/`, dùng thư mục mới. Nếu `go` chưa có trong PATH, dùng đường dẫn Go đã cài trên máy.

```bash
go build -o /tmp/sch06-croc .
lab_dir=$(mktemp -d /tmp/sch06-replay.XXXXXX)
mkdir "$lab_dir/recv"
dd if=/dev/urandom of="$lab_dir/testfile_800MB.bin" bs=1M count=800 status=progress
export CROC_SECRET=sch06-local-socket-proof
/tmp/sch06-croc --local --yes --no-update-check --disable-clipboard \
  --no-compress --sched dynamic --throttleUpload 25M \
  send --port 19009 --transfers 4 "$lab_dir/testfile_800MB.bin" \
  >"$lab_dir/sender.log" 2>&1 &
sender_pid=$!
sleep 1
/tmp/sch06-croc --local --yes --no-update-check --disable-clipboard \
  --no-compress --sched dynamic --ip 127.0.0.1:19009 --out "$lab_dir/recv" \
  >"$lab_dir/receiver.log" 2>&1 &
receiver_pid=$!
# Đợi log receiver báo Receiving, rồi chạy trong lúc còn truyền:
date --iso-8601=seconds
ss -tupn | grep croc | grep "pid=$receiver_pid,"
ss -uapn | grep croc | grep "pid=$sender_pid,"
# Chụp toàn bộ terminal có prompt username@hostname.
wait "$receiver_pid"
wait "$sender_pid"
sha256sum "$lab_dir/testfile_800MB.bin" "$lab_dir/recv/testfile_800MB.bin"
# Xác nhận cổng discovery ở dependency đã pin:
rg -n 'settings.Port|9999' "$(go env GOMODCACHE)/github.com/schollz/peerdiscovery@v1.7.6/internal.go"
```

Trên **hai máy**: chạy sender ở A; chạy receiver ở B với cùng `CROC_SECRET`, `--ip <IP-LAN-máy-A>:19009` và output folder mới. Nếu cần chứng minh discovery tự tìm peer, bỏ `--ip` và giữ `--local`; ghi lại kết quả thực tế. Chụp socket/prompt trên từng máy trong lúc truyền, kiểm SHA-256 hai đầu, thay bảng endpoint bằng số đo mới. Không dùng PID/cổng ephemeral trong báo cáo này làm giá trị dự kiến cố định.

| Hạng mục bàn giao | Trạng thái |
|---|---|
| Phân tích static/dynamic, bảng số liệu, biểu đồ từng worker | Hoàn tất từ CSV INT-05 |
| C2.1–C2.3 và ảnh rõ username/hostname | Có trong §4; lab cùng máy, đã ghi giới hạn |
| Toàn vẹn lab 800 MiB | Hai tiến trình exit 0; SHA-256 khớp |
| Kiểm thử scheduler đã thực hiện | `go test -race -run 'TestSCH(04\|05)_' ./src/croc` PASS, 10,758 s; chạy ngoài sandbox để bind loopback |
| Rà soát báo cáo | Đối chiếu 192 hàng CSV, median steal 17/4, endpoint, UDP 9999 và nguồn mã |
| Thực nghiệm hai máy đúng môi trường Doc_1 | Cần nhóm bổ sung/xác nhận ảnh tại INT-06 |
| Review chéo thành viên, diễn tập demo, xuất PDF chung | Còn thuộc bước bàn giao nhóm; chưa tuyên bố đã thực hiện |

**Trạng thái task:** phần phân tích và tài liệu SCH-06 đã được bàn giao; checklist tổng SCH-06 giữ mở cho đến khi bằng chứng hai máy của Bài 2 được nhóm xác nhận. Hạn chế này không ngăn ghép phần Work-Stealing vào báo cáo chung ngay.
