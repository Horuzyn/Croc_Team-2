package compress

import (
	"compress/flate"
	"io"
	"sync"

	log "github.com/schollz/croc/v11/src/logger"
)

type sliceWriter []byte

func (s *sliceWriter) Write(p []byte) (int, error) {
	*s = append(*s, p...)
	return len(p), nil
}

type pooledWriter struct {
	writer *flate.Writer
	buf    sliceWriter
}

// LevelPool manages separate sync.Pools of flate.Writers for three
// compression levels, allowing adaptive chunk-level compression without
// allocating a new writer or bytes.Buffer per chunk.
type LevelPool struct {
	pools [3]sync.Pool
}

var supportedLevels = [3]int{
	flate.HuffmanOnly,        // index 0 (-2)
	flate.BestSpeed,          // index 1 (1)
	flate.DefaultCompression, // index 2 (-1, equivalent to level 6)
}

func levelIndex(level int) int {
	switch level {
	case flate.BestSpeed:
		return 1
	case flate.DefaultCompression:
		return 2
	default:
		return 0
	}
}

// NewLevelPool creates a pool pre-configured for HuffmanOnly, BestSpeed,
// and DefaultCompression.
func NewLevelPool() *LevelPool {
	lp := &LevelPool{}
	for i, level := range supportedLevels {
		lvl := level
		lp.pools[i] = sync.Pool{
			New: func() any {
				w, err := flate.NewWriter(io.Discard, lvl)
				if err != nil {
					panic(err)
				}
				return &pooledWriter{writer: w}
			},
		}
	}
	return lp
}

// CompressTo compresses src at the given level, reusing dst's backing array
// when capacity suffices (0 heap allocations on warm pool + pre-sized dst).
// Supported levels are flate.HuffmanOnly, flate.BestSpeed, and
// flate.DefaultCompression (others fall back to HuffmanOnly).
func (lp *LevelPool) CompressTo(dst, src []byte, level int) []byte {
	pool := &lp.pools[levelIndex(level)]
	pw := pool.Get().(*pooledWriter)
	if cap(dst) < len(src) {
		dst = make([]byte, 0, len(src))
	}
	pw.buf = dst[:0]
	pw.writer.Reset(&pw.buf)
	if _, err := pw.writer.Write(src); err != nil {
		log.Debugf("level pool write: %v", err)
	}
	if err := pw.writer.Close(); err != nil {
		log.Debugf("level pool close: %v", err)
	}
	out := []byte(pw.buf)
	pw.buf = nil
	pw.writer.Reset(io.Discard)
	pool.Put(pw)
	return out
}
