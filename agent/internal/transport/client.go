package transport

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"log/slog"
	"math/rand"
	"net/http"
	"strings"
	"sync/atomic"
	"time"

	"github.com/coder/websocket"

	"github.com/zurdi15/bifrost/agent/internal/protocol"
)

const (
	backoffBase = 1 * time.Second
	backoffCap  = 60 * time.Second
	ringSize    = 2048
	// directSize bounds unsequenced frames (log chunks) waiting for the
	// socket; past it, SendDirect drops — logs are never worth a backlog.
	directSize = 256
)

var errPendingApproval = errors.New("node pending approval on the hub")

// Client owns the outbound WebSocket: it sequences and buffers data frames,
// resumes after reconnects, honors acks and live config pushes. It keeps no
// state on disk — a lost per-agent token simply re-enrolls by fingerprint.
type Client struct {
	wsURL       string
	enrollToken string
	fingerprint string
	hello       protocol.Hello

	ring       *Ring
	seq        atomic.Uint64
	agentToken atomic.Pointer[string]

	// Out receives data frames from collectors; the pump sequences and rings
	// them even while disconnected, so a hub outage loses nothing (beyond the
	// ring's graceful thinning).
	Out    chan protocol.Sequenced
	notify chan struct{}
	// direct carries unsequenced frames (action_log) straight to the socket:
	// no seq, no ring, dropped when nobody is listening.
	direct chan []byte

	// OnConfig fires on hello_ack and on live config pushes from the hub.
	OnConfig func(protocol.AgentConfig)
	// OnSpeedtest fires when the hub asks for a speedtest; runs in its own
	// goroutine so a slow test never blocks the read loop.
	OnSpeedtest func(id int64)
	// OnAction / OnActionCancel receive hub-issued control actions; the
	// handler must return quickly (it runs the action in its own goroutine).
	OnAction       func(protocol.Action)
	OnActionCancel func(id string)
	// OnActionInput feeds an interactive action (a terminal): stdin bytes
	// and resizes. Must not block.
	OnActionInput func(protocol.ActionInput)

	heartbeatInterval atomic.Int64 // seconds
}

func NewClient(hubURL, enrollToken, fingerprint string, hello protocol.Hello) (*Client, error) {
	wsURL, err := toWsURL(hubURL)
	if err != nil {
		return nil, err
	}
	c := &Client{
		wsURL:       wsURL,
		enrollToken: enrollToken,
		fingerprint: fingerprint,
		hello:       hello,
		ring:        NewRing(ringSize),
		Out:         make(chan protocol.Sequenced, 64),
		notify:      make(chan struct{}, 1),
		direct:      make(chan []byte, directSize),
	}
	c.heartbeatInterval.Store(15)
	return c, nil
}

func toWsURL(hubURL string) (string, error) {
	switch {
	case strings.HasPrefix(hubURL, "http://"):
		hubURL = "ws://" + strings.TrimPrefix(hubURL, "http://")
	case strings.HasPrefix(hubURL, "https://"):
		hubURL = "wss://" + strings.TrimPrefix(hubURL, "https://")
	case strings.HasPrefix(hubURL, "ws://"), strings.HasPrefix(hubURL, "wss://"):
	default:
		return "", fmt.Errorf("hub url must be http(s):// or ws(s)://, got %q", hubURL)
	}
	return strings.TrimSuffix(hubURL, "/") + "/api/ws/agent", nil
}

// Run reconnects forever with jittered exponential backoff until ctx ends.
func (c *Client) Run(ctx context.Context) {
	go c.pump(ctx)
	backoff := backoffBase
	for {
		start := time.Now()
		err := c.session(ctx)
		if ctx.Err() != nil {
			return
		}
		if time.Since(start) > backoffCap {
			backoff = backoffBase // the session was healthy for a while
		}
		wait := backoff/2 + time.Duration(rand.Int63n(int64(backoff)/2+1))
		if errors.Is(err, errPendingApproval) {
			wait = backoffCap
			slog.Info("waiting for approval on the hub", "retry_in", wait)
		} else if err != nil {
			slog.Warn("hub connection lost", "err", err, "retry_in", wait)
		}
		select {
		case <-ctx.Done():
			return
		case <-time.After(wait):
		}
		if backoff < backoffCap {
			backoff *= 2
		}
	}
}

