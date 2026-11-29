package croc

import (
	"bufio"
	"bytes"
	"crypto/rand"
	"crypto/sha256"
	"encoding/json"
	"os"
	"path/filepath"
	"testing"

	"github.com/schollz/croc/v11/src/message"
	"github.com/stretchr/testify/assert"
	"github.com/stretchr/testify/require"
)

func TestAdaptiveCompressFeatureNegotiation(t *testing.T) {
	senderOptIn := &Client{Options: Options{IsSender: true, AdaptiveCompress: true}}
	assert.True(t, supportsFeature(senderOptIn.pakeFeatures(), message.FeatureAdaptiveChunkCompressV1))

	senderDefault := &Client{Options: Options{IsSender: true}}
	assert.False(t, supportsFeature(senderDefault.pakeFeatures(), message.FeatureAdaptiveChunkCompressV1))

	senderNoCompress := &Client{Options: Options{IsSender: true, AdaptiveCompress: true, NoCompress: true}}
	assert.False(t, supportsFeature(senderNoCompress.pakeFeatures(), message.FeatureAdaptiveChunkCompressV1))

	receiverDefault := &Client{Options: Options{IsSender: false}}
	assert.True(t, supportsFeature(receiverDefault.pakeFeatures(), message.FeatureAdaptiveChunkCompressV1))

	receiverNoCompress := &Client{Options: Options{IsSender: false, NoCompress: true}}
	assert.False(t, supportsFeature(receiverNoCompress.pakeFeatures(), message.FeatureAdaptiveChunkCompressV1))

	// useAdaptiveCompress requires opt-in, !NoCompress, peer capability, and initialized pool/controller.
	senderOptIn.initAdaptiveCompress()
	assert.False(t, senderOptIn.useAdaptiveCompress(), "must stay disabled until peer advertises capability")
	senderOptIn.peerAdaptiveCompress = true
	assert.True(t, senderOptIn.useAdaptiveCompress())
	senderOptIn.Options.NoCompress = true
	assert.False(t, senderOptIn.useAdaptiveCompress())
}

func TestAdaptiveCompressLiveMixedFileAndTelemetry(t *testing.T) {
	srcDir := t.TempDir()
	srcPath := filepath.Join(srcDir, "mixed_payload.bin")

	// First 320 KiB: highly compressible JSON log lines (10 x 32 KiB chunks).
	line := []byte(`{"ts":"2026-11-29T10:30:00Z","level":"info","msg":"adaptive compression test chunk","ok":true}` + "\n")
	textPart := bytes.Repeat(line, (320*1024)/len(line)+1)[:320*1024]

	// Next 192 KiB: incompressible cryptographic random bytes (6 x 32 KiB chunks).
	randPart := make([]byte, 192*1024)
	_, err := rand.Read(randPart)
	require.NoError(t, err)

	fullPayload := append(textPart, randPart...)
	expectedSum := sha256.Sum256(fullPayload)
	require.NoError(t, os.WriteFile(srcPath, fullPayload, 0o644))

	metricsPath := filepath.Join(t.TempDir(), "cmp04_metrics.jsonl")
	senderOpts := Options{
		AdaptiveCompress: true,
		MetricsOut:       metricsPath,
	}
	// Receiver does not pass --adaptive-compress; capability negotiation still enables it.
	receiverOpts := Options{}

	receiveDir, sender, receiver, _ := runLiveRelayTransferWithClients(
		t,
		2,
		[]string{srcPath},
		senderOpts,
		receiverOpts,
		nil,
	)

	assert.True(t, sender.peerAdaptiveCompress)
	assert.True(t, receiver.peerAdaptiveCompress)

	gotBytes, err := os.ReadFile(filepath.Join(receiveDir, "mixed_payload.bin"))
	require.NoError(t, err)
	assert.Equal(t, expectedSum, sha256.Sum256(gotBytes), "SHA-256 mismatch after adaptive transfer")

	sender.closeMetrics()

	f, err := os.Open(metricsPath)
	require.NoError(t, err)
	defer f.Close()

	type chunkCompressRecord struct {
		Event     string  `json:"event"`
		Offset    int64   `json:"offset"`
		Entropy   float64 `json:"entropy"`
		Level     int     `json:"level"`
		RawBytes  int     `json:"raw_bytes"`
		WireBytes int     `json:"wire_bytes"`
		CPUNanos  int64   `json:"cpu_ns"`
	}

	var totalEvents, compressedChunks, rawSkippedChunks int
	scanner := bufio.NewScanner(f)
	for scanner.Scan() {
		var rec chunkCompressRecord
		if err := json.Unmarshal(scanner.Bytes(), &rec); err != nil {
			continue
		}
		if rec.Event != "chunk_compress" {
			continue
		}
		totalEvents++
		if rec.Level == 0 {
			rawSkippedChunks++
			assert.Equal(t, rec.RawBytes, rec.WireBytes, "raw chunk wire_bytes must equal raw_bytes")
			assert.Greater(t, rec.Entropy, 7.5, "skipped random chunk must have high entropy")
		} else {
			compressedChunks++
			assert.Less(t, rec.WireBytes, rec.RawBytes, "compressed chunk must save bytes")
		}
	}
	require.NoError(t, scanner.Err())

	assert.GreaterOrEqual(t, totalEvents, 16, "expected telemetry for all 16 chunks")
	assert.GreaterOrEqual(t, compressedChunks, 6, "expected text chunks to be compressed")
	assert.GreaterOrEqual(t, rawSkippedChunks, 6, "expected random chunks to be skipped as raw")
}

func TestAdaptiveCompressBackwardCompatibility(t *testing.T) {
	t.Run("legacy_sender_default_flag_to_new_receiver", func(t *testing.T) {
		srcDir := t.TempDir()
		srcPath := filepath.Join(srcDir, "legacy_compat.txt")
		payload := bytes.Repeat([]byte("legacy compatibility check payload\n"), 4000)
		expectedSum := sha256.Sum256(payload)
		require.NoError(t, os.WriteFile(srcPath, payload, 0o644))

		receiveDir, sender, receiver, _ := runLiveRelayTransferWithClients(
			t,
			1,
			[]string{srcPath},
			Options{AdaptiveCompress: false},
			Options{AdaptiveCompress: true},
			nil,
		)

		assert.False(t, sender.useAdaptiveCompress())
		assert.False(t, receiver.peerAdaptiveCompress)

		gotBytes, err := os.ReadFile(filepath.Join(receiveDir, "legacy_compat.txt"))
		require.NoError(t, err)
		assert.Equal(t, expectedSum, sha256.Sum256(gotBytes))
	})

	t.Run("no_compress_overrides_adaptive_compress", func(t *testing.T) {
		srcDir := t.TempDir()
		srcPath := filepath.Join(srcDir, "nocompress.txt")
		payload := bytes.Repeat([]byte("no compress overrides adaptive flag\n"), 4000)
		expectedSum := sha256.Sum256(payload)
		require.NoError(t, os.WriteFile(srcPath, payload, 0o644))

		receiveDir, sender, receiver, _ := runLiveRelayTransferWithClients(
			t,
			1,
			[]string{srcPath},
			Options{AdaptiveCompress: true, NoCompress: true},
			Options{},
			nil,
		)

		assert.False(t, sender.useAdaptiveCompress())
		assert.False(t, receiver.peerAdaptiveCompress)

		gotBytes, err := os.ReadFile(filepath.Join(receiveDir, "nocompress.txt"))
		require.NoError(t, err)
		assert.Equal(t, expectedSum, sha256.Sum256(gotBytes))
	})
}
