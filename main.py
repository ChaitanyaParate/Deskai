import socket
import os
import threading
import sys

import subprocess
import time

from daemon.loop import run_daemon
from daemon.http_bridge import run_http_bridge
from state import shared_data
from intent.router.router import route_intent
from intent.executor.executor import execute_intent

from daemon.internet_check import check_internet

SOCKET_PATH = os.path.expanduser("~/.local/share/deskai/deskai.sock")
os.environ["HF_HUB_OFFLINE"] = "1"
os.environ["TRANSFORMERS_OFFLINE"] = "1"

def socket_server():
    socket_dir = os.path.dirname(SOCKET_PATH)
    os.makedirs(socket_dir, exist_ok=True)

    if os.path.exists(SOCKET_PATH):
        os.remove(SOCKET_PATH)

    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(SOCKET_PATH)
    server.listen(5)

    print("[deskai] socket server running", flush=True)


    while True:
        try:
            conn, _ = server.accept()
            try:
                command = conn.recv(1024).decode().strip()
                if not command:
                    continue

                if command == "exit":
                    conn.sendall(b"shutting down\n")
                    os._exit(0)

                elif command == "read":
                    with shared_data.lock:
                        value = shared_data.value
                        context = shared_data.context.label if shared_data.context else None
                        window_title = shared_data.window_title
                    conn.sendall(
                        f"value={value}, context={context}, window={window_title}\n".encode()
                    )

                else:
                    parts = command.split(maxsplit=1)
                    if parts[0] == "stream":
                        if len(parts) < 2 or not parts[1].strip():
                            conn.sendall(b"[deskai] Missing task\n")
                            continue

                        task = parts[1].strip()
                        with shared_data.lock:
                            raw_text = shared_data.text
                            ctx = shared_data.context
                            intent = route_intent(task, ctx)
                            text = [raw_text, ctx]

                        if not raw_text:
                            conn.sendall(b"No text available\n")
                            continue
                        if intent == "Noop":
                            conn.sendall(b"\n[deskai] Incorrect Command\n")
                            continue
                        try:
                            conn.sendall(b"[deskai] streaming started\n")
                            for chunk in execute_intent(intent, {"text": text}):
                                conn.sendall(chunk.encode())

                            conn.sendall(b"\n[deskai] streaming complete\n")
                        except BrokenPipeError:
                            print("[deskai] client disconnected, stopping stream")
            finally:
                try:
                    conn.close()
                except OSError:
                    pass
        except KeyboardInterrupt:
            print("[deskai] Exit")
            sys.exit(1)
            
def start_ollama():
    log = open("/tmp/ollama.log", "ab", buffering=0)

    subprocess.Popen(
        ["ollama", "serve"],
        stdout=log,
        stderr=log,
        stdin=subprocess.DEVNULL,
        start_new_session=True
    )

def ollama_running():
    return subprocess.run(
        ["pgrep", "-f", "ollama serve"],
        stdout=subprocess.DEVNULL
    ).returncode == 0

def main():
    
    threading.Thread(target=run_daemon, daemon=True).start()
    time.sleep(1)

    threading.Thread(target=check_internet, daemon=True).start()
    time.sleep(1)

    if not ollama_running():
        start_ollama()

    threading.Thread(target=run_http_bridge, daemon=True).start()
    
    socket_server()






if __name__ == "__main__":
    main()
