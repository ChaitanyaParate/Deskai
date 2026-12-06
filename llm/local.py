import json
import os
import requests
# ------------ LocalLLM Class for prediction -------------------
class LocalLLM:
    def __init__(self, model=None):
        self.model = model or os.environ.get("DESKAI_OLLAMA_MODEL", "qwen2.5:3b")
        self.url = "http://localhost:11434/api/generate"
        print("[deskai] Model Initialized", flush=True)

    def generate_stream(self, prompt: str):
        payload = {
            "model": self.model,
            "prompt": prompt,
            "stream": True,
            "keep_alive": os.environ.get("DESKAI_OLLAMA_KEEP_ALIVE", "30m"),
            "options": {
                "num_ctx": int(os.environ.get("DESKAI_OLLAMA_NUM_CTX", "2048")),
            },
        }

        with requests.post(self.url, json=payload, stream=True, timeout=1000) as r:
            
            r.raise_for_status()
            for line in r.iter_lines():
                if not line:
                    continue
                data = json.loads(line.decode())
                if "response" in data:
                    yield data["response"]
                if data.get("done"):
                    break

