package config

import (
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func writeFile(t *testing.T, path, content string) {
	t.Helper()
	if err := os.MkdirAll(filepath.Dir(path), 0o755); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(path, []byte(content), 0o644); err != nil {
		t.Fatal(err)
	}
}

func TestAppOptionsBecomeEnv(t *testing.T) {
	for _, env := range appOptions {
		t.Setenv(env, "")
	}
	t.Setenv("BIFROST_AGENT_UI_URL", "http://kept")
	path := filepath.Join(t.TempDir(), "options.json")
	writeFile(t, path, `{"hub_url": " https://hub.example ", "enroll_token": "tok", "ui_url": "", "node_name": null, "control": true}`)
	if err := applyAppOptions(path); err != nil {
		t.Fatal(err)
	}
	want := map[string]string{
		"BIFROST_AGENT_HUB_URL":      "https://hub.example",
		"BIFROST_AGENT_ENROLL_TOKEN": "tok",
		"BIFROST_AGENT_NODE_NAME":    "",
		"BIFROST_AGENT_UI_URL":       "http://kept",
		"BIFROST_AGENT_CONTROL":      "true",
	}
	for env, value := range want {
		if got := os.Getenv(env); got != value {
			t.Errorf("%s = %q, want %q", env, got, value)
		}
	}
}

func TestBrokenAppOptionsDoNotLeakTheToken(t *testing.T) {
	path := filepath.Join(t.TempDir(), "options.json")
	writeFile(t, path, `{"enroll_token": "s3cret"`)
	err := applyAppOptions(path)
	if err == nil || strings.Contains(err.Error(), "s3cret") {
		t.Fatalf("want an error without the content, got %v", err)
	}
}

func TestHostMustBeVisible(t *testing.T) {
	root := t.TempDir()
	if err := checkHostVisible(root); err == nil || !strings.Contains(err.Error(), "Protection mode") {
		t.Fatalf("a protected container must be told how to fix it, got %v", err)
	}
	writeFile(t, filepath.Join(root, "etc/machine-id"), "0123456789abcdef\n")
	if err := checkHostVisible(root); err != nil {
		t.Fatal(err)
	}
}

// The options the app shows and the ones the agent reads live in two files.
func TestAppConfigMatchesTheAgent(t *testing.T) {
	raw, err := os.ReadFile("../../../haos/config.yaml")
	if err != nil {
		t.Skip("haos/config.yaml is not in this build context")
	}
	_, schema, found := strings.Cut(string(raw), "\nschema:\n")
	if !found {
		t.Fatal("haos/config.yaml has no schema")
	}
	got := map[string]bool{}
	for _, line := range strings.Split(schema, "\n") {
		if !strings.HasPrefix(line, "  ") {
			break
		}
		name, _, _ := strings.Cut(strings.TrimSpace(line), ":")
		got[name] = true
	}
	for option := range appOptions {
		if !got[option] {
			t.Errorf("option %q is not in the app's schema", option)
		}
		delete(got, option)
	}
	for option := range got {
		t.Errorf("the app offers %q and the agent ignores it", option)
	}
}
