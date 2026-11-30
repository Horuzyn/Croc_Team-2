# Báo cáo Kỹ thuật `MRK-06` — Thực nghiệm Bài 4 (`Doc_1`) & Phân tích Cây Merkle Resume Kiểm chứng (`Doc_2`)

> **Thành viên phụ trách:** **Long** (`MRK` — Integrity & Protocol Engineer)  
> **Nhánh Git:** `LongMRK` · **Liên kết:** [03_Long_MRK_Merkle_Resume.md](../03_Long_MRK_Merkle_Resume.md) · [MRK-01_Merkle_Resume_Design.md](../../croc-main/src/docs/MRK-01_Merkle_Resume_Design.md) · [Doc_1.md](../../Doc_1.md) · [Doc_2.md](../../Doc_2.md)  
> **Nguồn số liệu thực nghiệm:**  
> 1. Bộ Benchmark chính thức `INT-05` ([INT-04_05_Ket_Qua.md](../duc/INT-04_05_Ket_Qua.md#33-resume-kiểm-chứng-merkle-mrk--cho-long), [`mrk_summary.csv`](./assets/mrk_summary.csv), `testfile_800MB.bin` = `838,860,800` byte, `repeats = 3`, kịch bản `corrupt_chunks ∈ {0, 1, 3, 5}`).  
> 2. Thực nghiệm Lab Bài 4 trực tiếp trên Linux (`endministrator@endministrator`, `go1.27.4 linux/amd64`) với `testfile_800MB.bin` (`SHA-256: 3dac594ef77957b06fa17d6ee247ff65507db3c31d682032f1e7b23c7da2f401`), ngắt kết nối giữa chừng và làm hỏng 3 chunk bằng fault-injector [`bench_merkle_resume.py`](../../croc-main/scripts/bench_merkle_resume.py).

---

## Phần I. Thực nghiệm & Giải trình Bài 4 (`Doc_1.md`: C4.1 – C4.3)

### 1. Thiết lập Thực nghiệm Bài 4 (800 MB `/dev/urandom` + Cắt mạng + Lật byte 3 Chunk)

Theo đúng quy định tại Mục III.2 và Bài 4 của [Doc_1.md](../../Doc_1.md#L53-L61) kết hợp kịch bản làm hỏng chunk của [Doc_2.md](../../Doc_2.md):

1. **Sinh dữ liệu kiểm thử 800 MB có entropy cao (`/dev/urandom`):**
   ```bash
   dd if=/dev/urandom of=testfile_800MB.bin bs=1M count=800 status=progress
   # Kích thước: 838,860,800 bytes = 25,600 chunks x 32,768 bytes (32 KiB)
   # SHA-256 gốc: 3dac594ef77957b06fa17d6ee247ff65507db3c31d682032f1e7b23c7da2f401
   ```
2. **Bước 4.1 (Ngắt kết nối đột ngột ở ~50% & Tiêm lỗi 3 chunk):**
   - Khởi chạy Sender và Receiver với cờ `--debug --merkle-resume`.
   - Khi Receiver đã nhận được **`13,325 / 25,600` chunks** (`436,633,600` byte ≈ **`52.05%`** dung lượng file), ngắt kết nối đột ngột (`SIGINT / Ctrl+C` hoặc `ss -K`).
   - Sử dụng công cụ fault-injector `bench_merkle_resume.py --corrupt` lật 1 byte (`XOR 0xFF`) tại **3 chunk đã nhận trên đĩa**:
     - `chunk 2279` (byte offset `74,682,010`: `0xCC → 0x33`)
     - `chunk 9569` (byte offset `313,578,769`: `0xD7 → 0x28`)
     - `chunk 12493` (byte offset `409,393,510`: `0xDD → 0x22`)
3. **Bước 4.2 & 4.3 (Khởi chạy lại với cùng passphrase & Quan sát Resume):**
   - Chạy lại tiến trình với `--debug --merkle-resume`, trích xuất toàn bộ log quá trình đối chiếu cây Merkle, xác định offset/chunk truyền tiếp và kiểm chứng SHA-256 sau khi hoàn tất.

---

### 2. Trả lời Chi tiết các Câu hỏi Đánh giá Bài 4 (`C4.1` – `C4.3`)

#### **C4.1 (0.75 điểm): Chương trình có phải truyền lại từ byte 0 không? Trích xuất chính xác dòng log cho thấy `croc` nhận biết được file đã tải dở dang và bắt đầu gửi từ offset/chunk nào.**

- **Trả lời:** Chương trình **KHÔNG** phải truyền lại từ byte 0. Ngay khi kết nối lại với passphrase cũ, Receiver mở lại file dở dang có sẵn trên đĩa (`recipientInitializeFile` trong [croc.go](../../croc-main/src/croc/croc.go#L3409-L3439)), nhận 7 lô `TypeMerkleManifest` (`25,600` lá SHA-256, `root = 9f56046e40faa58e`), và kích hoạt bộ quét song song `merkle.ScanResumeFile` ([resume.go](../../croc-main/src/merkle/resume.go#L74-L202)) trên toàn bộ `25,600` chunk 32 KiB.
- **Trích xuất chính xác các dòng log `--debug` thực nghiệm:**
  ```text
  [debug] 09:47:54 merkle_resume.go:232: received merkle manifest for file 0 (25600 leaves, root=9f56046e40faa58e)
  [debug] 09:47:55 merkle_resume.go:256: merkle resume scan: valid=13322 missing=12275 corrupt=3 retransmitted=402325504 saved=436535296
  [debug] 09:47:55 logger.go:139: 402325504
  [debug] 09:47:55 logger.go:139: 838860800
  [debug] 09:47:55 logger.go:139: 436535296
  [debug] 09:47:55 croc.go:3516: sending recipient ready with 12278 chunks
  [debug] 09:47:55 croc.go:3263: current file has 12278 requested chunks
  ```
- **Giải thích ý nghĩa từng thông số offset / chunk trong log:**
  1. `valid=13322` (`saved=436535296` byte = **`416.31 MiB`**, tương đương **`52.04%`** file): `13,322` chunks đã tồn tại trên đĩa có mã băm lá `SHA256(0x00 || chunk)` khớp 100% với cây Merkle của Sender. Thanh tiến trình (`setBar` tại [croc.go](../../croc-main/src/croc/croc.go#L3798-L3811)) in ra 3 dòng debug `byteToDo = 402325504`, `fileSize = 838860800`, `bytesDone = 436535296` và nhảy thẳng tới mốc `436,535,296` byte (**52.04%**) mà không cần gửi lại.
  2. `missing=12275` + `corrupt=3`: Hệ thống phát hiện chính xác `12,275` chunk chưa nhận (từ chunk `13325` — byte offset `436,633,600` đến cuối file) **cộng thêm đúng 3 chunk bị làm hỏng** tại các chỉ số `2279` (offset `74,678,272`), `9569` (offset `313,556,992`) và `12493` (offset `409,370,624`).
  3. `sending recipient ready with 12278 chunks` (`retransmitted=402325504` byte = `12,278 × 32,768` byte): Receiver đóng gói danh sách range thiếu và hỏng (`CurrentFileChunkRanges`) vào bản tin `TypeRecipientReady` gửi cho Sender. Sender chỉ truyền đúng `12,278` chunks này.

![Ảnh chụp màn hình log --debug Bài 4 (C4.1) thể hiện rõ prompt và offset/chunk resume](./assets/bai4_c4_1_resume_offset_log.png)

---

#### **C4.2 (1.0 điểm): Phân tích so sánh bản chất kỹ thuật giữa TCP Retransmission và Application Chunk Resuming:**

1. **Cơ chế truyền lại của TCP (`TCP Retransmission` dựa trên `Sequence` / `ACK numbers`) hoạt động trong tình huống nào?**
   - `TCP Retransmission` là cơ chế điều khiển tin cậy ở **Tầng Giao vận (Transport Layer — L4)** do ngăn xếp mạng của OS Kernel thực thi **trong phạm vi một kết nối TCP đang sống (`ESTABLISHED`)**.
   - Khi một segment TCP bị rơi trên đường truyền, đến trễ quá ngưỡng **RTO (Retransmission Timeout)** hoặc Sender nhận được **3 Duplicate ACKs / SACK (Selective Acknowledgment)** từ phía nhận trong khi cả hai tiến trình và hai đầu socket vẫn còn mở, Kernel của máy gửi sẽ tự động phát lại các byte (theo số thứ tự `Sequence Number`) đang nằm trong **TCP Send Buffer** của socket đó.
   - Cơ chế này giải quyết **mất gói tin tạm thời ở mức mili-giây đến vài giây** mà tầng ứng dụng (`croc`) hoàn toàn không cần can thiệp.

2. **Khi tiến trình `croc` bị tắt (`kill` / `Ctrl+C`), bảng trạng thái TCP Socket trong OS Kernel còn tồn tại không? Tại sao TCP không thể tự thực hiện việc truyền tiếp trong trường hợp này mà phải do Tầng Ứng dụng tự quản lý?**
   - **Trạng thái trong OS Kernel:** Khi tiến trình `croc` bị tắt bằng `Ctrl+C` (`SIGINT`) hoặc `kill`, Hệ điều hành lập tức thu hồi toàn bộ tài nguyên của tiến trình (`PID`), đóng tất cả các File Descriptors (`fd`) của socket. Kernel gửi gói tin `TCP FIN` (hoặc `TCP RST`) để hủy các kết nối. Sau khi hoàn tất bắt tay đóng (hoặc hết thời gian `TIME_WAIT`), **bảng trạng thái TCP Socket (TCB — Transmission Control Block, gồm Sequence Number, ACK Number, Window Size, Send/Receive Buffers) bị xóa sổ hoàn toàn khỏi OS Kernel** (như minh chứng trong ảnh chụp `ss -tupn | grep croc` bên dưới).
   - **Lý do TCP không thể tự Resume khi khởi chạy lại tiến trình:**
     1. **Mất ngữ cảnh kết nối (Stateless across process lifetimes):** Khi người dùng chạy lại lệnh `croc`, OS Kernel cấp phát các socket hoàn toàn mới với cổng nguồn (ephemeral port) mới và số thứ tự khởi tạo **ISN (Initial Sequence Number) ngẫu nhiên mới** thông qua bắt tay 3 bước (`SYN → SYN-ACK → ACK`). TCP ở lượt chạy thứ hai không có bất kỳ khái niệm hay ký ức nào về kết nối TCP đã chết ở lượt chạy thứ nhất.
     2. **TCP không hiểu cấu trúc file hay lưu trữ bền vững (No Persistence Awareness):** TCP chỉ nhìn thấy dòng byte tuần tự (byte stream) trong RAM buffer của socket; nó không biết những byte nào đã được `croc` giải mã AEAD (`AES-256-GCM`), giải nén `flate`, và `WriteAt` thành công xuống ổ cứng (`testfile_800MB.bin`), hay những byte nào còn nằm lưng chừng trong user-space buffer trước khi bị `Ctrl+C`.
     3. **Kiến trúc Đa luồng & Mã hóa Tầng Ứng dụng:** `croc` phân phối các chunk 32 KiB không tuần tự qua 4–8 kết nối TCP song song và mỗi phiên PAKE sinh khóa phiên (`session key`) mới. Do đó, chỉ **Tầng Ứng dụng (Application Layer — L7)** mới có khả năng quét lại file trên đĩa, kiểm chứng cây Merkle (`VerifiedMissingChunks`), thương lượng lại khóa phiên SPAKE2 và yêu cầu gửi bù chính xác danh sách các `ChunkRanges` còn thiếu hoặc bị hỏng.

| Tiêu chí so sánh | TCP Retransmission (Tầng Giao vận — L4) | Application Merkle Chunk Resuming (Tầng Ứng dụng — L7) |
| :--- | :--- | :--- |
| **Đơn vị quản lý** | Segment / Byte stream theo `Sequence Number` & `ACK` | Khối dữ liệu logic (`Chunk` 32 KiB) theo `Chunk Index` & `Offset` |
| **Nơi lưu trạng thái** | Bộ nhớ khả biến trong OS Kernel (`TCB`, Socket Send/Recv Buffer) | Lưu trữ bền vững trên đĩa cứng (`File` tải dở + `MerkleManifest`) |
| **Phạm vi chịu lỗi** | Rớt gói tin ngắn hạn khi socket vẫn `ESTABLISHED` | Tiến trình bị tắt (`Ctrl+C`/`kill`), rớt mạng dài hạn, đổi IP/Port |
| **Khả năng phát hiện hỏng dữ liệu trên đĩa** | Không (TCP Checksum 16-bit chỉ kiểm tra gói tin trên đường truyền) | Có (`SHA-256` trên từng lá Merkle 32 KiB phát hiện mọi bit bị sửa/lật) |

![Ảnh chụp màn hình bảng socket ss -tupn trước và sau khi nhấn Ctrl+C (C4.2)](./assets/bai4_c4_2_tcp_vs_app_resume.png)

---

#### **C4.3 (0.75 điểm): Cơ chế kiểm tra toàn vẹn: Làm thế nào bên nhận (Receiver) biết chắc chắn rằng file sau khi nối các chunk lại hoàn toàn chính xác, không bị sai sót dù chỉ 1 bit? Trích dẫn thuật toán băm (Hashing) mà `croc` sử dụng.**

Trên phiên bản `croc-upgraded`, tính toàn vẹn dữ liệu được bảo vệ bởi **3 lớp kiểm chứng mật mã và băm phân tầng**, đảm bảo phát hiện 100% sai lệch dù chỉ **1 bit** ở bất kỳ vị trí nào:

1. **Lớp 1 — Kiểm chứng toàn vẹn từng gói tin trên đường truyền bằng `AES-256-GCM` (AEAD):**
   - Mỗi chunk gửi qua socket TCP đều được mã hóa xác thực bằng `AES-256-GCM` ([crypt.go](../../croc-main/src/crypt/crypt.go)) với khóa dẫn xuất từ SPAKE2 kèm thẻ xác thực **128-bit GCM Authentication Tag**. Nếu 1 bit ciphertext bị thay đổi trên đường truyền hoặc tại máy chủ Relay, hàm `crypt.DecryptAEADInPlace` tại `receiveData` sẽ báo lỗi xác thực ngay lập tức.
2. **Lớp 2 — Kiểm chứng toàn vẹn từng Chunk 32 KiB bằng Cây Merkle `SHA-256` (`merkle-chunk-resume-v1`):**
   - Trước khi truyền dữ liệu, Sender chia file thành các chunk `32 KiB` (`32,768` byte) và dựng cây Merkle nhị phân dùng thuật toán **`SHA-256` (`crypto/sha256`, 256-bit)** với **Domain Separation theo chuẩn RFC 6962 §2.1** ([merkle.go](../../croc-main/src/merkle/merkle.go#L65-L86)):
     - **Mã băm lá (Leaf Hash):** $\text{LeafHash}(C_i) = \text{SHA-256}(\texttt{0x00} \parallel C_i)$
     - **Mã băm nút cha (Internal Node Hash):** $\text{NodeHash}(L, R) = \text{SHA-256}(\texttt{0x01} \parallel L \parallel R)$
   - Receiver kiểm tra chữ ký `MerkleRoot` (`ComputeRoot(leaves) == Root`), dùng mảng lá `SHA-256` để:
     - **(a) Quét đĩa khi Resume (`ScanResumeFile`):** Phát hiện mọi chunk bị lật dù chỉ 1 bit trên đĩa (như 3 chunk `2279, 9569, 12493` trong thực nghiệm) mà thuật toán quét byte `0x00` truyền thống (`utils.MissingChunksFile`) của `croc` gốc không thể nhận ra.
     - **(b) Kiểm chứng trực tuyến (`verifyIncomingChunk`):** Kiểm tra từng chunk plaintext ngay sau khi giải nén tại `receiveData`; nếu có bất kỳ chunk nào sai hash, Receiver gửi `TypeChunkRepairRequest` yêu cầu truyền lại chọn lọc đúng chunk đó.
3. **Lớp 3 — Kiểm chứng toàn bộ File sau khi ghép bằng thuật toán băm tổng (`xxhash` / `sha256` / `md5` / `imohash`):**
   - Sau khi nhận đủ 100% số chunk và đóng file, Receiver chạy bước băm toàn bộ file cuối cùng (`hashReceiveFile` trong [croc.go](../../croc-main/src/croc/croc.go#L3612-L3623)) và đối chiếu với trường `Hash` trong `FileInfo` của Sender:
     - Mặc định trong `croc`: thuật toán **`xxhash` (xxHash-64, 64-bit)** tốc độ cực cao (`4.3 GB/s`, trong log thực nghiệm tạo mã `1ffed0accfbc292b` khớp tuyệt đối giữa Sender và Receiver), hoặc `imohash` cho chế độ lấy mẫu nhanh.
     - Người dùng cũng có thể chỉ định tường minh qua cờ `--hash sha256`, `--hash md5` hoặc `--hash xxhash` ([Doc_1.md Phụ lục A](../../Doc_1.md#L219)).
   - Trong thực nghiệm Bài 4, cả mã `xxhash` nội bộ (`1ffed0accfbc292b`), `MerkleRoot` (`9f56046e40faa58e...`) lẫn lệnh kiểm tra độc lập `sha256sum` của hệ điều hành (`3dac594ef77957b06fa17d6ee247ff65507db3c31d682032f1e7b23c7da2f401`) đều khớp **100%** sau khi Resume.

![Ảnh chụp màn hình kiểm chứng Merkle SHA-256, xxhash và sha256sum Bài 4 (C4.3)](./assets/bai4_c4_3_merkle_hash_verify.png)

---

## Phần II. Báo cáo Kỹ thuật Nâng cấp 3 (`Doc_2.md`): Resume ở mức Chunk có Kiểm chứng (Cây Merkle) + Truyền lại Chọn lọc

### 1. Vấn đề của `croc` Nguyên bản (`croc-base` v11.6.6)

Trong `croc` nguyên bản, cơ chế truyền tiếp (Resume) và kiểm tra toàn vẹn bộc lộ hai điểm yếu lớn khi truyền file dung lượng lớn (hàng trăm MB đến hàng chục GB) qua mạng không ổn định:

1. **Resume "mù" dựa trên quét khối byte `0x00` (`utils.MissingChunksFile`):**
   - Khi khởi tạo file nhận, `croc` cấp phát trước kích thước file bằng `Truncate(fileSize)` (vùng chưa ghi chứa toàn byte `0x00`). Khi Resume, hàm `utils.MissingChunksFile` ([croc.go](../../croc-main/src/croc/croc.go#L3433)) chỉ coi một chunk 32 KiB là "còn thiếu" nếu toàn bộ 32,768 byte của nó đều bằng `0x00`.
   - **Hệ quả:** Nếu một hoặc vài chunk đã ghi trên đĩa bị hỏng dữ liệu (do lỗi bộ nhớ/đĩa khi tiến trình bị ngắt đột ngột, lỗi ghi dở dang, hoặc dữ liệu bị sửa đổi), các chunk này có chứa byte khác `0x00` nên `croc-base` **bỏ qua không xin lại**.
2. **Phát hiện lỗi muộn ở cuối file & Phải truyền lại toàn bộ 100% file:**
   - Vì chỉ băm toàn bộ file một lần duy nhất ở cuối phiên truyền (`xxhash`), `croc-base` phải tải xong toàn bộ 50% phần file còn thiếu thì mới phát hiện mã hash tổng bị lệch.
   - Khi hash cuối file sai, `croc-base` không biết chunk nào bị hỏng trong số hàng chục nghìn chunk, buộc phải **hủy kết quả và yêu cầu truyền lại toàn bộ 100% file (thêm 800 MiB nữa)** ở vòng thứ 2 (`request_rounds = 2`), gây lãng phí băng thông nghiêm trọng.

---

### 2. Giải pháp & Kiến trúc Thiết kế (`MRK-01` → `MRK-05`)

Phân hệ **`MRK` (`merkle-chunk-resume-v1`)** giải quyết triệt để vấn đề trên qua 4 thành phần cốt lõi:

```mermaid
sequenceDiagram
    participant S as Sender (SCH + MRK)
    participant R as Receiver (CMP + SCH + MRK)

    Note over S,R: 1. PAKE Handshake & Thương lượng Feature
    S->>R: TypePAKE / TypePAKEConfirm (quảng bá "merkle-chunk-resume-v1")
    Note over S: Dựng cây Merkle 32 KiB/lá song song (NumCPU workers)<br/>Leaf = SHA256(0x00 || chunk), Node = SHA256(0x01 || L || R)
    loop Chia lô 4,096 lá/bản tin (128 KiB/batch)
        S->>R: TypeMerkleManifest (FileIndex, FileSize, Root, StartLeaf, LeafHashes)
    end
    R->>R: Khôi phục cây Merkle & kiểm tra ComputeRoot(leaves) == Root

    Note over R: 2. Verified Resume Scan trên Đĩa (ScanResumeFile)
    R->>R: Băm song song các chunk hiện có trên đĩa đối chiếu với LeafHashes<br/>Phân loại: Valid (giữ lại) vs Missing ∪ Corrupt (xin lại)
    R->>S: TypeRecipientReady (CurrentFileChunkRanges = Missing ∪ Corrupt)

    Note over S,R: 3. Đa luồng TCP Data Transfer & Inline Verification
    S->>R: Truyền các chunk được yêu cầu qua 4-8 luồng TCP
    R->>R: Giải mã AEAD -> Giải nén CMP-04 -> Lọc trùng SCH-05 -> VerifyChunk(idx, plaintext)

    opt 4. Selective Chunk Repair (nếu phát hiện chunk hỏng trong lúc truyền, tối đa 3 vòng)
        R->>R: unmarkReceivedChunkRanges(repairRanges) & xuất telemetry merkle_verify
        R->>S: TypeChunkRepairRequest (FileIndex, Round, Ranges lỗi)
        S->>R: TypeChunkRepairAck
        S->>S: SCH.ReenqueueRanges(Ranges lỗi) -> chỉ gửi lại đúng các chunk hỏng
        S->>R: Truyền lại chọn lọc đúng N chunk hỏng (N x 32 KiB)
    end
```

1. **Cây Merkle 32 KiB/lá khớp 1-1 với Wire Chunk ([merkle.go](../../croc-main/src/merkle/merkle.go)):**
   - Kích thước lá `DefaultChunkSize = 32 KiB` khớp chính xác với kích thước khối truyền TCP (`models.TCP_BUFFER_SIZE / 2`). Với file `800 MiB` (`25,600` lá), toàn bộ mảng hash lá chỉ tốn **`800 KiB` RAM** (`25,600 × 32` byte).
   - Áp dụng **Domain Separation (RFC 6962 §2.1)**: lá dùng tiền tố `0x00`, nút cha dùng tiền tố `0x01`, xử lý đầy đủ các trường hợp biên (file `0 byte` có `EmptyRoot() = SHA256(0x00)`, file `< 32 KiB`, file không chia hết cho `32 KiB` không đệm zero, tầng có số nút lẻ đôn nút cuối).
2. **Chia lô `TypeMerkleManifest` trên Control Plane ([merkle_resume.go](../../croc-main/src/croc/merkle_resume.go#L98-L234)):**
   - Để không làm nghẽn kết nối điều khiển hoặc vượt giới hạn frame của Relay khi file lớn, danh sách hash lá được cắt thành các lô `merkleManifestLeavesPerBatch = 4,096` lá/bản tin (`128 KiB` nhị phân). File `800 MiB` chỉ cần `7` bản tin `TypeMerkleManifest`.
3. **Bộ quét Resume Kiểm chứng Song song ([resume.go](../../croc-main/src/merkle/resume.go)):**
   - `ScanResumeFile` sử dụng worker pool `runtime.NumCPU()` đọc song song qua `io.ReaderAt` (`ReadAt` không khóa seek pointer), đối chiếu trực tiếp từng khối 32 KiB trên đĩa với `remoteLeaves` và trả về hợp nhất `missing ∪ corrupted` dưới định dạng `ChunkRanges` (`[chunkSize, startOffset0, count0, ...]`), đồng thời thống kê chính xác `ValidChunks`, `MissingChunks`, `CorruptChunks`, `RetransmittedBytes` và `SavedBytes`.
4. **Kiểm chứng Trực tuyến & Truyền lại Chọn lọc (`TypeChunkRepairRequest`/`Ack` + `SCH.ReenqueueRanges`):**
   - Trong `receiveData` ([croc.go](../../croc-main/src/croc/croc.go#L3961-L4031)), ngay sau bước giải nén `CMP-04` và lọc trùng `SCH-05`, mỗi chunk đều đi qua `verifyIncomingChunk`.
   - Nếu có chunk hỏng trong quá trình truyền, cuối lượt nhận Receiver xóa bit đánh dấu nhận của các chunk hỏng (`unmarkReceivedChunkRanges`) rồi gửi `TypeChunkRepairRequest`. Phía Sender phản hồi `TypeChunkRepairAck` và đẩy trực tiếp các range lỗi vào `ReenqueueRanges` của bộ lập lịch động `SCH-04` (giới hạn tối đa `maxMerkleRepairRounds = 3` vòng để chống lặp vô hạn khi hỏng phần cứng đĩa).

---

### 3. Phương pháp Đo & Kết quả Thực nghiệm (`INT-05` Benchmark)

- **Cấu hình đo chuẩn ([bench_merkle_resume.py](../../croc-main/scripts/bench_merkle_resume.py)):**
  - Tệp kiểm thử: `testfile_800MB.bin` (`800 MiB` = `838,860,800` byte = `25,600` chunks × `32 KiB`).
  - Tiến trình truyền qua local relay `127.0.0.1` và proxy đếm byte `127.0.0.2`. Khi Receiver nhận được ~50% dung lượng (`--cut-at 0.5`), script ngắt kết nối (`--cut kill`), dùng hàm `corrupt_chunks` lật 1 byte ngẫu nhiên trong **`N ∈ {0, 1, 3, 5}` chunks đã nhận** trên đĩa, sau đó thực hiện Resume.
  - Đối chiếu giữa `croc-base` (v11.6.6 nguyên bản) và `croc-upgraded` (`--merkle-resume`), lặp **`3` lần (`repeats = 3`)** cho mỗi giá trị `N` và lấy **trung vị (median)**.

#### 3.1. Bảng Đối chứng Định lượng `croc-base` vs `croc-upgraded` (File 800 MiB, Cắt ở ~50%)

*(Nguồn số liệu: [`docs/duc/assets/int05/mrk_summary.csv`](../duc/assets/int05/mrk_summary.csv) & [INT-04_05_Ket_Qua.md §3.3](../duc/INT-04_05_Ket_Qua.md#33-resume-kiểm-chứng-merkle-mrk--cho-long))*

| Số chunk bị làm hỏng ($N$) | Dung lượng hỏng thực tế ($N \times 32\text{ KiB}$) | Profile | Số chunk xin ở vòng 1 | Số vòng truyền (`rounds`) | Tổng số chunk phải xin | Tổng dữ liệu gửi trên mạng (`resume_wire_bytes`) | Tỷ lệ gửi lại so với cả file (`full_resend_ratio`) | Lượng dữ liệu tiết kiệm được nhờ Merkle | Thời gian Resume trung vị (s) |
| :---: | :---: | :--- | ---: | :---: | ---: | ---: | :---: | ---: | ---: |
| **0 chunk** | `0 KiB` | `croc-base` | 12,532 | 1 | 12,532 | `411,204,266 B` (`392.15 MiB`) | `49.02%` | — *(không có chunk hỏng)* | `1.293 s` |
| **0 chunk** | `0 KiB` | `croc-upgraded` | 12,591 | 1 | 12,591 | `414,338,578 B` (`395.14 MiB`) | `49.39%` | — *(overhead Merkle ~0.27s)* | `1.565 s` |
| **1 chunk** | **`32 KiB`** | `croc-base` | 12,388 | **2** | **37,988** | `1,246,466,607 B` (**`1,188.72 MiB`**) | **`148.59%`** | — | `2.295 s` |
| **1 chunk** | **`32 KiB`** | `croc-upgraded` | 12,164 | **1** | **12,164** | `400,327,845 B` (**`381.78 MiB`**) | **`47.72%`** | **`846,138,762 B` (`806.94 MiB`)** | **`1.635 s` (−28.8%)** |
| **3 chunks** | **`96 KiB`** | `croc-base` | 12,424 | **2** | **38,024** | `1,247,647,836 B` (**`1,189.85 MiB`**) | **`148.73%`** | — | `2.210 s` |
| **3 chunks** | **`96 KiB`** | `croc-upgraded` | 12,536 | **1** | **12,536** | `412,501,102 B` (**`393.39 MiB`**) | **`49.17%`** | **`835,146,734 B` (`796.46 MiB`)** | **`1.635 s` (−26.0%)** |
| **5 chunks** | **`160 KiB`** | `croc-base` | 12,566 | **2** | **38,166** | `1,252,307,134 B` (**`1,194.29 MiB`**) | **`149.29%`** | — | `2.200 s` |
| **5 chunks** | **`160 KiB`** | `croc-upgraded` | 12,729 | **1** | **12,729** | `418,801,007 B` (**`399.40 MiB`**) | **`49.93%`** | **`833,506,127 B` (`794.89 MiB`)** | **`1.635 s` (−25.7%)** |

#### 3.2. Bảng Phân tách Riêng Lượng Dữ liệu Sửa Lỗi (Selective Repair Overhead vs Full File Retransmission)

Nếu tách riêng phần **~50% file chưa tải kịp trước khi đứt mạng** (phần mà cả hai phiên bản đều bắt buộc phải tải tiếp), lượng dữ liệu phát sinh **chỉ để khắc phục $N$ chunk bị hỏng** giữa hai kiến trúc chênh lệch tới **hơn 5,000 – 25,600 lần**:

| Kịch bản lỗi trên đĩa | Dữ liệu sửa lỗi của `croc-upgraded` ($N \times 32\text{ KiB}$) | Dữ liệu phải gửi lại thêm của `croc-base` ($25,600 \times 32\text{ KiB}$) | Tỷ số giảm băng thông sửa lỗi |
| :--- | ---: | ---: | :---: |
| **Hỏng 1 chunk** (lật 1 byte) | **`32 KiB`** (`32,768 B`) | **`819,200 KiB`** (`800.00 MiB` — tải lại cả file ở vòng 2) | **Giảm `25,600×`** (tiết kiệm `99.996%`) |
| **Hỏng 3 chunks** (lật 3 bytes) | **`96 KiB`** (`98,304 B`) | **`819,200 KiB`** (`800.00 MiB` — tải lại cả file ở vòng 2) | **Giảm `8,533×`** (tiết kiệm `99.988%`) |
| **Hỏng 5 chunks** (lật 5 bytes) | **`160 KiB`** (`163,840 B`) | **`819,200 KiB`** (`800.00 MiB` — tải lại cả file ở vòng 2) | **Giảm `5,120×`** (tiết kiệm `99.980%`) |

#### 3.3. Biểu đồ Thực nghiệm (`mrk.png`)

![Biểu đồ so sánh tỷ lệ dữ liệu phải gửi lại khi Resume sau khi cắt mạng và làm hỏng chunk](./assets/mrk.png)

---

### 4. Phân tích Chuyên sâu & Đánh giá Hạn chế

1. **Tại sao `croc-base` luôn tốn ~149% dung lượng file (`~1.19 GiB`) và 2 vòng truyền khi có dù chỉ 1 byte bị hỏng?**
   - Ở vòng Resume đầu tiên, `utils.MissingChunksFile` của `croc-base` chỉ tìm các chunk toàn byte `0x00`, nên nó chỉ yêu cầu gửi ~49% phần đuôi file chưa tải (`~12,400` chunks ≈ `397 MiB`). Các chunk bị lật 1 byte ở nửa đầu file vẫn nằm nguyên trên đĩa.
   - Sau khi nhận xong ~49% phần đuôi, `croc-base` ghép file và chạy `xxhash` trên toàn bộ 800 MiB. Vì có $N$ chunk bị hỏng ở nửa đầu, mã `xxhash` cuối file không khớp với Sender. Lúc này `croc-base` buộc phải bắt đầu **vòng truyền thứ 2 (`request_rounds = 2`)**, xin lại toàn bộ **`25,600` chunks (`800 MiB`)** từ đầu. Tổng cộng `croc-base` truyền `~12,400 + 25,600 ≈ 38,000` chunks (`~148.6% – 149.3%` file).
2. **Cách `croc-upgraded` hoàn tất chỉ trong 1 vòng (`~48% – 49.9%` file) và nhanh hơn `25.7% – 28.8%`:**
   - Nhờ `TypeMerkleManifest` (`25,600` lá × 32B = `800 KiB`), `ScanResumeFile` phát hiện ngay lập tức cả phần đuôi chưa tải lẫn đúng $N$ chunk bị lật bit ở nửa đầu file trước khi gửi `TypeRecipientReady`.
   - Receiver gộp cả hai tập hợp (`missing ∪ corrupt`) vào duy nhất **1 vòng yêu cầu (`request_rounds = 1`)** với tổng số chunk cần truyền là `missing + N` (`~12,164 – 12,729` chunks). Không có bất kỳ chunk lành lặn nào trong nửa đầu file phải gửi lại, giúp tiết kiệm **`795 – 807 MiB`** băng thông mỗi lần Resume và rút ngắn thời gian hoàn tất từ `2.20–2.30s` xuống chỉ còn **`1.635s`**.
3. **Đánh giá chi phí (Trade-off) khi không có chunk hỏng (`N = 0`) & Hạn chế phép đo:**
   - Khi `N = 0` (file dở dang hoàn toàn sạch, không có bit nào bị hỏng), `croc-upgraded` mất `1.565s` so với `1.293s` của `croc-base` (chậm hơn **`0.272s`** trên localhost) và gửi nhiều hơn khoảng `~850 KiB` trên đường truyền.
   - **Nguyên nhân:** Đây là chi phí cố định (fixed overhead) để: (a) truyền `800 KiB` dữ liệu `TypeMerkleManifest` (chia 7 batches) qua kênh control plane; và (b) đọc + băm SHA-256 trên ~400 MiB dữ liệu đã có trên đĩa thay vì chỉ so sánh với byte `0x00`.
   - Tuy nhiên, nhờ sử dụng worker pool song song `runtime.NumCPU()`, chi phí băm SHA-256 trên 400 MiB dữ liệu chỉ tốn `~0.27s` — một mức đánh đổi cực nhỏ để bảo hiểm chống lại việc phải truyền lại `800 MiB` (mất hàng chục phút trên mạng WAN/Internet thực tế).

---

## Phần III. Tổng hợp Trạng thái Hoàn thành `MRK-01` → `MRK-06`

| Mã Task | Hạng mục công việc (`03_Long_MRK_Merkle_Resume.md`) | Tình trạng & Minh chứng trong Repo |
| :---: | :--- | :--- |
| **`MRK-01`** | Thiết kế Cây Merkle 32 KiB/lá SHA-256 (RFC 6962) & Giao thức Resume | **Hoàn thành** ([MRK-01_Merkle_Resume_Design.md](../../croc-main/src/docs/MRK-01_Merkle_Resume_Design.md)) |
| **`MRK-02`** | Xây dựng Package `src/merkle` (`BuildTreeFromFile`, `VerifyChunk`, `DiffLeaves`) | **Hoàn thành** ([merkle.go](../../croc-main/src/merkle/merkle.go), [merkle_test.go](../../croc-main/src/merkle/merkle_test.go)) |
| **`MRK-03`** | Bộ quét Resume Kiểm chứng Song song (`VerifiedMissingChunks`, `ScanResumeFile`) | **Hoàn thành** ([resume.go](../../croc-main/src/merkle/resume.go), [resume_test.go](../../croc-main/src/merkle/resume_test.go)) |
| **`MRK-04`** | Tích hợp Handshake `merkle-chunk-resume-v1`, `TypeMerkleManifest` & Inline Verify | **Hoàn thành** ([merkle_resume.go](../../croc-main/src/croc/merkle_resume.go), [croc.go](../../croc-main/src/croc/croc.go)) |
| **`MRK-05`** | Luồng Truyền lại Chọn lọc (`TypeChunkRepairRequest`/`Ack` + `SCH.ReenqueueRanges`) | **Hoàn thành** ([merkle_resume.go](../../croc-main/src/croc/merkle_resume.go#L367-L441), [merkle_resume_test.go](../../croc-main/src/croc/merkle_resume_test.go), [integration_upgrade_test.go](../../croc-main/src/croc/integration_upgrade_test.go)) |
| **`MRK-06`** | Thực nghiệm Bài 4 (`Doc_1` C4.1–C4.3) & Phân tích Benchmark Merkle (`Doc_2`) | **Hoàn thành** ([MRK-06_Merkle_Resume_Report.md](./MRK-06_Merkle_Resume_Report.md), [`assets/`](./assets/)) |
