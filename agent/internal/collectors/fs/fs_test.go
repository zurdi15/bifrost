package fs

import (
	"context"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func TestRelevantMount(t *testing.T) {
	cases := []struct {
		mountpoint, fstype string
		want               bool
	}{
		{"/", "ext4", true},
		{"/mnt/nas", "nfs4", true},
		{"/srv/media", "nfs", true},
		{"/data", "btrfs", true},
		{"/proc", "proc", false},
		{"/sys/fs/cgroup", "cgroup2", false},
		{"/tmp", "tmpfs", false},
		{"/var/lib/docker/overlay2/x", "ext4", false},
		{"/run/user/1000", "ext4", false},
		{"/snap/core/123", "squashfs", false},
		{"/", "erofs", false},
	}
	for _, c := range cases {
		if got := relevantMount(c.mountpoint, c.fstype); got != c.want {
			t.Errorf("relevantMount(%q, %q) = %v, want %v", c.mountpoint, c.fstype, got, c.want)
		}
	}
}

func TestCollectSmoke(t *testing.T) {
	// Runs against whatever environment hosts the tests (bare metal or a
	// build container): every reported mount must be plausible and no
	// pseudo-filesystem may leak through the filter.
	mounts := New().Collect(context.Background())
	if len(mounts) == 0 {
		t.Skip("no visible filesystems in this environment")
	}
	for _, m := range mounts {
		if skipFstypes[m.Fstype] {
			t.Errorf("pseudo filesystem leaked: %+v", m)
		}
		if !m.Stale && (m.TotalBytes <= 0 || m.UsedBytes < 0 || m.UsedBytes > m.TotalBytes) {
			t.Errorf("implausible mount: %+v", m)
		}
	}
}

// HAOS: a read-only root, zram for /var and one data partition bound in
// several places. Only the real partitions may come out, once each.
func TestCollectSingleRowOnHAOS(t *testing.T) {
	proc, root := t.TempDir(), t.TempDir()
	mountinfo := strings.Join([]string{
		"20 1 179:3 / / ro,relatime - erofs /dev/mmcblk0p3 ro",
		"21 20 254:1 / /var rw - ext4 /dev/zram1 rw",
		"22 20 179:7 / /mnt/overlay rw - ext4 /dev/mmcblk0p7 rw",
		"23 20 179:7 /etc/dropbear /etc/dropbear rw - ext4 /dev/mmcblk0p7 rw",
		"24 20 179:8 /docker /var/lib/docker rw - ext4 /dev/mmcblk0p8 rw",
		"25 20 179:8 / /mnt/data rw - ext4 /dev/mmcblk0p8 rw",
		"26 20 179:1 / /mnt/boot rw - vfat /dev/mmcblk0p1 rw",
	}, "\n") + "\n"
	write := func(path, content string) {
		t.Helper()
		if err := os.MkdirAll(filepath.Dir(path), 0o755); err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(path, []byte(content), 0o644); err != nil {
			t.Fatal(err)
		}
	}
	write(filepath.Join(proc, "1/mountinfo"), mountinfo)
	write(filepath.Join(proc, "filesystems"), "nodev\tproc\n\text4\n\tvfat\n\terofs\n")
	t.Setenv("HOST_PROC", proc)
	t.Setenv("HOST_ROOT", root)

	list := func(single bool) string {
		c := New()
		c.SingleRow = single
		names := []string{}
		for _, m := range c.Collect(context.Background()) {
			names = append(names, m.Mountpoint)
		}
		return strings.Join(names, " ")
	}
	if got, want := list(true), "/mnt/boot /mnt/data /mnt/overlay"; got != want {
		t.Errorf("single row: got %q, want %q", got, want)
	}
	// Everywhere else binds keep their row: nodes already report them.
	if got, want := list(false), "/etc/dropbear /mnt/boot /mnt/data /mnt/overlay /var/lib/docker"; got != want {
		t.Errorf("default: got %q, want %q", got, want)
	}
}
