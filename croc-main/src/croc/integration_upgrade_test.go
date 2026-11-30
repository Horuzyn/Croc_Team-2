package croc

// INT-04: kiểm thử tích hợp ba nâng cấp trên cùng một lượt truyền —
// nén thích ứng theo chunk (CMP), lập lịch work-stealing (SCH) và resume
// kiểm chứng bằng Merkle (MRK) — cùng tương thích ngược với croc-base.
//
// Ma trận New↔Base dùng binary croc-base thật và chỉ chạy khi có nó:
//
//	CROC_BASE_BIN=bin/croc-base go test -run TestUpgradeCompatWithCrocBase ./src/croc

import (
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/json"
	"fmt"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/schollz/croc/v11/src/models"
)

const upgradeChunkSize = models.TCP_BUFFER_SIZE / 2

// upgradedOptions bật cả ba nâng cấp.
func upgradedOptions(metricsOut string) Options {
	return Options{
		AdaptiveCompress: true,
		SchedMode:        SchedModeDynamic,
		MerkleResume:     true,
		MetricsOut:       metricsOut,
	}
}

// writeCompressiblePayload ghi dữ liệu dạng log, nén được.
func writeCompressiblePayload(t *testing.T, dir, name string, size int) (string, [32]byte) {
	t.Helper()
	var buf bytes.Buffer
	for i := 0; buf.Len() < size; i++ {
		fmt.Fprintf(&buf, "2026-11-29T10:%02d:%02d INFO chunk %d acknowledged by receiver\n", i/60%60, i%60, i)
	}
	data := buf.Bytes()[:size]
	path := filepath.Join(dir, name)
	if err := os.WriteFile(path, data, 0o600); err != nil {
		t.Fatal(err)
	}
	return path, sha256.Sum256(data)
}

// telemetryEvents đếm số bản ghi theo tên sự kiện trong các file JSONL.
func telemetryEvents(t *testing.T, paths ...string) map[string]int {
	t.Helper()
	counts := map[string]int{}
	for _, path := range paths {
		raw, err := os.ReadFile(path)
		if os.IsNotExist(err) {
			continue
		}
		if err != nil {
			t.Fatal(err)
		}
		for line := range strings.SplitSeq(strings.TrimSpace(string(raw)), "\n") {
			if line == "" {
				continue
			}
			var event struct {
				Event string `json:"event"`
			}
			if err := json.Unmarshal([]byte(line), &event); err != nil {
				t.Fatalf("dòng telemetry hỏng %q: %v", line, err)
			}
			counts[event.Event]++
		}
	}
	return counts
}

func requireSameFile(t *testing.T, path string, want [32]byte) {
	t.Helper()
	if got := sha256File(t, path); got != want {
		t.Fatalf("%s: SHA-256 không khớp", filepath.Base(path))
	}
}

func TestUpgradeAllFeaturesTogether(t *testing.T) {
	srcDir, metricsDir := t.TempDir(), t.TempDir()
	textPath, textSum := writeCompressiblePayload(t, srcDir, "upgrade.log", 4<<20)
	randomPath, randomSum := writeDeterministicPayload(t, srcDir, "upgrade.bin", 4<<20, 2911)
	senderMetrics := filepath.Join(metricsDir, "sender.jsonl")
	receiverMetrics := filepath.Join(metricsDir, "receiver.jsonl")

	senderOpts := upgradedOptions(senderMetrics)
	senderOpts.DebugThrottleWorker = "0:256k"
	recvDir, sender, receiver, _ := runLiveRelayTransferWithClients(
		t, 4, []string{textPath, randomPath},
		senderOpts, upgradedOptions(receiverMetrics), nil,
	)

	requireSameFile(t, filepath.Join(recvDir, "upgrade.log"), textSum)
	requireSameFile(t, filepath.Join(recvDir, "upgrade.bin"), randomSum)

	for name, client := range map[string]*Client{"sender": sender, "receiver": receiver} {
		if !client.peerAdaptiveCompress || !client.peerDynamicChunkSched || !client.peerMerkleChunkResume {
			t.Fatalf("%s chưa thương lượng đủ 3 tính năng: adaptive=%v dynamic=%v merkle=%v", name,
				client.peerAdaptiveCompress, client.peerDynamicChunkSched, client.peerMerkleChunkResume)
		}
	}
	if mode := sender.effectiveSchedMode(); mode != SchedModeDynamic {
		t.Fatalf("sender dùng lập lịch %q, muốn dynamic", mode)
	}
	events := telemetryEvents(t, senderMetrics, receiverMetrics)
	for _, name := range []string{"chunk_compress", "stream_stat", "merkle_verify"} {
		if events[name] == 0 {
			t.Fatalf("thiếu sự kiện telemetry %s: %v", name, events)
		}
	}
}

