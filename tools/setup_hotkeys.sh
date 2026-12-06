#!/usr/bin/env bash
set -euo pipefail

if ! command -v gsettings >/dev/null 2>&1; then
  echo "[deskai] gsettings not found; skipping GNOME hotkey registration."
  exit 0
fi

python3 - <<'PY'
import os
import re
import subprocess

SCHEMA = "org.gnome.settings-daemon.plugins.media-keys"
KEY = "custom-keybindings"
ITEM_SCHEMA = f"{SCHEMA}.custom-keybinding"
BASE_PATH = "/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings"
DESKAI_BIN = os.path.expanduser("~/.local/bin/deskai")

raw = subprocess.check_output(["gsettings", "get", SCHEMA, KEY], text=True).strip()
existing = re.findall(r"'([^']+)'", raw)

entries = [
    (
        f"{BASE_PATH}/deskai-popup/",
        "DeskAI Lookup Selection",
        f"{DESKAI_BIN} popup",
        "<Alt>d",
    ),
    (
        f"{BASE_PATH}/deskai-snip/",
        "DeskAI Snip Region",
        f"{DESKAI_BIN} snip",
        "<Control>t",
    ),
    (
        f"{BASE_PATH}/deskai-toggle/",
        "DeskAI Toggle On/Off",
        f"{DESKAI_BIN} toggle",
        "<Alt><Shift>e",
    ),
]

updated = list(existing)
for path, name, command, binding in entries:
    if path not in updated:
        updated.append(path)
    target = f"{ITEM_SCHEMA}:{path}"
    subprocess.check_call(["gsettings", "set", target, "name", name])
    subprocess.check_call(["gsettings", "set", target, "command", command])
    subprocess.check_call(["gsettings", "set", target, "binding", binding])

gvariant = "[" + ", ".join(f"'{p}'" for p in updated) + "]"
subprocess.check_call(["gsettings", "set", SCHEMA, KEY, gvariant])
print("[deskai] Registered GNOME hotkeys: Alt+D (popup), Ctrl+T (snip), Alt+Shift+E (toggle)")
PY

