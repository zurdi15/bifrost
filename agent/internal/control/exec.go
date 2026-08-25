package control

import (
	"bytes"
	"context"
	"encoding/base64"
	"sync"
	"sync/atomic"
	"time"

	"github.com/zurdi15/bifrost/agent/internal/collectors/dockermon"
	"github.com/zurdi15/bifrost/agent/internal/protocol"
)

// bytesFlushInterval coalesces terminal output: keystroke echoes arrive
// byte by byte, and one frame per byte would swamp the socket.
const bytesFlushInterval = 20 * time.Millisecond

// execState is one live terminal: the daemon session plus traffic counters
// for the result.
type execState struct {
	session  *dockermon.ExecSession
	bytesIn  atomic.Int64
	bytesOut atomic.Int64
}

// runExec opens a shell in the container and pumps its output into
// action_bytes frames until the process exits or the action is cancelled.
func (h *Handler) runExec(
	ctx context.Context, id, containerID string, p params,
) (map[string]any, error) {
	cmd := p.Cmd
	if len(cmd) == 0 {
		cmd = []string{"/bin/sh"}
	}
	tty := p.Tty == nil || *p.Tty
	session, err := h.docker.StartExec(ctx, containerID, cmd, tty, p.Cols, p.Rows)
	if err != nil {
		return nil, err
	}
	state := &execState{session: session}
	h.mu.Lock()
	h.sessions[id] = state
	h.mu.Unlock()
	defer func() {
		h.mu.Lock()
		delete(h.sessions, id)
		h.mu.Unlock()
		session.Close()
	}()

	// Cancel (or agent shutdown) closes the connection, which ends Run.
	stop := make(chan struct{})
	defer close(stop)
	go func() {
		select {
		case <-ctx.Done():
			session.Close()
		case <-stop:
		}
	}()

	out := newByteChunker(func(chunk []byte) {
		state.bytesOut.Add(int64(len(chunk)))
		h.sendDirect(protocol.NewActionBytes(id, chunk))
	})
	runErr := session.Run(out.add)
	out.close()
	if ctx.Err() != nil {
		return h.execResult(state, -1), ctx.Err()
	}
	if runErr != nil {
		return nil, runErr
	}
	waitCtx, cancel := context.WithTimeout(context.Background(), 6*time.Second)
	defer cancel()
	code, _ := session.Wait(waitCtx)
	return h.execResult(state, code), nil
}

func (h *Handler) execResult(state *execState, exitCode int) map[string]any {
	return map[string]any{
		"exit_code": exitCode,
		"bytes_in":  state.bytesIn.Load(),
		"bytes_out": state.bytesOut.Load(),
	}
}

// Input feeds a live terminal: stdin bytes and resizes. Frames for unknown
// (finished) actions are dropped.
func (h *Handler) Input(in protocol.ActionInput) {
	h.mu.Lock()
	state := h.sessions[in.ID]
	h.mu.Unlock()
	if state == nil {
		return
	}
	if in.Data != "" {
		if data, err := base64.StdEncoding.DecodeString(in.Data); err == nil && len(data) > 0 {
			if n, err := state.session.Write(data); err == nil {
				state.bytesIn.Add(int64(n))
			}
		}
	}
	if in.Resize != nil && in.Resize.Cols > 0 && in.Resize.Rows > 0 {
		ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
		defer cancel()
		_ = state.session.Resize(ctx, in.Resize.Cols, in.Resize.Rows)
	}
}

// byteChunker coalesces raw output into frames every flush interval, or
// sooner when a chunk grows large.
type byteChunker struct {
	emit func([]byte)
	mu   sync.Mutex
	buf  bytes.Buffer
	stop chan struct{}
	done chan struct{}
}

const byteChunkMax = 16 * 1024

func newByteChunker(emit func([]byte)) *byteChunker {
	c := &byteChunker{emit: emit, stop: make(chan struct{}), done: make(chan struct{})}
	go c.loop()
	return c
}

func (c *byteChunker) add(b []byte) {
	c.mu.Lock()
	c.buf.Write(b)
	full := c.buf.Len() >= byteChunkMax
	c.mu.Unlock()
	if full {
		c.flush()
	}
}

func (c *byteChunker) flush() {
	c.mu.Lock()
	if c.buf.Len() == 0 {
		c.mu.Unlock()
		return
	}
	chunk := make([]byte, c.buf.Len())
	copy(chunk, c.buf.Bytes())
	c.buf.Reset()
	c.mu.Unlock()
	c.emit(chunk)
}

func (c *byteChunker) loop() {
	defer close(c.done)
	ticker := time.NewTicker(bytesFlushInterval)
	defer ticker.Stop()
	for {
		select {
		case <-ticker.C:
			c.flush()
		case <-c.stop:
			c.flush()
			return
		}
	}
}

func (c *byteChunker) close() {
	close(c.stop)
	<-c.done
}