func TestUpgradeFallsBackWithLegacyPeer(t *testing.T) {
	// Peer "cũ": không bật Merkle và chọn lập lịch static, nên không quảng bá
	// dynamic-chunk-sched-v1 lẫn merkle-chunk-resume-v1.
	legacy := Options{SchedMode: SchedModeStatic}
	cases := []struct {
		name             string
		senderUpgraded   bool
		receiverUpgraded bool
	}{
		{"new-sender_legacy-receiver", true, false},
		{"legacy-sender_new-receiver", false, true},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			srcDir, metricsDir := t.TempDir(), t.TempDir()
			path, sum := writeCompressiblePayload(t, srcDir, "fallback.log", 2<<20)
			metrics := filepath.Join(metricsDir, "upgraded.jsonl")
			senderOpts, receiverOpts := legacy, legacy
			if tc.senderUpgraded {
				senderOpts = upgradedOptions(metrics)
			}
			if tc.receiverUpgraded {
				receiverOpts = upgradedOptions(metrics)
			}

			recvDir, sender, receiver, _ := runLiveRelayTransferWithClients(
				t, 4, []string{path}, senderOpts, receiverOpts, nil,
			)

			requireSameFile(t, filepath.Join(recvDir, "fallback.log"), sum)
			upgraded := receiver
			if tc.senderUpgraded {
				upgraded = sender
			}
			if upgraded.peerDynamicChunkSched || upgraded.peerMerkleChunkResume {
				t.Fatalf("peer cũ không quảng bá mà vẫn bật: dynamic=%v merkle=%v",
					upgraded.peerDynamicChunkSched, upgraded.peerMerkleChunkResume)
			}
			if mode := upgraded.effectiveSchedMode(); mode != SchedModeStatic {
				t.Fatalf("phải lùi về static, đang %q", mode)
			}
			if n := telemetryEvents(t, metrics)["merkle_verify"]; n != 0 {
				t.Fatalf("không được kiểm Merkle khi peer không hỗ trợ, có %d sự kiện", n)
			}
		})
	}
}