// pump drains collector frames into the ring regardless of connection state.
func (c *Client) pump(ctx context.Context) {
	for {
		select {
		case <-ctx.Done():
			return
		case msg := <-c.Out:
			seq := c.seq.Add(1)
			msg.SetSeq(seq)
			frame, err := json.Marshal(msg)
			if err != nil {
				continue
			}
			c.ring.Push(seq, frame)
			select {
			case c.notify <- struct{}{}:
			default:
			}
		}
	}
}

// SendDirect queues an unsequenced frame for the live socket. It never
// blocks: with no session, or a full buffer, the frame is dropped.
func (c *Client) SendDirect(v any) {
	frame, err := json.Marshal(v)
	if err != nil {
		return
	}
	select {
	case c.direct <- frame:
	default:
	}
}

// discardDirect empties the direct buffer: whatever piled up while
// disconnected is stale log output nobody asked to have replayed.
func (c *Client) discardDirect() {
	for {
		select {
		case <-c.direct:
		default:
			return
		}
	}
}

func (c *Client) token() string {
	if t := c.agentToken.Load(); t != nil {
		return *t
	}
	return c.enrollToken
}

func (c *Client) session(ctx context.Context) error {
	headers := http.Header{}
	headers.Set("Authorization", "Bearer "+c.token())
	headers.Set("X-Bifrost-Fingerprint", c.fingerprint)

	dialCtx, cancel := context.WithTimeout(ctx, 15*time.Second)
	conn, _, err := websocket.Dial(dialCtx, c.wsURL, &websocket.DialOptions{HTTPHeader: headers})
	cancel()
	if err != nil {
		// A stale per-agent token (hub wiped, node deleted) must not lock us
		// out forever: fall back to enrollment for the next attempt.
		if c.agentToken.Load() != nil {
			c.agentToken.Store(nil)
		}
		return fmt.Errorf("dial: %w", err)
	}
	defer conn.Close(websocket.StatusNormalClosure, "")
	conn.SetReadLimit(1 << 20)

	// start_seq = position before our oldest undelivered frame: everything
	// after it is still resendable from the ring, so the hub can rewind its
	// dedup position to exactly there (fresh process → 0 → full reset).
	hello := c.hello
	hello.StartSeq = c.seq.Load()
	if first, ok := c.ring.First(); ok {
		hello.StartSeq = first - 1
	}
	if err := c.writeJSON(ctx, conn, hello); err != nil {
		return fmt.Errorf("hello: %w", err)
	}

	ack, err := c.awaitHelloAck(ctx, conn)
	if err != nil {
		return err
	}
	if ack.AgentToken != "" {
		token := ack.AgentToken
		c.agentToken.Store(&token)
	}
	if ack.Config.HeartbeatIntervalS > 0 {
		c.heartbeatInterval.Store(int64(ack.Config.HeartbeatIntervalS))
	}
	if c.OnConfig != nil {
		c.OnConfig(ack.Config)
	}
	slog.Info("connected to hub", "node_uuid", ack.NodeUUID, "resume_from", ack.ResumeFromSeq)

	c.discardDirect()

	sent := ack.ResumeFromSeq
	flush := func() error {
		for _, entry := range c.ring.After(sent) {
			if err := conn.Write(ctx, websocket.MessageText, entry.Frame); err != nil {
				return err
			}
			sent = entry.Seq
		}
		return nil
	}
	if err := flush(); err != nil {
		return fmt.Errorf("resume: %w", err)
	}

	incoming := make(chan []byte, 8)
	readErr := make(chan error, 1)
	go func() {
		for {
			_, data, err := conn.Read(ctx)
			if err != nil {
				readErr <- err
				return
			}
			incoming <- data
		}
	}()

	heartbeat := time.NewTicker(time.Duration(c.heartbeatInterval.Load()) * time.Second)
	defer heartbeat.Stop()

	for {
		select {
		case <-ctx.Done():
			return nil
		case err := <-readErr:
			return err
		case <-c.notify:
			if err := flush(); err != nil {
				return err
			}
		case frame := <-c.direct:
			if err := conn.Write(ctx, websocket.MessageText, frame); err != nil {
				return err
			}
		case <-heartbeat.C:
			frame, _ := json.Marshal(protocol.NewHeartbeat(c.seq.Load(), time.Now().Unix()))
			if err := conn.Write(ctx, websocket.MessageText, frame); err != nil {
				return err
			}
		case data := <-incoming:
			if err := c.handleMessage(data); err != nil {
				return err
			}
		}
	}
}

