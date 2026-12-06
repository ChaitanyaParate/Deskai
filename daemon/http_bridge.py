from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import time
from typing import Any, Callable, Dict, List, Optional
from urllib.parse import urlparse
import uuid

from intent.executor.executor import get_active_llm
from notes.study_notes import save_study_note
from state import int_state, shared_data

DEFAULT_HOST = os.environ.get("DESKAI_HTTP_HOST", "127.0.0.1")
DEFAULT_PORT = int(os.environ.get("DESKAI_HTTP_PORT", "8765"))

DESKAI_MODELS = (
    "deskai-context",
    "deskai-study",
    "deskai-debug",
    "deskai-offline",
)

_MODE_INSTRUCTIONS = {
    "deskai-context": (
        "Explain the user's highlighted term or question clearly. "
        "Use the active desktop context below when it is relevant to what the user is reading or doing, "
        "and ignore unrelated UI chrome or OCR artifacts."
    ),
    "deskai-study": (
        "Provide a crisp, well-structured study explanation: "
        "(1) clear definition, (2) intuitive explanation, and (3) how the concept applies in the visible passage. "
        "Ignore unrelated UI chrome or OCR artifacts."
    ),
    "deskai-debug": (
        "Act as a concise debugging assistant. Use the visible terminal or code editor context below "
        "to explain the error or symbol, identify the likely root cause, and suggest concrete fixes."
    ),
    "deskai-offline": (
        "Explain the user's highlighted term or question clearly using local inference. "
        "Use the active desktop context below when relevant, and ignore unrelated UI chrome or OCR artifacts."
    ),
}


