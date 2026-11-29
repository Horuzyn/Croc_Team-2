# CMP-04: Tích hợp Per-Chunk Adaptive Compression vào `sendData` / `receiveData`

## 1. Wire Framing

Khi cả hai peer thương lượng thành công feature `adaptive-chunk-compress-v1` (qua PAKE `Features`):

```
EncryptAEAD( [1B CodecHeader] + [8B Offset LE] + [Payload] )
```

- `CodecHeader = 0x00 (CodecRaw)`: `Payload` là raw chunk (`<= 32 KiB`), Receiver bỏ qua `DecompressTo`.
- `CodecHeader = 0x01 (CodecFlate)`: `Payload` là dữ liệu nén `flate`, Receiver gọi `DecompressTo`.
- `8B Offset LE` nằm ngoài phần nén để Receiver đọc `position` và kiểm tra bounds trước khi giải nén.

## 2. Feature Negotiation & Backward Compatibility

- Receiver (khi `!NoCompress`) luôn quảng bá `message.FeatureAdaptiveChunkCompressV1`.
- Sender chỉ quảng bá `message.FeatureAdaptiveChunkCompressV1` khi `Options.AdaptiveCompress && !Options.NoCompress`.
- Truyền small-file bundle (`queue.progress != nil`), peer cũ (`!peerAdaptiveCompress`), hoặc `--no-compress` giữ nguyên nhánh legacy.

## 3. Shared Controller & Telemetry

- `Client.adaptivePool` (`*compress.LevelPool`) và `Client.adaptiveController` (`*compress.AdaptiveController`) được khởi tạo trong `initUpgrades()` và dùng chung giữa mọi worker `sendData`.
- Sau khi `dataConn.Send` hoàn tất, `sendData` gọi `adaptiveController.RecordChunk(compressDur, netSendDuration)` và ghi `telemetry.ChunkCompress` (`Level = 0` khi `CodecRaw`).
