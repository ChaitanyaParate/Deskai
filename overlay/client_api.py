import json
import os
import threading
from typing import Any, Callable, Dict, Iterator, List, Optional
import urllib.error
import urllib.request

DEFAULT_BRIDGE_URL = os.environ.get("DESKAI_BRIDGE_URL", "http://127.0.0.1:8765")


def check_health(base_url: str = DEFAULT_BRIDGE_URL, timeout: float = 1.5) -> Dict[str, Any]:
    """Fetch DeskAI HTTP bridge health and active desktop context snapshot."""
    url = f"{base_url.rstrip('/')}/health"
    req = urllib.request.Request(url, method="GET")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def stream_chat(
    model: str,
    messages: List[Dict[str, Any]],
    base_url: str = DEFAULT_BRIDGE_URL,
    cancel_event: Optional[threading.Event] = None,
    timeout: float = 120.0,
    on_backend_model: Optional[Callable[[str], None]] = None,
) -> Iterator[str]:
    """Stream completion content tokens over SSE from DeskAI HTTP bridge."""
    url = f"{base_url.rstrip('/')}/v1/chat/completions"
    payload = json.dumps(
        {
            "model": model,
            "messages": messages,
            "stream": True,
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )

    with urllib.request.urlopen(req, timeout=timeout) as resp:
        backend_model = resp.headers.get("X-DeskAI-Backend-Model")
        if on_backend_model is not None and backend_model:
            on_backend_model(backend_model.strip())
        while True:
            if cancel_event is not None and cancel_event.is_set():
                break
            raw_line = resp.readline()
            if not raw_line:
                break
            line = raw_line.decode("utf-8", errors="replace").strip()
            if not line or not line.startswith("data:"):
                continue
            data_str = line[5:].strip()
            if data_str == "[DONE]":
                break
            try:
                obj = json.loads(data_str)
            except json.JSONDecodeError:
                continue
            choices = obj.get("choices") or []
            if not choices:
                continue
            delta = choices[0].get("delta") or {}
            content = delta.get("content")
            if content:
                yield str(content)


def save_note_api(
    term: str,
    explanation: str,
    base_url: str = DEFAULT_BRIDGE_URL,
    window_title: Optional[str] = None,
    context_label: Optional[str] = None,
    timeout: float = 5.0,
) -> str:
    """Save a study note via DeskAI's HTTP bridge and return the saved Markdown path."""
    url = f"{base_url.rstrip('/')}/v1/notes/save"
    body: Dict[str, Any] = {
        "term": term,
        "explanation": explanation,
    }
    if window_title is not None:
        body["window_title"] = window_title
    if context_label is not None:
        body["context_label"] = context_label

    req = urllib.request.Request(
        url,
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8"))
        return str(data.get("path") or "")