def extract_message_text(content: Any) -> str:
    """Normalize string or OpenAI multi-part message content into plain text."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: List[str] = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict):
                text = item.get("text")
                if isinstance(text, str):
                    parts.append(text)
        return "\n".join(parts)
    if content is None:
        return ""
    return str(content)


def extract_note_term(messages: List[Dict[str, Any]]) -> str:
    """Extract a concise heading term from the latest user message."""
    for msg in reversed(messages):
        if isinstance(msg, dict) and msg.get("role") == "user":
            text = extract_message_text(msg.get("content")).strip()
            if text:
                first_line = next((ln.strip() for ln in text.splitlines() if ln.strip()), "")
                if len(first_line) > 120:
                    return first_line[:117].rstrip() + "..."
                return first_line
    return "Study Term"


def build_contextual_prompt(model: str, messages: List[Dict[str, Any]], snapshot: Dict[str, Any]) -> str:
    """Build a prompt combining DeskAI mode guidance, conversation messages, and visible desktop context."""
    sections: List[str] = []

    guidance = _MODE_INSTRUCTIONS.get(model, _MODE_INSTRUCTIONS["deskai-context"])
    sections.append(f"[DeskAI Mode: {model}]\n{guidance}")

    system_parts: List[str] = []
    conversation_parts: List[str] = []
    for msg in messages:
        if not isinstance(msg, dict):
            continue
        role = str(msg.get("role") or "user").strip().lower()
        text = extract_message_text(msg.get("content")).strip()
        if not text:
            continue
        if role == "system":
            system_parts.append(text)
        elif role == "assistant":
            conversation_parts.append(f"Assistant: {text}")
        else:
            conversation_parts.append(f"User: {text}")

    if system_parts:
        sections.append("[Client Instructions]\n" + "\n\n".join(system_parts))

    visible_text = str(snapshot.get("text") or "").strip()
    if visible_text:
        win_title = str(snapshot.get("window_title") or "").strip() or "Unknown"
        ctx_label = str(snapshot.get("context_label") or "unknown").strip() or "unknown"
        sections.append(
            "[Active Desktop Context]\n"
            f"Window: {win_title}\n"
            f"Workspace: {ctx_label}\n"
            f"Visible Text:\n{visible_text}"
        )

    if conversation_parts:
        sections.append("[Conversation]\n" + "\n\n".join(conversation_parts))

    sections.append("Assistant:")
    return "\n\n".join(sections)


class DeskAIHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(
        self,
        server_address,
        RequestHandlerClass,
        state=shared_data,
        internet_state=int_state,
        llm_provider: Optional[Callable[..., Any]] = None,
    ):
        self.state = state
        self.internet_state = internet_state
        self.llm_provider = llm_provider or get_active_llm
        super().__init__(server_address, RequestHandlerClass)


class DeskAIHTTPHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"

    def log_message(self, format: str, *args) -> None:
        print(f"[deskai] HTTP {format % args}", flush=True)

    def _send_cors_headers(self) -> None:
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization")

    def _send_json(self, status_code: int, payload: Dict[str, Any]) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status_code)
        self._send_cors_headers()
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
        self.wfile.flush()

    def _read_json_body(self) -> Optional[Dict[str, Any]]:
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            return None
        if length <= 0:
            return None
        raw = self.rfile.read(length)
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return None
        return data if isinstance(data, dict) else None

    def do_OPTIONS(self) -> None:
        self.send_response(204)
        self._send_cors_headers()
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self) -> None:
        path = urlparse(self.path).path.rstrip("/") or "/"

        if path == "/health":
            with self.server.internet_state.lock:
                online = bool(self.server.internet_state.internet)
            snapshot = self.server.state.snapshot()
            self._send_json(
                200,
                {
                    "status": "ok",
                    "models": list(DESKAI_MODELS),
                    "internet": online,
                    "context": snapshot,
                },
            )
            return

        if path == "/api/tags":
            self._send_json(
                200,
                {
                    "models": [{"name": m, "model": m} for m in DESKAI_MODELS],
                },
            )
            return

        if path in ("/v1/models", "/models"):
            self._send_json(
                200,
                {
                    "object": "list",
                    "data": [
                        {
                            "id": m,
                            "object": "model",
                            "created": 0,
                            "owned_by": "deskai",
                        }
                        for m in DESKAI_MODELS
                    ],
                },
            )
            return

        self._send_json(404, {"error": {"message": f"Unknown endpoint: {path}"}})

    def do_POST(self) -> None:
        path = urlparse(self.path).path.rstrip("/") or "/"
        if path not in ("/v1/chat/completions", "/chat/completions"):
            self._send_json(404, {"error": {"message": f"Unknown endpoint: {path}"}})
            return

        body = self._read_json_body()
        if body is None:
            self._send_json(400, {"error": {"message": "Invalid JSON request body."}})
            return

        messages = body.get("messages")
        if not isinstance(messages, list) or not messages:
            self._send_json(
                400,
                {"error": {"message": "'messages' must be a non-empty list."}},
            )
            return

        model_name = str(body.get("model") or "deskai-context").strip() or "deskai-context"
        stream = body.get("stream", True)
        if not isinstance(stream, bool):
            stream = bool(stream)

        snapshot = self.server.state.snapshot()
        prompt = build_contextual_prompt(model_name, messages, snapshot)
        llm = self.server.llm_provider(force_local=(model_name == "deskai-offline"))

        completion_id = f"chatcmpl-{uuid.uuid4().hex[:24]}"
        created_ts = int(time.time())

        if stream:
            self._handle_streaming_chat(
                llm=llm,
                prompt=prompt,
                model_name=model_name,
                messages=messages,
                snapshot=snapshot,
                completion_id=completion_id,
                created_ts=created_ts,
            )
        else:
            self._handle_blocking_chat(
                llm=llm,
                prompt=prompt,
                model_name=model_name,
                messages=messages,
                snapshot=snapshot,
                completion_id=completion_id,
                created_ts=created_ts,
            )

    def _write_sse(self, payload: Any) -> None:
        if isinstance(payload, str):
            line = f"data: {payload}\n\n"
        else:
            line = f"data: {json.dumps(payload)}\n\n"
        self.wfile.write(line.encode("utf-8"))
        self.wfile.flush()

    def _handle_streaming_chat(
        self,
        llm: Any,
        prompt: str,
        model_name: str,
        messages: List[Dict[str, Any]],
        snapshot: Dict[str, Any],
        completion_id: str,
        created_ts: int,
    ) -> None:
        self.send_response(200)
        self._send_cors_headers()
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        self.end_headers()

        collected_chunks: List[str] = []
        client_aborted = False

        try:
            self._write_sse(
                {
                    "id": completion_id,
                    "object": "chat.completion.chunk",
                    "created": created_ts,
                    "model": model_name,
                    "choices": [
                        {
                            "index": 0,
                            "delta": {"role": "assistant"},
                            "finish_reason": None,
                        }
                    ],
                }
            )

            for chunk in llm.generate_stream(prompt):
                if not chunk:
                    continue
                text_chunk = str(chunk)
                collected_chunks.append(text_chunk)
                self._write_sse(
                    {
                        "id": completion_id,
                        "object": "chat.completion.chunk",
                        "created": created_ts,
                        "model": model_name,
                        "choices": [
                            {
                                "index": 0,
                                "delta": {"content": text_chunk},
                                "finish_reason": None,
                            }
                        ],
                    }
                )

            self._write_sse(
                {
                    "id": completion_id,
                    "object": "chat.completion.chunk",
                    "created": created_ts,
                    "model": model_name,
                    "choices": [
                        {
                            "index": 0,
                            "delta": {},
                            "finish_reason": "stop",
                        }
                    ],
                }
            )
            self._write_sse("[DONE]")
        except (BrokenPipeError, ConnectionResetError):
            client_aborted = True
            print("[deskai] HTTP stream client disconnected", flush=True)
        except Exception as exc:
            print(f"[deskai] HTTP stream error: {exc}", flush=True)
            try:
                self._write_sse(
                    {
                        "id": completion_id,
                        "object": "chat.completion.chunk",
                        "created": created_ts,
                        "model": model_name,
                        "choices": [
                            {
                                "index": 0,
                                "delta": {"content": f"\n[DeskAI Error] {exc}"},
                                "finish_reason": "stop",
                            }
                        ],
                    }
                )
                self._write_sse("[DONE]")
            except (BrokenPipeError, ConnectionResetError, OSError):
                client_aborted = True

        if model_name == "deskai-study" and not client_aborted and collected_chunks:
            term = extract_note_term(messages)
            save_study_note(
                term=term,
                explanation="".join(collected_chunks),
                window_title=str(snapshot.get("window_title") or ""),
                context_label=str(snapshot.get("context_label") or "unknown"),
            )

    def _handle_blocking_chat(
        self,
        llm: Any,
        prompt: str,
        model_name: str,
        messages: List[Dict[str, Any]],
        snapshot: Dict[str, Any],
        completion_id: str,
        created_ts: int,
    ) -> None:
        try:
            full_text = "".join(str(chunk) for chunk in llm.generate_stream(prompt) if chunk)
        except Exception as exc:
            self._send_json(500, {"error": {"message": str(exc)}})
            return

        if model_name == "deskai-study" and full_text.strip():
            term = extract_note_term(messages)
            save_study_note(
                term=term,
                explanation=full_text,
                window_title=str(snapshot.get("window_title") or ""),
                context_label=str(snapshot.get("context_label") or "unknown"),
            )

        self._send_json(
            200,
            {
                "id": completion_id,
                "object": "chat.completion",
                "created": created_ts,
                "model": model_name,
                "choices": [
                    {
                        "index": 0,
                        "message": {
                            "role": "assistant",
                            "content": full_text,
                        },
                        "finish_reason": "stop",
                    }
                ],
            },
        )


def create_http_server(
    host: str = DEFAULT_HOST,
    port: int = DEFAULT_PORT,
    state=shared_data,
    internet_state=int_state,
    llm_provider: Optional[Callable[..., Any]] = None,
) -> DeskAIHTTPServer:
    """Create a configured DeskAI HTTP bridge server instance."""
    return DeskAIHTTPServer(
        (host, port),
        DeskAIHTTPHandler,
        state=state,
        internet_state=internet_state,
        llm_provider=llm_provider,
    )


def run_http_bridge(host: str = DEFAULT_HOST, port: int = DEFAULT_PORT) -> None:
    """Start the local HTTP bridge and serve forever."""
    server = create_http_server(host=host, port=port)
    print(f"[deskai] HTTP bridge listening on http://{host}:{port}", flush=True)
    try:
        server.serve_forever()
    finally:
        server.server_close()

