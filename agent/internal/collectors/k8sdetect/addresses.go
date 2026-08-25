package k8sdetect

import (
	"bufio"
	"io"
	"net"
	"os"
	"regexp"
	"strings"
)

var fibLeaf = regexp.MustCompile(`^\s*[|+]--\s+(\d+\.\d+\.\d+\.\d+)\s*$`)

// hostAddresses lists the host's own IPv4 addresses in kernel order, read
// from the FIB of the host network namespace: PID 1's /proc/net under
// HOST_PROC. The agent's own /proc/net only knows its container bridge, and
// net.Interfaces() answers for the same namespace. Loopback and link-local
// are dropped; docker bridges are kept — the hub probes every candidate and
// simply skips the ones it cannot reach.
func hostAddresses(hostProc string) []string {
	if hostProc == "" {
		hostProc = "/proc"
	}
	f, err := os.Open(hostProc + "/1/net/fib_trie")
	if err != nil {
		return nil
	}
	defer f.Close()
	return parseFibTrie(f)
}

// parseFibTrie extracts the "/32 host LOCAL" leaves — the addresses assigned
// to this host — from the kernel's fib_trie dump, deduplicated (the Main and
// Local tables repeat them) and in the order they appear.
func parseFibTrie(r io.Reader) []string {
	var out []string
	seen := map[string]bool{}
	last := ""
	scanner := bufio.NewScanner(r)
	for scanner.Scan() {
		line := scanner.Text()
		if m := fibLeaf.FindStringSubmatch(line); m != nil {
			last = m[1]
			continue
		}
		if last == "" || !strings.Contains(line, "/32 host LOCAL") {
			continue
		}
		ip := net.ParseIP(last)
		if ip == nil || ip.IsLoopback() || ip.IsLinkLocalUnicast() || seen[last] {
			continue
		}
		seen[last] = true
		out = append(out, last)
	}
	return out
}