// TestUpgradeMerkleRepairsChunkCorruptedInTransit: chunk hỏng trên đường
// truyền phải được xin lại đúng một lần khi bật cả dynamic scheduler. Nếu
// receiveData không xoá offset sửa khỏi bitset nhận (SCH-05) trước lượt sửa,
// chunk gửi lại bị coi là trùng và lượt truyền treo.
func TestUpgradeMerkleRepairsChunkCorruptedInTransit(t *testing.T) {
	const (
		fileSize  = 8 << 20
		badChunk  = 100
		badOffset = badChunk*upgradeChunkSize + 77
	)
	srcDir, metricsDir := t.TempDir(), t.TempDir()
	srcPath, want := writeDeterministicPayload(t, srcDir, "repair.bin", fileSize, 2026)
	original, err := os.ReadFile(srcPath)
	if err != nil {
		t.Fatal(err)
	}
	info, err := os.Stat(srcPath)
	if err != nil {
		t.Fatal(err)
	}
	writeByte := func(v byte) {
		f, err := os.OpenFile(srcPath, os.O_RDWR, 0)
		if err != nil {
			t.Error(err)
			return
		}
		_, err = f.WriteAt([]byte{v}, badOffset)
		if closeErr := f.Close(); err == nil {
			err = closeErr
		}
		if err != nil {
			t.Error(err)
		}
		// Giữ mtime để sender không coi file nguồn đã bị thay.
		_ = os.Chtimes(srcPath, info.ModTime(), info.ModTime())
	}

	receiverMetrics := filepath.Join(metricsDir, "receiver.jsonl")
	recvOpts := upgradedOptions(receiverMetrics)

	// Hỏng file nguồn sau khi receiver đã có cây Merkle, rồi trả lại ngay khi
	// receiver phát hiện chunk hỏng: lượt đầu nhận sai, lượt sửa nhận đúng.
	var injector sync.WaitGroup
	startInjector := func(receiver *Client) {
		injector.Go(func() {
			deadline := time.Now().Add(30 * time.Second)
			for receiver.merkleTreeForFile(0) == nil && time.Now().Before(deadline) {
				time.Sleep(100 * time.Microsecond)
			}
			writeByte(original[badOffset] ^ 0xFF)
			for time.Now().Before(deadline) {
				receiver.merkle.mu.Lock()
				found := len(receiver.merkle.corruptChunks) > 0
				receiver.merkle.mu.Unlock()
				if found {
					break
				}
				time.Sleep(100 * time.Microsecond)
			}
			writeByte(original[badOffset])
		})
	}

	relay := startTestRelay(t, 4)
	recvDir := t.TempDir()
	secret := fmt.Sprintf("int04-repair-%d", time.Now().UnixNano())
	common := upgradedOptions("")
	common.SharedSecret = secret
	common.Curve = "p256"
	common.RelayAddress = relay.address
	common.RelayPassword = models.DEFAULT_PASSPHRASE
	common.DisableLocal = true
	common.DisableClipboard = true

	senderOpts := common
	senderOpts.IsSender = true
	senderOpts.Transport = TransportRelay
	senderOpts.RelayPorts = relay.allPorts
	recvOpts.SharedSecret = secret
	recvOpts.Curve = "p256"
	recvOpts.RelayAddress = relay.address
	recvOpts.RelayPassword = models.DEFAULT_PASSPHRASE
	recvOpts.DisableLocal = true
	recvOpts.DisableClipboard = true
	recvOpts.NoPrompt = true
	recvOpts.Overwrite = true
	recvOpts.OutDir = recvDir

	sender, err := newTestClient(senderOpts)
	if err != nil {
		t.Fatal(err)
	}
	receiver, err := newTestClient(recvOpts)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { cancelClients(sender, receiver) })
	startInjector(receiver)

	files, folders, total, err := GetFilesInfo([]string{srcPath}, false, false, nil)
	if err != nil {
		t.Fatal(err)
	}
	results := make(chan error, 2)
	go func() { results <- receiver.Receive() }()
	go func() { results <- sender.Send(files, folders, total) }()
	timeout := time.After(60 * time.Second)
	for range 2 {
		select {
		case err := <-results:
			if err != nil {
				t.Fatalf("truyền lỗi: %v", err)
			}
		case <-timeout:
			t.Fatal("quá 60s: lượt sửa chunk không hoàn tất")
		}
	}
	injector.Wait()

	requireSameFile(t, filepath.Join(recvDir, "repair.bin"), want)
	receiver.merkle.mu.Lock()
	rounds := receiver.merkle.repairRound
	receiver.merkle.mu.Unlock()
	if rounds != 1 {
		t.Fatalf("muốn đúng 1 vòng sửa, có %d", rounds)
	}
	if mode := sender.effectiveSchedMode(); mode != SchedModeDynamic {
		t.Fatalf("sender dùng lập lịch %q, muốn dynamic", mode)
	}

	var repaired bool
	raw, _ := os.ReadFile(receiverMetrics)
	for line := range strings.SplitSeq(strings.TrimSpace(string(raw)), "\n") {
		var event struct {
			Event              string `json:"event"`
			CorruptChunks      int    `json:"corrupt_chunks"`
			RetransmittedBytes int64  `json:"retransmitted_bytes"`
		}
		if json.Unmarshal([]byte(line), &event) == nil && event.Event == "merkle_verify" && event.CorruptChunks == 1 {
			repaired = event.RetransmittedBytes == upgradeChunkSize
		}
	}
	if !repaired {
		t.Fatalf("không thấy merkle_verify sửa đúng 1 chunk (%d byte):\n%s", upgradeChunkSize, raw)
	}
}

