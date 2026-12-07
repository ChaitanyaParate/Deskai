#!/usr/bin/env bash
set -e

INSTALL_DIR="$HOME/.local/share/deskai"
SYSTEMD_USER_DIR="$HOME/.config/systemd/user"

echo "[deskai] Installing to $INSTALL_DIR"

mkdir -p "$INSTALL_DIR"
rsync -a --delete \
  --exclude='.git' \
  --exclude='venv' \
  --exclude='all-MiniLM-L6-v2' \
  --exclude='confi.txt' \
  --exclude='llm_providers.csv' \
  . "$INSTALL_DIR"

if [ ! -f "$INSTALL_DIR/llm_providers.csv" ] && [ -f "llm_providers.csv" ]; then
  cp llm_providers.csv "$INSTALL_DIR/llm_providers.csv"
fi
rm -rf "$INSTALL_DIR/.git"

cd "$INSTALL_DIR"

if command -v apt-get >/dev/null 2>&1; then
    echo "[deskai] Installing system dependencies..."
    sudo apt-get update
    sudo apt-get install -y git-lfs tesseract-ocr xsel python3-pyqt5 python3-venv libnotify-bin curl
else
    echo "[deskai] apt-get not found; ensure git-lfs, tesseract-ocr, xsel, python3-pyqt5, python3-venv, libnotify-bin, and curl are installed."
fi
git lfs install
if [ ! -d "all-MiniLM-L6-v2" ]; then
    git clone --depth 1 https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2
    rm -rf all-MiniLM-L6-v2/.git
else
    echo "[deskai] Model directory already exists, skipping clone."
fi

export HF_HUB_OFFLINE=1
export TRANSFORMERS_OFFLINE=1

if [ ! -d "venv" ] || [ ! -f "venv/bin/pip" ]; then
    echo "[deskai] Creating virtual environment..."
    rm -rf venv
    python3 -m venv venv
else
    echo "[deskai] Venv already exists, skipping."
fi

echo "[deskai] Installing dependencies..."
"$INSTALL_DIR/venv/bin/pip" install --upgrade pip
"$INSTALL_DIR/venv/bin/pip" install --index-url https://download.pytorch.org/whl/cpu torch
"$INSTALL_DIR/venv/bin/pip" install -r requirements.txt

echo "[deskai] Configuring API keys..."

read -p "Enter Google Gemini Key (optional, press Enter to skip): " GENAI_KEY
read -p "Enter OpenAI Key (optional, press Enter to skip): " OPENAI_KEY

"$INSTALL_DIR/venv/bin/python3" -c "
import csv, sys

genai_key = sys.argv[1]
openai_key = sys.argv[2]
path = 'llm_providers.csv'

with open(path) as f:
    rows = list(csv.DictReader(f))

for row in rows:
    if row['Agent'] == 'genai' and genai_key:
        row['Key'] = genai_key
    if row['Agent'] == 'openai' and openai_key:
        row['Key'] = openai_key

with open(path, 'w', newline='') as f:
    writer = csv.DictWriter(f, fieldnames=['Agent', 'Key'])
    writer.writeheader()
    writer.writerows(rows)
" "$GENAI_KEY" "$OPENAI_KEY"

echo "[deskai] Configuration complete."
# ------------------------------

echo "[deskai] Checking for Ollama..."

if ! command -v ollama >/dev/null 2>&1; then
    echo "[deskai] Ollama not found. Installing..."

    OS="$(uname -s)"
    if [ "$OS" != "Linux" ]; then
        echo "[deskai] Unsupported OS: $OS"
        exit 1
    fi

    curl -fsSL https://ollama.com/install.sh | sh
fi

echo "[deskai] Ensuring Ollama server is running..."

if ! pgrep -f "ollama serve" >/dev/null; then
    nohup ollama serve >/tmp/ollama.log 2>&1 &
fi

echo "[deskai] Waiting for Ollama API..."

for i in {1..30}; do
    if curl -sf http://localhost:11434/api/tags >/dev/null; then
        echo "[deskai] Ollama is ready"
        break
    fi
    sleep 1
done

if ! curl -sf http://localhost:11434/api/tags >/dev/null; then
    echo "[deskai] Ollama failed to start"
    exit 1
fi

echo "[deskai] Installing Ollama model..."
ollama pull qwen2.5:3b

echo "[deskai] Installing systemd user services..."
mkdir -p "$SYSTEMD_USER_DIR"

sed "s|{{DESKAI_PATH}}|$INSTALL_DIR|g" deskai.service \
  > "$SYSTEMD_USER_DIR/deskai.service"

sed "s|{{DESKAI_PATH}}|$INSTALL_DIR|g" deskai-overlay.service \
  > "$SYSTEMD_USER_DIR/deskai-overlay.service"

sed "s|{{DESKAI_PATH}}|$INSTALL_DIR|g" ollama.service \
  > "$SYSTEMD_USER_DIR/ollama.service"

echo "[deskai] Installing CLI wrapper..."
mkdir -p "$HOME/.local/bin"
install -m 755 deskai.sh "$HOME/.local/bin/deskai"

if ! echo "$PATH" | grep -q "$HOME/.local/bin"; then
  echo 'export PATH="$HOME/.local/bin:$PATH"' >> "$HOME/.bashrc"
fi

systemctl --user daemon-reload
systemctl --user enable deskai.service deskai-overlay.service
systemctl --user restart deskai.service deskai-overlay.service

if command -v gsettings >/dev/null 2>&1 && [ -x tools/setup_hotkeys.sh ]; then
  bash tools/setup_hotkeys.sh || true
fi

sleep 6

echo "[deskai] Installation complete."
echo "[deskai] Logs: journalctl --user -u deskai -f"
