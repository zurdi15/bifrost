// Package fs snapshots host filesystem usage. Each statfs runs with a
// timeout so a hung NFS mount marks itself stale instead of blocking the
// collection loop forever.
package fs

import (
	"context"
	"os"
	"slices"
	"sort"
	"strings"
	"time"

	"github.com/shirou/gopsutil/v4/disk"

	"github.com/zurdi15/bifrost/agent/internal/protocol"
)

const statfsTimeout = 5 * time.Second

// Pseudo/ephemeral filesystems that never matter on a dashboard.
var skipFstypes = map[string]bool{
	"proc": true, "sysfs": true, "devtmpfs": true, "devpts": true, "tmpfs": true,
	"cgroup": true, "cgroup2": true, "overlay": true, "squashfs": true, "erofs": true, "ramfs": true,
	"autofs": true, "mqueue": true, "hugetlbfs": true, "debugfs": true, "tracefs": true,
	"securityfs": true, "pstore": true, "bpf": true, "configfs": true, "fusectl": true,
	"binfmt_misc": true, "nsfs": true, "efivarfs": true, "fuse.portal": true,
}

var skipPrefixes = []string{
	"/var/lib/docker/", "/var/lib/kubelet/", "/run/", "/snap/", "/boot/efi",
}

func relevantMount(mountpoint, fstype string) bool {
	if skipFstypes[fstype] {
		return false
	}
	for _, prefix := range skipPrefixes {
		if strings.HasPrefix(mountpoint, prefix) {
			return false
		}
	}
	return true
}

// singleRow keeps one mount per device: the whole filesystem when it is
// mounted, otherwise the bind with the shortest path. btrfs is left alone,
// its subvolumes look like binds and are not.
func singleRow(partitions []disk.PartitionStat) []disk.PartitionStat {
	best := map[string]disk.PartitionStat{}
	out := make([]disk.PartitionStat, 0, len(partitions))
	for _, p := range partitions {
		if p.Fstype == "btrfs" {
			out = append(out, p)
			continue
		}
		current, seen := best[p.Device]
		if !seen || better(p, current) {
			best[p.Device] = p
		}
	}
	for _, p := range best {
		out = append(out, p)
	}
	return out
}

func better(a, b disk.PartitionStat) bool {
	if aBind, bBind := slices.Contains(a.Opts, "bind"), slices.Contains(b.Opts, "bind"); aBind != bBind {
		return bBind
	}
	return len(a.Mountpoint) < len(b.Mountpoint)
}

type Collector struct {
	hostRoot string
	// SingleRow reports each device once. An appliance OS (HAOS) binds a
	// partition all over its tree, and every bind would be one more "disk".
	SingleRow bool
}

func New() *Collector {
	return &Collector{hostRoot: os.Getenv("HOST_ROOT")}
}

// Collect returns the current mount snapshot. NFS/network mounts that do not
// answer statfs within the timeout are reported with stale=true.
func (c *Collector) Collect(ctx context.Context) []protocol.FsMountInfo {
	partitions, err := disk.PartitionsWithContext(ctx, false)
	if err != nil {
		return nil
	}
	seen := map[string]bool{}
	relevant := make([]disk.PartitionStat, 0, len(partitions))
	for _, p := range partitions {
		// zram is compressed memory dressed as a disk.
		if !relevantMount(p.Mountpoint, p.Fstype) || seen[p.Mountpoint] || strings.HasPrefix(p.Device, "/dev/zram") {
			continue
		}
		seen[p.Mountpoint] = true
		relevant = append(relevant, p)
	}
	if c.SingleRow {
		relevant = singleRow(relevant)
	}
	out := make([]protocol.FsMountInfo, 0, len(relevant))
	for _, p := range relevant {
		info := protocol.FsMountInfo{
			Mountpoint: p.Mountpoint,
			Device:     p.Device,
			Fstype:     p.Fstype,
		}
		// The host's mounts live under HOST_ROOT from our namespace.
		statPath := c.hostRoot + p.Mountpoint
		if usage, ok := usageWithTimeout(ctx, statPath); ok {
			info.TotalBytes = int64(usage.Total)
			info.UsedBytes = int64(usage.Used)
		} else {
			info.Stale = true
		}
		out = append(out, info)
	}
	sort.Slice(out, func(i, j int) bool { return out[i].Mountpoint < out[j].Mountpoint })
	return out
}

func usageWithTimeout(ctx context.Context, path string) (*disk.UsageStat, bool) {
	type result struct {
		usage *disk.UsageStat
		err   error
	}
	ch := make(chan result, 1)
	go func() {
		usage, err := disk.Usage(path)
		ch <- result{usage, err}
	}()
	select {
	case r := <-ch:
		return r.usage, r.err == nil && r.usage != nil && r.usage.Total > 0
	case <-time.After(statfsTimeout):
		return nil, false // hung mount: the goroutine leaks until statfs returns
	case <-ctx.Done():
		return nil, false
	}
}