// --- Ma trận New↔Base với binary croc-base thật -----------------------------

func crocBaseBinary(t *testing.T) string {
	t.Helper()
	path := os.Getenv("CROC_BASE_BIN")
	if path == "" {
		t.Skip("đặt CROC_BASE_BIN=đường/dẫn/croc-base để chạy ma trận New↔Base")
	}
	if !filepath.IsAbs(path) {
		// go test chạy trong thư mục package; đường dẫn tương đối tính từ
		// thư mục gốc module (nơi có go.mod), như lệnh ở đầu file.
		dir, err := os.Getwd()
		if err != nil {
			t.Fatal(err)
		}
		for {
			if _, err := os.Stat(filepath.Join(dir, "go.mod")); err == nil {
				break
			}
			parent := filepath.Dir(dir)
			if parent == dir {
				t.Fatal("không tìm thấy go.mod để tính CROC_BASE_BIN")
			}
			dir = parent
		}
		path = filepath.Join(dir, path)
	}
	if _, err := os.Stat(path); err != nil {
		t.Fatalf("CROC_BASE_BIN: %v", err)
	}
	return path
}

// lockedBuffer gom output của tiến trình con, đọc được trong lúc nó chạy.
type lockedBuffer struct {
	mu  sync.Mutex
	buf bytes.Buffer
}

func (b *lockedBuffer) Write(p []byte) (int, error) {
	b.mu.Lock()
	defer b.mu.Unlock()
	return b.buf.Write(p)
}

func (b *lockedBuffer) String() string {
	b.mu.Lock()
	defer b.mu.Unlock()
	return b.buf.String()
}

func baseCommand(t *testing.T, ctx context.Context, binary string, relay testRelay, secret, dir string, args ...string) (*exec.Cmd, *lockedBuffer) {
	t.Helper()
	global := []string{
		"--relay", relay.address, "--relay6", "", "--no-update-check",
		"--ignore-stdin", "--disable-clipboard", "--yes",
	}
	cmd := exec.CommandContext(ctx, binary, append(global, args...)...)
	cmd.Dir = dir
	for _, entry := range os.Environ() {
		if !strings.HasPrefix(strings.ToUpper(entry), "CROC_") {
			cmd.Env = append(cmd.Env, entry)
		}
	}
	cmd.Env = append(cmd.Env, "CROC_SECRET="+secret, "CROC_CONFIG_DIR="+t.TempDir())
	output := &lockedBuffer{}
	cmd.Stdout, cmd.Stderr = output, output
	return cmd, output
}

