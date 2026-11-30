# INT-06: Khung báo cáo thu hoạch & danh sách kiểm tra nộp bài

> **Phụ trách:** Đức (`INT-06`). Khung để ghép phần của cả nhóm thành `BaoCao_ThuHoach.pdf`. Mỗi mục ghi rõ nguồn nội dung và tình trạng.

## 0. Cách làm ra file nộp

Báo cáo gốc là [`BaoCao_ThuHoach.md`](BaoCao_ThuHoach.md). Phần của từng người được kéo nguyên văn từ báo cáo của họ, nên ai sửa bài mình thì chỉ cần build lại. Chạy từ thư mục gốc repo:

```bash
python -m pip install markdown                       # một lần
python docs/duc/baocao.py build                      # docs/duc/out/BaoCao_ThuHoach.{md,html,pdf}
python docs/duc/baocao.py check --captures DIR       # kiểm tra theo barem Doc_1
python docs/duc/baocao.py pack  --captures DIR --group <số nhóm> --names "<Họ tên 1>" "<Họ tên 2>" ...
```

- `DIR` là thư mục chứa `lab_croc_lan.pcapng` và `lab_croc_relay.pcapng`. Hai file này không đưa lên git.
- `build` in PDF bằng Edge hoặc Chrome. Công thức và sơ đồ mermaid tải thư viện vẽ từ CDN, nên lúc build cần mạng.
- `check` báo lỗi khi:
  - còn ô `ĐIỀN` / `CHƯA DÁN`;
  - câu C1.1–C4.3 nào thiếu câu trả lời hoặc thiếu ảnh;
  - link hoặc ảnh hỏng;
  - thiếu một trong hai file pcapng, hoặc file không đúng định dạng pcapng.
- `pack` chạy `check` trước, chỉ nén khi không còn lỗi. Zip ra đúng tên và cấu trúc như mục 2.
- Bài 1 và Bài 3 đã làm: dán vào [`baocao/Bai1.md`](baocao/Bai1.md) và [`baocao/Bai3.md`](baocao/Bai3.md), ảnh để trong `baocao/assets/`.

## 1. Dàn ý `BaoCao_ThuHoach.pdf`

