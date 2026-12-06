#!/usr/bin/env bash

DESKAI_DIR="$HOME/.local/share/deskai"
OVERLAY_SOCK="$DESKAI_DIR/overlay.sock"

notify() {
  if command -v notify-send >/dev/null 2>&1; then
    notify-send -a "DeskAI" "DeskAI" "$1" >/dev/null 2>&1 || true
  fi
}

unload_ollama_models() {
  if ! command -v ollama >/dev/null 2>&1; then
    return 0
  fi
  local models
  models=$(/usr/bin/python3 - <<'PY' 2>/dev/null || true
import json, urllib.request
try:
    with urllib.request.urlopen("http://127.0.0.1:11434/api/ps", timeout=2) as r:
        data = json.load(r)
    for m in data.get("models", []):
        name = (m.get("name") or m.get("model") or "").strip()
        if name:
            print(name)
except Exception:
    pass
PY
)
  for model in $models; do
    ollama stop "$model" >/dev/null 2>&1 || true
  done
}

deskai_off() {
  systemctl --user stop deskai.service deskai-overlay.service >/dev/null 2>&1 || true
  unload_ollama_models
  rm -f "$OVERLAY_SOCK"
  echo "[deskai] Deactivated (CPU, RAM, and GPU VRAM freed)"
  notify "Deactivated — CPU, RAM & GPU VRAM freed"
}

deskai_on() {
  systemctl --user start deskai.service deskai-overlay.service
  echo "[deskai] Activated (services starting)"
  notify "Activated — DeskAI is starting"
}

case "${1:-}" in
  popup)
    exec /usr/bin/python3 "$DESKAI_DIR/overlay/app.py" --popup
    ;;
  snip)
    exec /usr/bin/python3 "$DESKAI_DIR/overlay/app.py" --snip
    ;;
  overlay)
    exec /usr/bin/python3 "$DESKAI_DIR/overlay/app.py" --daemon
    ;;
  off|stop)
    deskai_off
    ;;
  on|start)
    deskai_on
    ;;
  toggle)
    if systemctl --user is-active --quiet deskai.service || systemctl --user is-active --quiet deskai-overlay.service; then
      deskai_off
    else
      deskai_on
    fi
    ;;
  *)
    exec "$DESKAI_DIR/venv/bin/python" "$DESKAI_DIR/client.py" "$@"
    ;;
esac