func (c *Client) awaitHelloAck(ctx context.Context, conn *websocket.Conn) (*protocol.HelloAck, error) {
	readCtx, cancel := context.WithTimeout(ctx, 15*time.Second)
	defer cancel()
	_, data, err := conn.Read(readCtx)
	if err != nil {
		return nil, fmt.Errorf("await hello_ack: %w", err)
	}
	msgType, err := protocol.MessageType(data)
	if err != nil {
		return nil, err
	}
	switch msgType {
	case "hello_ack":
		var ack protocol.HelloAck
		if err := json.Unmarshal(data, &ack); err != nil {
			return nil, err
		}
		return &ack, nil
	case "error":
		var errMsg protocol.ErrorMsg
		_ = json.Unmarshal(data, &errMsg)
		switch errMsg.Code {
		case "pending_approval":
			return nil, errPendingApproval
		case "proto_unsupported":
			return nil, fmt.Errorf("hub rejected protocol v%d — upgrade the agent image: %s",
				protocol.Version, errMsg.Msg)
		default:
			return nil, fmt.Errorf("hub error %s: %s", errMsg.Code, errMsg.Msg)
		}
	default:
		return nil, fmt.Errorf("unexpected first message %q", msgType)
	}
}

func (c *Client) handleMessage(data []byte) error {
	msgType, err := protocol.MessageType(data)
	if err != nil {
		return nil // tolerate junk
	}
	switch msgType {
	case "ack":
		var ack protocol.Ack
		if json.Unmarshal(data, &ack) == nil {
			c.ring.AckUpTo(ack.UptoSeq)
		}
	case "config":
		var update protocol.ConfigUpdate
		if json.Unmarshal(data, &update) == nil {
			if update.Config.HeartbeatIntervalS > 0 {
				c.heartbeatInterval.Store(int64(update.Config.HeartbeatIntervalS))
			}
			if c.OnConfig != nil {
				c.OnConfig(update.Config)
			}
		}
	case "bye":
		return errors.New("hub said bye")
	case "error":
		var errMsg protocol.ErrorMsg
		_ = json.Unmarshal(data, &errMsg)
		return fmt.Errorf("hub error %s: %s", errMsg.Code, errMsg.Msg)
	case "speedtest":
		var req struct {
			ID int64 `json:"id"`
		}
		if json.Unmarshal(data, &req) == nil && c.OnSpeedtest != nil {
			go c.OnSpeedtest(req.ID)
		}
	case "action":
		var action protocol.Action
		if json.Unmarshal(data, &action) == nil && c.OnAction != nil {
			c.OnAction(action)
		}
	case "action_cancel":
		var cancel protocol.ActionCancel
		if json.Unmarshal(data, &cancel) == nil && c.OnActionCancel != nil {
			c.OnActionCancel(cancel.ID)
		}
	case "action_input":
		var input protocol.ActionInput
		if json.Unmarshal(data, &input) == nil && c.OnActionInput != nil {
			c.OnActionInput(input)
		}
	case "resync":
		// Full-snapshot messages (containers, smart) arrive in later phases.
	}
	return nil
}

func (c *Client) writeJSON(ctx context.Context, conn *websocket.Conn, v any) error {
	data, err := json.Marshal(v)
	if err != nil {
		return err
	}
	writeCtx, cancel := context.WithTimeout(ctx, 10*time.Second)
	defer cancel()
	return conn.Write(writeCtx, websocket.MessageText, data)
}
