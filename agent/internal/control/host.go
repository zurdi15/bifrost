package control

import (
	"context"
	"errors"
	"fmt"
	"log/slog"
	"os/exec"
	"strings"
	"time"

	"github.com/zurdi15/bifrost/agent/internal/protocol"
)

// hostCommandTimeout bounds the reboot/poweroff invocation itself, not the
// host's shutdown.
const hostCommandTimeout = 20 * time.Second

// nsenterArgs enters PID 1's namespaces so the command runs as the host
// would run it: needs pid: host and privileged.
var nsenterArgs = []string{"-t", "1", "-m", "-u", "-i", "-n", "-p", "--"}

// runCommand executes a host command; tests replace it to assert the argv
// without rebooting the test machine.
var runCommand = func(ctx context.Context, name string, args ...string) ([]byte, error) {
	return exec.CommandContext(ctx, name, args...).CombinedOutput()
}

func isHostKind(kind string) bool {
	return kind == "host.reboot" || kind == "host.shutdown"
}

// hostCommands are the systemctl verb and the legacy binary for each kind.
var hostCommands = map[string][2]string{
	"host.reboot":   {"reboot", "/sbin/reboot"},
	"host.shutdown": {"poweroff", "/sbin/poweroff"},
}

// runHost reboots or powers off the host. The result goes out BEFORE the
// command runs: the socket dies with the host, so an answer sent afterwards
// would never arrive. Failures to even start the command are only logged.
func (h *Handler) runHost(ctx context.Context, action protocol.Action) {
	if !h.HostControl {
		h.result(action.ID, false, nil, errors.New(
			"host control is not enabled on this agent (BIFROST_AGENT_HOST_CONTROL)"))
		return
	}
	verbs := hostCommands[action.Kind]
	primary := append(append([]string{}, nsenterArgs...), "systemctl", verbs[0])
	fallback := append(append([]string{}, nsenterArgs...), verbs[1])
	h.result(action.ID, true, map[string]any{"command": "nsenter " + strings.Join(primary, " ")}, nil)

	cctx, cancel := context.WithTimeout(ctx, hostCommandTimeout)
	defer cancel()
	slog.Info("host action", "kind", action.Kind, "command", "nsenter "+strings.Join(primary, " "))
	out, err := runCommand(cctx, "nsenter", primary...)
	if err == nil {
		return
	}
	text := string(out)
	if !strings.Contains(text, "No such file") && !strings.Contains(text, "not found") {
		slog.Error("host action failed", "kind", action.Kind, "err", err, "output", strings.TrimSpace(text))
		return
	}
	// No systemd on the host: the classic binaries.
	slog.Info("host action fallback", "kind", action.Kind, "command", "nsenter "+strings.Join(fallback, " "))
	if out, err := runCommand(cctx, "nsenter", fallback...); err != nil {
		slog.Error("host action failed", "kind", action.Kind, "err", err,
			"output", strings.TrimSpace(fmt.Sprintf("%s", out)))
	}
}