func TestUpgradeCompatWithCrocBase(t *testing.T) {
	base := crocBaseBinary(t)

	connect := func(o Options, relay testRelay, secret string) Options {
		o.SharedSecret = secret
		o.Curve = "p256"
		o.RelayAddress = relay.address
		o.RelayPassword = models.DEFAULT_PASSPHRASE
		o.DisableLocal = true
		o.DisableClipboard = true
		return o
	}
	checkLegacyNegotiated := func(t *testing.T, c *Client) {
		t.Helper()
		if c.peerAdaptiveCompress || c.peerDynamicChunkSched || c.peerMerkleChunkResume {
			t.Fatalf("croc-base không quảng bá tính năng mới mà vẫn bật: adaptive=%v dynamic=%v merkle=%v",
				c.peerAdaptiveCompress, c.peerDynamicChunkSched, c.peerMerkleChunkResume)
		}
	}

	t.Run("new-sender_base-receiver", func(t *testing.T) {
		relay := startTestRelay(t, 4)
		srcDir, recvDir := t.TempDir(), t.TempDir()
		path, sum := writeCompressiblePayload(t, srcDir, "to-base.log", 4<<20)
		secret := fmt.Sprintf("int04-tobase-%d", time.Now().UnixNano())

		opts := connect(upgradedOptions(""), relay, secret)
		opts.IsSender = true
		opts.Transport = TransportRelay
		opts.RelayPorts = relay.allPorts
		sender, err := newTestClient(opts)
		if err != nil {
			t.Fatal(err)
		}
		t.Cleanup(func() { cancelClients(sender) })
		files, folders, total, err := GetFilesInfo([]string{path}, false, false, nil)
		if err != nil {
			t.Fatal(err)
		}
		sendErr := make(chan error, 1)
		go func() { sendErr <- sender.Send(files, folders, total) }()

		ctx, cancel := context.WithTimeout(t.Context(), 60*time.Second)
		defer cancel()
		cmd, output := baseCommand(t, ctx, base, relay, secret, recvDir, "--overwrite", "--out", recvDir)
		if err := cmd.Run(); err != nil {
			t.Fatalf("croc-base nhận lỗi: %v\n%s", err, output)
		}
		select {
		case err := <-sendErr:
			if err != nil {
				t.Fatalf("bản mới gửi lỗi: %v", err)
			}
		case <-ctx.Done():
			t.Fatal("bản mới gửi quá thời gian")
		}
		requireSameFile(t, filepath.Join(recvDir, "to-base.log"), sum)
		checkLegacyNegotiated(t, sender)
	})

	t.Run("base-sender_new-receiver", func(t *testing.T) {
		relay := startTestRelay(t, 4)
		srcDir, recvDir := t.TempDir(), t.TempDir()
		_, sum := writeCompressiblePayload(t, srcDir, "from-base.log", 4<<20)
		secret := fmt.Sprintf("int04-frombase-%d", time.Now().UnixNano())

		ctx, cancel := context.WithTimeout(t.Context(), 60*time.Second)
		defer cancel()
		cmd, output := baseCommand(t, ctx, base, relay, secret, srcDir,
			"send", "--no-local", "--transport", "relay", "from-base.log")
		if err := cmd.Start(); err != nil {
			t.Fatal(err)
		}
		sendDone := make(chan error, 1)
		go func() { sendDone <- cmd.Wait() }()
		// Chờ croc-base vào phòng relay rồi mới cho receiver nối.
		for !strings.Contains(output.String(), "Sending 'from-base.log'") {
			select {
			case err := <-sendDone:
				t.Fatalf("croc-base thoát sớm: %v\n%s", err, output)
			case <-ctx.Done():
				t.Fatalf("croc-base chưa sẵn sàng:\n%s", output)
			case <-time.After(20 * time.Millisecond):
			}
		}

		opts := connect(upgradedOptions(""), relay, secret)
		opts.NoPrompt = true
		opts.Overwrite = true
		opts.OutDir = recvDir
		receiver, err := newTestClient(opts)
		if err != nil {
			t.Fatal(err)
		}
		t.Cleanup(func() { cancelClients(receiver) })
		if err := receiver.Receive(); err != nil {
			t.Fatalf("bản mới nhận lỗi: %v\n%s", err, output)
		}
		select {
		case err := <-sendDone:
			if err != nil {
				t.Fatalf("croc-base gửi lỗi: %v\n%s", err, output)
			}
		case <-ctx.Done():
			t.Fatalf("croc-base gửi quá thời gian:\n%s", output)
		}
		requireSameFile(t, filepath.Join(recvDir, "from-base.log"), sum)
		checkLegacyNegotiated(t, receiver)
	})
}
