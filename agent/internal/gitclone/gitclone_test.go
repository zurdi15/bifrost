package gitclone

import (
	"os"
	"path/filepath"
	"testing"
)

const config = `[core]
	repositoryformatversion = 0
[remote "origin"]
	url = git@github.com:zurdi15/ginnugagap.git
	fetch = +refs/heads/*:refs/remotes/origin/*
[branch "main"]
	remote = origin
`

func writeFile(t *testing.T, path, content string) {
	t.Helper()
	if err := os.MkdirAll(filepath.Dir(path), 0o755); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(path, []byte(content), 0o644); err != nil {
		t.Fatal(err)
	}
}

// fakeClone lays out <hostRoot>/home/x/repo/.git and returns hostRoot.
func fakeClone(t *testing.T) (hostRoot, gitDir string) {
	t.Helper()
	Reset()
	hostRoot = t.TempDir()
	gitDir = filepath.Join(hostRoot, "home/x/repo/.git")
	writeFile(t, filepath.Join(gitDir, "config"), config)
	return hostRoot, gitDir
}

func TestLooseRefInNestedDir(t *testing.T) {
	hostRoot, gitDir := fakeClone(t)
	writeFile(t, filepath.Join(gitDir, "HEAD"), "ref: refs/heads/main\n")
	writeFile(t, filepath.Join(gitDir, "refs/heads/main"), "bb933a4aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa\n")
	writeFile(t, filepath.Join(hostRoot, "home/x/repo/docker/bifrost/compose.yml"), "")

	info, ok := Inspect(hostRoot, "/home/x/repo/docker/bifrost")
	if !ok {
		t.Fatal("expected a clone")
	}
	want := Info{
		Remote:  "git@github.com:zurdi15/ginnugagap.git",
		RelPath: "docker/bifrost",
		Head:    "bb933a4aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
		Branch:  "main",
	}
	if *info != want {
		t.Fatalf("got %+v, want %+v", *info, want)
	}
	// The clone root itself has an empty relative path.
	if root, ok := Inspect(hostRoot, "/home/x/repo"); !ok || root.RelPath != "" {
		t.Fatalf("root: %+v %v", root, ok)
	}
}

func TestPackedRef(t *testing.T) {
	hostRoot, gitDir := fakeClone(t)
	writeFile(t, filepath.Join(gitDir, "HEAD"), "ref: refs/heads/dev\n")
	writeFile(t, filepath.Join(gitDir, "packed-refs"),
		"# pack-refs with: peeled fully-peeled sorted\n"+
			"1111111111111111111111111111111111111111 refs/heads/main\n"+
			"2222222222222222222222222222222222222222 refs/heads/dev\n"+
			"^3333333333333333333333333333333333333333\n")
	info, ok := Inspect(hostRoot, "/home/x/repo")
	if !ok || info.Branch != "dev" || info.Head != "2222222222222222222222222222222222222222" {
		t.Fatalf("got %+v %v", info, ok)
	}
}

func TestDetachedHead(t *testing.T) {
	hostRoot, gitDir := fakeClone(t)
	writeFile(t, filepath.Join(gitDir, "HEAD"), "4444444444444444444444444444444444444444\n")
	info, ok := Inspect(hostRoot, "/home/x/repo")
	if !ok || info.Branch != "" || info.Head != "4444444444444444444444444444444444444444" {
		t.Fatalf("got %+v %v", info, ok)
	}
}

func TestNotACloneAndWorktreeFile(t *testing.T) {
	Reset()
	hostRoot := t.TempDir()
	writeFile(t, filepath.Join(hostRoot, "srv/stack/compose.yml"), "")
	if _, ok := Inspect(hostRoot, "/srv/stack"); ok {
		t.Fatal("no .git anywhere must not be a clone")
	}
	// A linked worktree keeps a .git *file* pointing elsewhere.
	writeFile(t, filepath.Join(hostRoot, "srv/wt/.git"), "gitdir: /home/x/repo/.git/worktrees/wt\n")
	if _, ok := Inspect(hostRoot, "/srv/wt/sub"); ok {
		t.Fatal("a .git file is not a clone")
	}
}

func TestCacheReusesAnswerWithinTTL(t *testing.T) {
	hostRoot, gitDir := fakeClone(t)
	writeFile(t, filepath.Join(gitDir, "HEAD"), "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa\n")
	first, _ := Inspect(hostRoot, "/home/x/repo")
	writeFile(t, filepath.Join(gitDir, "HEAD"), "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb\n")
	if again, _ := Inspect(hostRoot, "/home/x/repo"); again.Head != first.Head {
		t.Fatal("answer must come from the cache within the TTL")
	}
	Reset()
	if fresh, _ := Inspect(hostRoot, "/home/x/repo"); fresh.Head != "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb" {
		t.Fatalf("after reset: %+v", fresh)
	}
}
