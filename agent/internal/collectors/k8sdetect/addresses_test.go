package k8sdetect

import (
	"reflect"
	"strings"
	"testing"
)

const fibTrie = `Main:
  +-- 0.0.0.0/0 3 0 5
     |-- 0.0.0.0
        /0 universe UNICAST
     +-- 100.96.211.81/32 1 0 0
        |-- 100.96.211.81
           /32 host LOCAL
     +-- 127.0.0.0/8 2 0 2
        +-- 127.0.0.0/31 1 0 0
           |-- 127.0.0.0
              /32 link BROADCAST
              /8 host LOCAL
           |-- 127.0.0.1
              /32 host LOCAL
        |-- 127.255.255.255
           /32 link BROADCAST
     +-- 169.254.0.0/16 1 0 0
        |-- 169.254.10.7
           /32 host LOCAL
     +-- 172.17.0.0/16 2 0 2
        |-- 172.17.0.0
           /32 link BROADCAST
           /16 link UNICAST
        |-- 172.17.0.1
           /32 host LOCAL
     +-- 192.168.1.0/24 2 0 2
        |-- 192.168.1.0
           /32 link BROADCAST
           /24 link UNICAST
        |-- 192.168.1.152
           /32 host LOCAL
        |-- 192.168.1.255
           /32 link BROADCAST
Local:
  +-- 0.0.0.0/0 3 0 5
     |-- 100.96.211.81
        /32 host LOCAL
     |-- 192.168.1.152
        /32 host LOCAL
`

func TestParseFibTrieListsHostAddressesOnce(t *testing.T) {
	got := parseFibTrie(strings.NewReader(fibTrie))
	// Kernel order, loopback and link-local dropped, Local table duplicates
	// collapsed; the docker bridge stays (the hub probes candidates).
	want := []string{"100.96.211.81", "172.17.0.1", "192.168.1.152"}
	if !reflect.DeepEqual(got, want) {
		t.Fatalf("parseFibTrie = %v, want %v", got, want)
	}
}

func TestHostAddressesMissingProcIsNil(t *testing.T) {
	if got := hostAddresses(t.TempDir()); got != nil {
		t.Fatalf("want nil without a fib_trie, got %v", got)
	}
}
