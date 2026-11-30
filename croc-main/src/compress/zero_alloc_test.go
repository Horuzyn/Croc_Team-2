package compress

import (
	"bytes"
	"compress/flate"
	"crypto/rand"
	"sync"
	"testing"
	"time"

	"github.com/stretchr/testify/assert"
	"github.com/stretchr/testify/require"
)

var (
	allocFloatSink  float64
	allocIntSink    int
	allocBytesSink  []byte
	allocResultSink ChunkResult
)

func TestZeroAllocHotPath(t *testing.T) {
	rnd := make([]byte, 32*1024)
	_, err := rand.Read(rnd)
	require.NoError(t, err)
	text := bytes.Repeat(fable, 16)[:32*1024]

	t.Run("EntropyEstimate", func(t *testing.T) {
		allocs := testing.AllocsPerRun(50, func() {
			allocFloatSink = EntropyEstimate(rnd)
		})
		assert.Equal(t, float64(0), allocs, "EntropyEstimate must be zero-alloc")
	})

	t.Run("AdaptiveController", func(t *testing.T) {
		ctrl := NewAdaptiveController()
		// Pre-warm state machine before measuring allocations.
		for range 10 {
			ctrl.RecordChunk(2*time.Millisecond, 5*time.Millisecond)
		}
		allocs := testing.AllocsPerRun(50, func() {
			ctrl.RecordChunk(2*time.Millisecond, 5*time.Millisecond)
			allocIntSink = ctrl.RecommendLevel()
		})
		assert.Equal(t, float64(0), allocs, "AdaptiveController hot path must be zero-alloc")
	})

	t.Run("AdaptiveCompressChunk_CodecRawFastPath", func(t *testing.T) {
		lp := NewLevelPool()
		dst := make([]byte, 0, len(rnd))
		allocs := testing.AllocsPerRun(50, func() {
			allocResultSink = AdaptiveCompressChunk(lp, dst, rnd, flate.BestSpeed)
		})
		assert.Equal(t, float64(0), allocs, "incompressible fast path must be zero-alloc")
	})

	t.Run("LevelPool_CompressTo_And_CodecFlate", func(t *testing.T) {
		if isRaceDetector {
			t.Skip("sync.Pool intentionally drops items under -race, inflating allocation counts")
		}
		lp := NewLevelPool()
		dst := make([]byte, 0, len(text))

		for _, lvl := range []int{flate.HuffmanOnly, flate.BestSpeed, flate.DefaultCompression} {
			// Warm up the pool writer for this compression level.
			dst = lp.CompressTo(dst, text, lvl)
			allocs := testing.AllocsPerRun(30, func() {
				out := lp.CompressTo(dst, text, lvl)
				dst = out[:0]
				allocBytesSink = out
			})
			assert.Equal(t, float64(0), allocs, "LevelPool.CompressTo at level %d must be zero-alloc", lvl)
		}

		allocs := testing.AllocsPerRun(30, func() {
			res := AdaptiveCompressChunk(lp, dst, text, flate.BestSpeed)
			dst = res.Data[:0]
			allocResultSink = res
		})
		assert.Equal(t, float64(0), allocs, "AdaptiveCompressChunk slow path with warm pool must be zero-alloc")
	})
}

func TestAdaptivePipelineConcurrentRace(t *testing.T) {
	lp := NewLevelPool()
	ctrl := NewAdaptiveController()

	text := bytes.Repeat(fable, 16)[:32*1024]
	logLine := []byte(`{"ts":"2026-11-29T10:45:00Z","lvl":"info","ok":true,"n":32768}` + "\n")
	jsonChunk := bytes.Repeat(logLine, 600)[:32*1024]
	rnd := make([]byte, 32*1024)
	_, err := rand.Read(rnd)
	require.NoError(t, err)

	chunks := [][]byte{text, jsonChunk, rnd}

	var wg sync.WaitGroup
	for g := range 8 {
		wg.Add(1)
		go func(workerID int) {
			defer wg.Done()
			dst := make([]byte, 0, 32*1024)
			decompDst := make([]byte, 0, 32*1024)

			for iter := range 60 {
				src := chunks[(workerID+iter)%len(chunks)]
				lvl := ctrl.RecommendLevel()

				t0 := time.Now()
				res := AdaptiveCompressChunk(lp, dst, src, lvl)
				cDur := time.Since(t0)

				if res.Codec == CodecFlate {
					dst = res.Data
					recovered, decErr := DecompressTo(decompDst, res.Data, int64(len(src)))
					require.NoError(t, decErr)
					assert.Equal(t, src, recovered)
					decompDst = recovered
				} else {
					assert.Equal(t, src, res.Data)
				}

				if (workerID+iter)%2 == 0 {
					ctrl.RecordChunk(cDur, 5*time.Millisecond)
				} else {
					ctrl.RecordChunk(cDur, 200*time.Microsecond)
				}
			}
		}(g)
	}
	wg.Wait()
}

func BenchmarkAdaptiveVsBaseline(b *testing.B) {
	lp := NewLevelPool()
	text := bytes.Repeat(fable, 16)[:32*1024]
	rnd := make([]byte, 32*1024)
	_, err := rand.Read(rnd)
	require.NoError(b, err)

	b.Run("Text_BaselineCompressTo", func(b *testing.B) {
		b.SetBytes(int64(len(text)))
		b.ReportAllocs()
		dst := make([]byte, 0, len(text))
		for range b.N {
			dst = CompressTo(dst, text)
			allocBytesSink = dst
		}
	})

	b.Run("Text_AdaptiveBestSpeed", func(b *testing.B) {
		b.SetBytes(int64(len(text)))
		b.ReportAllocs()
		dst := make([]byte, 0, len(text))
		dst = lp.CompressTo(dst, text, flate.BestSpeed)
		b.ResetTimer()
		for range b.N {
			res := AdaptiveCompressChunk(lp, dst, text, flate.BestSpeed)
			dst = res.Data
			allocResultSink = res
		}
	})

	b.Run("Random_BaselineCompressTo", func(b *testing.B) {
		b.SetBytes(int64(len(rnd)))
		b.ReportAllocs()
		dst := make([]byte, 0, len(rnd))
		for range b.N {
			dst = CompressTo(dst, rnd)
			allocBytesSink = dst
		}
	})

	b.Run("Random_AdaptiveSkipZeroAlloc", func(b *testing.B) {
		b.SetBytes(int64(len(rnd)))
		b.ReportAllocs()
		dst := make([]byte, 0, len(rnd))
		for range b.N {
			allocResultSink = AdaptiveCompressChunk(lp, dst, rnd, flate.BestSpeed)
		}
	})
}
