// Package gitclone reads what a Git working copy on the host says about
// itself — remote, branch, HEAD — by parsing .git files directly. The agent
// has no git binary and the host rootfs is mounted read-only; this is enough
// for the hub to map a compose project to its file in the GitOps repo.
package gitclone

import (
	"bufio"
	"os"
	"path/filepath"
	"strings"
	"sync"
	"time"
)

// Info describes the clone enclosing a directory.
type Info struct {
	Remote  string // url of the "origin" remote, "" when there is none
	RelPath string // the directory relative to the clone root ("" at the root)
	Head    string // commit HEAD points at
	Branch  string // checked-out branch, "" when detached
}

// CacheTTL bounds how long a working directory's answer is reused; the
// container reconcile asks every minute for every compose project.
var CacheTTL = 60 * time.Second

type entry struct {
	info *Info
	ok   bool
	at   time.Time
}

var (
	mu    sync.Mutex
	cache = map[string]entry{}
)

// Reset drops the cache (tests).
func Reset() {
	mu.Lock()
	defer mu.Unlock()
	cache = map[string]entry{}
}

// Inspect finds the clone that contains workingDir (a host path, resolved
// under hostRoot) by walking up to the first directory holding a .git
// directory. A .git *file* — a linked worktree — counts as not a clone: its
// metadata lives elsewhere and the deploy helper could not pull it anyway.
func Inspect(hostRoot, workingDir string) (*Info, bool) {
	mu.Lock()
	if e, hit := cache[workingDir]; hit && time.Since(e.at) < CacheTTL {
		mu.Unlock()
		return e.info, e.ok
	}
	mu.Unlock()

	info, ok := inspect(hostRoot, workingDir)

	mu.Lock()
	cache[workingDir] = entry{info: info, ok: ok, at: time.Now()}
	mu.Unlock()
	return info, ok
}

func inspect(hostRoot, workingDir string) (*Info, bool) {
	root := filepath.Clean(hostRoot)
	if hostRoot == "" {
		root = string(filepath.Separator)
	}
	dir := filepath.Join(root, workingDir)
	for {
		gitPath := filepath.Join(dir, ".git")
		if st, err := os.Stat(gitPath); err == nil {
			if !st.IsDir() {
				return nil, false
			}
			full := filepath.Join(root, workingDir)
			rel, err := filepath.Rel(dir, full)
			if err != nil {
				return nil, false
			}
			if rel == "." {
				rel = ""
			}
			info := &Info{RelPath: filepath.ToSlash(rel), Remote: originURL(gitPath)}
			info.Branch, info.Head = head(gitPath)
			return info, true
		}
		if dir == root || dir == string(filepath.Separator) {
			return nil, false
		}
		parent := filepath.Dir(dir)
		if parent == dir {
			return nil, false
		}
		dir = parent
	}
}

// originURL reads url of [remote "origin"] from .git/config.
func originURL(gitDir string) string {
	file, err := os.Open(filepath.Join(gitDir, "config"))
	if err != nil {
		return ""
	}
	defer file.Close()
	inOrigin := false
	scanner := bufio.NewScanner(file)
	for scanner.Scan() {
		line := strings.TrimSpace(scanner.Text())
		if strings.HasPrefix(line, "[") {
			inOrigin = line == `[remote "origin"]`
			continue
		}
		if !inOrigin {
			continue
		}
		if key, value, found := strings.Cut(line, "="); found && strings.TrimSpace(key) == "url" {
			return strings.TrimSpace(value)
		}
	}
	return ""
}

// head resolves .git/HEAD to (branch, commit): a symbolic ref through the
// loose ref file or packed-refs, a bare sha when detached.
func head(gitDir string) (branch, sha string) {
	raw, err := os.ReadFile(filepath.Join(gitDir, "HEAD"))
	if err != nil {
		return "", ""
	}
	content := strings.TrimSpace(string(raw))
	ref, symbolic := strings.CutPrefix(content, "ref: ")
	if !symbolic {
		return "", content
	}
	branch = strings.TrimPrefix(ref, "refs/heads/")
	if loose, err := os.ReadFile(filepath.Join(gitDir, filepath.FromSlash(ref))); err == nil {
		return branch, strings.TrimSpace(string(loose))
	}
	return branch, packedRef(gitDir, ref)
}

func packedRef(gitDir, ref string) string {
	file, err := os.Open(filepath.Join(gitDir, "packed-refs"))
	if err != nil {
		return ""
	}
	defer file.Close()
	scanner := bufio.NewScanner(file)
	for scanner.Scan() {
		line := scanner.Text()
		if strings.HasPrefix(line, "#") || strings.HasPrefix(line, "^") {
			continue
		}
		sha, name, found := strings.Cut(line, " ")
		if found && name == ref {
			return sha
		}
	}
	return ""
}