| # | Phần | Nguồn | Tình trạng (30/11) |
|---|---|---|---|
| 0 | Bìa: số nhóm, họ tên, MSSV 4 thành viên; bảng phân công | Đức: khung trong [`BaoCao_ThuHoach.md`](BaoCao_ThuHoach.md) | Có khung; chờ điền số nhóm, họ tên, MSSV, ngày nộp |
| 1 | **Bài 1** Bắt tay & báo hiệu (C1.1–C1.3) | Nhóm đã làm | Dán vào [`baocao/Bai1.md`](baocao/Bai1.md) |
| 2 | **Bài 2** Giám sát socket (C2.1–C2.3) | Sơn: [SCH-06 §4](../son/SCH-06_Benchmark_Report.md) | 30/11: có lời giải + ảnh local; cần xác nhận/bổ sung ảnh hai máy A/B |
| 3 | **Bài 3** Wireshark LAN vs Relay (C3.1–C3.3) | Nhóm đã làm | Dán vào [`baocao/Bai3.md`](baocao/Bai3.md) |
| 4 | **Bài 4** Chịu lỗi & resume (C4.1–C4.3) | Long: [MRK-06 Phần I](../long/MRK-06_Merkle_Resume_Report.md#phần-i-thực-nghiệm--giải-trình-bài-4-doc_1md-c41--c43) | Có sẵn |
| 5 | Nâng cấp 1: nén thích ứng theo chunk | Nam: [CMP-06](../nam/CMP-06_Benchmark_Report.md) + số liệu [INT-05 §3.1](INT-04_05_Ket_Qua.md#31-nén-thích-ứng-cmp--cho-nam) | Có sẵn |
| 6 | Nâng cấp 2: lập lịch động work-stealing | Sơn: [SCH-06](../son/SCH-06_Benchmark_Report.md) + số liệu [INT-05 §3.2](INT-04_05_Ket_Qua.md#32-lập-lịch-động-sch--cho-sơn) | 30/11: có sẵn, gồm đồ thị từng worker và giới hạn phép đo |
| 7 | Nâng cấp 3: resume kiểm chứng Merkle | Long: [MRK-06 Phần II](../long/MRK-06_Merkle_Resume_Report.md#phần-ii-báo-cáo-kỹ-thuật-nâng-cấp-3-doc_2md-resume-ở-mức-chunk-có-kiểm-chứng-cây-merkle--truyền-lại-chọn-lọc) + số liệu [INT-05 §3.3](INT-04_05_Ket_Qua.md#33-resume-kiểm-chứng-merkle-mrk--cho-long) | Có sẵn |
| 8 | Tích hợp, tương thích ngược, kiểm thử | Đức: [INT-04](INT-04_05_Ket_Qua.md#2-int-04-kiểm-thử-tích-hợp) | Có sẵn |
| 9 | Kết luận, hạn chế, hướng phát triển | Đức: trong [`BaoCao_ThuHoach.md`](BaoCao_ThuHoach.md) | Đã viết; cả nhóm đọc lại |

Gợi ý cho mỗi phần nâng cấp (5–7), theo bảng của [`Doc_2.md`](../../Doc_2.md):

1. Vấn đề của croc gốc.
2. Giải pháp và thiết kế.
3. Cách đo.
4. Biểu đồ và bảng số liệu.
5. Phân tích, kể cả chỗ nâng cấp không có lợi (vd. CPU sender của CMP trên localhost).
6. Hạn chế của phép đo.

## 2. Kiểm tra trước khi nộp (theo [`Doc_1.md`](../../Doc_1.md) mục V–VI)

**Nội dung bắt buộc**

- [ ] Bài 2: xác nhận/thay ảnh loopback trong SCH-06 bằng bằng chứng hai máy A/B; dùng số socket/endpoint đo thực tế. UDP discovery của bản đang dùng là **9999** (đã có ảnh và đối chiếu dependency), không chép lại 9009 từ đề mà không giải thích.
- [ ] Có câu trả lời cho đủ 12 câu C1.1 → C4.3.
- [ ] **Mỗi câu** có ảnh minh chứng. Thiếu ảnh bị trừ 0,5 điểm/câu.
- [ ] Mọi ảnh terminal thấy rõ **prompt có username/hostname**.
- [ ] Bài 3 có ảnh Follow TCP Stream và sơ đồ Sequence Diagram cho cả LAN lẫn Relay.
- [ ] Bài 4 có ảnh log cho thấy resume từ chunk/offset nào, và thuật toán hash dùng để kiểm tra.

**Tệp nộp**

- [ ] `BaoCao_ThuHoach.pdf`: xuất **PDF**, không nộp Word.
- [ ] `Captures/lab_croc_lan.pcapng`
- [ ] `Captures/lab_croc_relay.pcapng` (thiếu một hoặc cả hai file pcapng bị trừ 2,0 điểm)
- [ ] Nén đúng tên `LabNetwork_Nhom<SoNhom>_<HoTenSV1>_<HoTenSV2>.zip`, cấu trúc:

```
LabNetwork_Nhom<SoNhom>_<HoTenSV1>_<HoTenSV2>.zip
├── BaoCao_ThuHoach.pdf
└── Captures/
    ├── lab_croc_lan.pcapng
    └── lab_croc_relay.pcapng
```

**Liêm chính**

- [ ] Log và pcapng đều do nhóm tự chạy. Sao chép từ nhóm khác thì cả nhóm 0 điểm.

**Demo** (dry-run trước buổi nộp)

- [ ] Build `croc-upgraded` từ nhánh đã chốt; có sẵn `bin/croc-base` và bộ dữ liệu.
- [ ] Demo nén: `--adaptive-compress` với file text và zip, xem `--metrics-out`.
- [ ] Demo lập lịch: `--debug-throttle-worker 0:32k`, so `--sched static` với `--sched dynamic`.
- [ ] Demo Merkle: cắt giữa chừng, làm hỏng chunk (`bench_merkle_resume.py --corrupt FILE --chunks 3`), resume với `--merkle-resume --debug`.
