package dockermon

import (
	"bufio"
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net"
	"net/http"
	"net/url"
	"strconv"
	"sync"
	"time"
)

// ExecSession is an interactive exec inside a container: a hijacked
// connection to the daemon carrying the process's stdin and output. Reads
// go through Run, writes through Write; Close ends the session.
type ExecSession struct {
	client *Client
	id     string
	tty    bool
	conn   net.Conn
	stream io.Reader

	closeOnce sync.Once
}

// dialRaw opens a connection to the daemon for a hijacked request: the unix
// socket normally, TCP when the client was built against an http base
// (tests).
func (c *Client) dialRaw(ctx context.Context) (net.Conn, error) {
	var d net.Dialer
	if c.base == "http://docker" {
		return d.DialContext(ctx, "unix", c.socket)
	}
	parsed, err := url.Parse(c.base)
	if err != nil {
		return nil, err
	}
	return d.DialContext(ctx, "tcp", parsed.Host)
}

// StartExec creates and starts an exec in the container and hands back the
// live session. With tty the output is raw terminal bytes; without it the
// daemon multiplexes stdout/stderr and the session demultiplexes them.
func (c *Client) StartExec(
	ctx context.Context, containerID string, cmd []string, tty bool, cols, rows int,
) (*ExecSession, error) {
	create := map[string]any{
		"AttachStdin":  true,
		"AttachStdout": true,
		"AttachStderr": true,
		"Tty":          tty,
		"Cmd":          cmd,
	}
	if tty && cols > 0 && rows > 0 {
		create["ConsoleSize"] = []int{rows, cols}
	}
	payload, _ := json.Marshal(create)
	req, err := http.NewRequestWithContext(
		ctx, http.MethodPost,
		c.base+"/containers/"+url.PathEscape(containerID)+"/exec", bytes.NewReader(payload),
	)
	if err != nil {
		return nil, err
	}
	req.Header.Set("Content-Type", "application/json")
	resp, err := c.httpc.Do(req)
	if err != nil {
		return nil, err
	}
	var created struct {
		ID string `json:"Id"`
	}
	decodeErr := json.NewDecoder(resp.Body).Decode(&created)
	resp.Body.Close()
	switch {
	case resp.StatusCode == http.StatusNotFound:
		return nil, fmt.Errorf("%w: %s", ErrNotFound, containerID)
	case resp.StatusCode != http.StatusCreated:
		return nil, fmt.Errorf("exec create: HTTP %d", resp.StatusCode)
	case decodeErr != nil || created.ID == "":
		return nil, errors.New("exec create: no id in response")
	}

	conn, err := c.dialRaw(ctx)
	if err != nil {
		return nil, err
	}
	// Hand-written request: the Go client owns the connection after a
	// normal round trip, and we need it raw once the daemon switches
	// protocols.
	body, _ := json.Marshal(map[string]any{"Detach": false, "Tty": tty})
	head := "POST /exec/" + url.PathEscape(created.ID) + "/start HTTP/1.1\r\n" +
		"Host: docker\r\n" +
		"Content-Type: application/json\r\n" +
		"Connection: Upgrade\r\n" +
		"Upgrade: tcp\r\n" +
		"Content-Length: " + strconv.Itoa(len(body)) + "\r\n\r\n"
	if _, err := conn.Write(append([]byte(head), body...)); err != nil {
		conn.Close()
		return nil, fmt.Errorf("exec start: %w", err)
	}
	reader := bufio.NewReader(conn)
	startReq, _ := http.NewRequest(http.MethodPost, "/exec/start", nil)
	response, err := http.ReadResponse(reader, startReq)
	if err != nil {
		conn.Close()
		return nil, fmt.Errorf("exec start: %w", err)
	}
	session := &ExecSession{client: c, id: created.ID, tty: tty, conn: conn}
	switch response.StatusCode {
	case http.StatusSwitchingProtocols:
		// Whatever the reader buffered past the head is already stream.
		session.stream = reader
	case http.StatusOK:
		// Older daemons answer 200 and stream in the body until close.
		session.stream = response.Body
	default:
		text, _ := io.ReadAll(io.LimitReader(response.Body, 4096))
		conn.Close()
		return nil, fmt.Errorf("exec start: HTTP %d: %s", response.StatusCode, bytes.TrimSpace(text))
	}
	return session, nil
}

// ID is the daemon's exec id.
func (s *ExecSession) ID() string { return s.id }

// Run pumps the process's output into out until the stream ends (process
// exit or Close). It returns nil on a clean end.
func (s *ExecSession) Run(out func([]byte)) error {
	var err error
	if s.tty {
		buf := make([]byte, 32*1024)
		for {
			n, readErr := s.stream.Read(buf)
			if n > 0 {
				chunk := make([]byte, n)
				copy(chunk, buf[:n])
				out(chunk)
			}
			if readErr != nil {
				err = readErr
				break
			}
		}
	} else {
		err = demuxFrames(s.stream, out)
	}
	if errors.Is(err, io.EOF) || errors.Is(err, io.ErrUnexpectedEOF) || errors.Is(err, net.ErrClosed) {
		return nil
	}
	return err
}

// Write sends stdin bytes to the process.
func (s *ExecSession) Write(p []byte) (int, error) {
	return s.conn.Write(p)
}

// Resize changes the pseudo-terminal size.
func (s *ExecSession) Resize(ctx context.Context, cols, rows int) error {
	query := url.Values{"h": {strconv.Itoa(rows)}, "w": {strconv.Itoa(cols)}}
	req, err := http.NewRequestWithContext(
		ctx, http.MethodPost, s.client.base+"/exec/"+url.PathEscape(s.id)+"/resize?"+query.Encode(), nil,
	)
	if err != nil {
		return err
	}
	resp, err := s.client.httpc.Do(req)
	if err != nil {
		return err
	}
	resp.Body.Close()
	if resp.StatusCode != http.StatusOK && resp.StatusCode != http.StatusCreated {
		return fmt.Errorf("exec resize: HTTP %d", resp.StatusCode)
	}
	return nil
}

// Close ends the session; the process gets EOF on stdin and Run returns.
func (s *ExecSession) Close() {
	s.closeOnce.Do(func() { s.conn.Close() })
}

// Wait polls the exec until the process is gone and returns its exit code;
// -1 when it is still running at the deadline.
func (s *ExecSession) Wait(ctx context.Context) (int, error) {
	deadline := time.Now().Add(5 * time.Second)
	for {
		req, err := http.NewRequestWithContext(
			ctx, http.MethodGet, s.client.base+"/exec/"+url.PathEscape(s.id)+"/json", nil,
		)
		if err != nil {
			return -1, err
		}
		resp, err := s.client.httpc.Do(req)
		if err != nil {
			return -1, err
		}
		var state struct {
			Running  bool `json:"Running"`
			ExitCode int  `json:"ExitCode"`
		}
		decodeErr := json.NewDecoder(resp.Body).Decode(&state)
		resp.Body.Close()
		if resp.StatusCode != http.StatusOK || decodeErr != nil {
			return -1, fmt.Errorf("exec inspect: HTTP %d", resp.StatusCode)
		}
		if !state.Running {
			return state.ExitCode, nil
		}
		if time.Now().After(deadline) {
			return -1, nil
		}
		select {
		case <-ctx.Done():
			return -1, ctx.Err()
		case <-time.After(100 * time.Millisecond):
		}
	}
}
