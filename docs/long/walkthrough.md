# Walkthrough — Triển khai `MRK-01` → `MRK-06` (`LongMRK`)

## 1. Tóm tắt các thay đổi đã thực hiện (`MRK-01` → `MRK-06`)

### `MRK-01`: Thiết kế Cây Merkle 32 KiB & Giao thức Kiểm chứng Resume
* [MRK-01_Merkle_Resume_Design.md](../../croc-main/src/docs/MRK-01_Merkle_Resume_Design.md): Đặc tả lá `32 KiB` khớp wire chunk của `croc`, domain separation theo chuẩn RFC 6962 (`0x00` cho lá, `0x01` cho nút cha), xử lý các trường hợp biên (file `0B`, `< 32 KiB`, kích thước lẻ, số nút lẻ), cơ chế chia lô `TypeMerkleManifest` (`4,096` lá/batch = `128 KiB`) và state machine sửa lỗi chọn lọc tối đa `3` vòng (`maxMerkleRepairRounds = 3`).

### `MRK-02`: Package `src/merkle`
* [merkle.go](../../croc-main/src/merkle/merkle.go): Triển khai `LeafHash`, `NodeHash`, `ComputeRoot`, `BuildTreeFromFile` (worker pool song song `runtime.NumCPU()`), `BuildTreeFromOpenedFile`, `BuildTreeFromBytes`, `NewTreeFromLeaves`, `VerifyChunk(index, data)`, `DiffLeaves` / `DiffLeavesChunkSize` và `PackHashes` / `UnpackHashes`.
* [merkle_test.go](../../croc-main/src/merkle/merkle_test.go): Unit tests kiểm thử toàn bộ edge cases và phát hiện chính xác 1 bit bị lật ở bất kỳ chunk nào.

### `MRK-03`: Bộ quét Resume Kiểm chứng Song song (`VerifiedMissingChunks`)
* [resume.go](../../croc-main/src/merkle/resume.go): Triển khai `VerifiedMissingChunks`, `VerifiedMissingChunksFile`, `ScanResumePath`, `ScanResumeFile` dùng `runtime.NumCPU()` goroutines đọc `ReadAt` song song để phân loại `ValidChunks`, `MissingChunks`, `CorruptChunks`, trả về `Ranges` (`missing ∪ corrupted`) cùng số liệu `RetransmittedBytes` và `SavedBytes`.
* [resume_test.go](../../croc-main/src/merkle/resume_test.go): Kiểm thử file tải dở 50% kèm 3 chunk bị ghi đè dữ liệu hỏng và kiểm thử an toàn đồng thời (`-race`).

### `MRK-04` & `MRK-05`: Tích hợp Handshake, Inline Verification & Selective Chunk Repair
* [merkle_resume.go](../../croc-main/src/croc/merkle_resume.go), [croc.go](../../croc-main/src/croc/croc.go), [tailcat_negotiation.go](../../croc-main/src/croc/tailcat_negotiation.go):
  * Quảng bá `merkle-chunk-resume-v1` trong `pakeFeatures()`.
  * Gửi và nhận `TypeMerkleManifest` theo lô `4,096` lá trước `SenderInfo`; tự động fallback về `utils.MissingChunksFile` khi làm việc với client cũ.
  * Hook `verifyIncomingChunk` vào `receiveData` ngay sau bước giải nén `CMP-04` và lọc trùng `SCH-05`.
  * Triển khai luồng `TypeChunkRepairRequest` / `TypeChunkRepairAck`: xoá bitset nhận của các chunk hỏng bằng `unmarkReceivedChunkRanges`, đẩy các range lỗi vào `ReenqueueRanges` của `SCH-04` (hoặc khởi tạo repair sender unit), giới hạn tối đa `3` vòng sửa và phát sự kiện telemetry `merkle_verify`.
* [merkle_resume_test.go](../../croc-main/src/croc/merkle_resume_test.go) & [integration_upgrade_test.go](../../croc-main/src/croc/integration_upgrade_test.go):
  * `TestMerkleFeatureNegotiationAndLegacyFallback`
  * `TestMerkleManifestValidationAndInlineRepairLimit`
  * `TestMerkleResumeE2E_10MBWith2CorruptChunks`
  * `TestMerkleSelectiveRepairE2E_InTransitAndSchedulerReenqueue`

### `MRK-06`: Thực nghiệm Bài 4 (`Doc_1`) & Báo cáo Phân tích Merkle Resume (`Doc_2`)
* [MRK-06_Merkle_Resume_Report.md](./MRK-06_Merkle_Resume_Report.md):
  * Trả lời trọn vẹn câu hỏi **C4.1, C4.2, C4.3** của Bài 4 ([Doc_1.md](../../Doc_1.md#L153-L176)) kèm 3 ảnh chụp màn hình terminal thực nghiệm trên `testfile_800MB.bin` thấy rõ prompt `endministrator@endministrator`:
    * [`bai4_c4_1_resume_offset_log.png`](./assets/bai4_c4_1_resume_offset_log.png)
    * [`bai4_c4_2_tcp_vs_app_resume.png`](./assets/bai4_c4_2_tcp_vs_app_resume.png)
    * [`bai4_c4_3_merkle_hash_verify.png`](./assets/bai4_c4_3_merkle_hash_verify.png)
  * Phân tích định lượng kết quả benchmark `INT-05` ([`mrk.png`](./assets/mrk.png), [`mrk_summary.csv`](./assets/mrk_summary.csv)): tiết kiệm `795–807 MiB` dữ liệu truyền lại mỗi lần Resume có chunk hỏng và rút ngắn thời gian Resume `25.7%–28.8%`.

## 2. Lệnh Kiểm tra & Xác nhận

```bash
cd croc-main
go test -v -race ./src/merkle
go test -v -race -run "Test(Merkle|Upgrade|ProgressiveHash|ReceiveHash)" ./src/croc
```
