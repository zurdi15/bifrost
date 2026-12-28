package config

import (
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"strings"
)

// Running as a Home Assistant app (haos/config.yaml). The Supervisor allows no
// environment set by the user nor a mount of the host's root: the settings come
// from the app's options file, and the host is reached through PID 1.

const appOptionsPath = "/data/options.json"

// appOptions maps each option of haos/config.yaml to its env var.
var appOptions = map[string]string{
	"hub_url":      "BIFROST_AGENT_HUB_URL",
	"enroll_token": "BIFROST_AGENT_ENROLL_TOKEN",
	"node_name":    "BIFROST_AGENT_NODE_NAME",
	"ui_url":       "BIFROST_AGENT_UI_URL",
	"control":      "BIFROST_AGENT_CONTROL",
}

// applyAppOptions turns the saved options into the env vars the rest of the
// agent reads. An option left empty changes nothing.
func applyAppOptions(path string) error {
	raw, err := os.ReadFile(path)
	if err != nil {
		return fmt.Errorf("reading the app options: %w", err)
	}
	var options map[string]any
	if err := json.Unmarshal(raw, &options); err != nil {
		// Never the content: it carries the enroll token.
		return fmt.Errorf("%s is not valid JSON", path)
	}
	for option, env := range appOptions {
		value, ok := options[option]
		if !ok || value == nil {
			continue
		}
		if text := strings.TrimSpace(fmt.Sprint(value)); text != "" {
			if err := os.Setenv(env, text); err != nil {
				return err
			}
		}
	}
	return nil
}

// checkHostVisible refuses to start with protection mode on. The container
// would then report itself as the host, under an identity that changes on
// every start: one more node in the hub each time.
func checkHostVisible(hostRoot string) error {
	raw, err := os.ReadFile(filepath.Join(hostRoot, "etc/machine-id"))
	if err == nil && strings.TrimSpace(string(raw)) != "" {
		return nil
	}
	return errors.New("the host is not visible: turn off \"Protection mode\" " +
		"in the Info tab of the Bifrost Agent app and start it again")
}
