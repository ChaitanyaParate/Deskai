from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import time
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import parse_qs, urlparse
import uuid

from daemon.dictionary import lookup_dictionary_online
from intent.executor.executor import get_active_llm
from notes.study_notes import save_study_note
from state import int_state, shared_data

DEFAULT_HOST = os.environ.get("DESKAI_HTTP_HOST", "127.0.0.1")
DEFAULT_PORT = int(os.environ.get("DESKAI_HTTP_PORT", "8765"))

DESKAI_MODELS = (
    "deskai-dict",
    "deskai-context",
    "deskai-study",
    "deskai-eli5",
    "deskai-debug",
    "deskai-offline",
)

_BULLET_RULES = (
    "Act as a clear, patient tutor: explain in simple, plain English — do NOT just paraphrase or repeat "
    "textbook jargon. Use clean Markdown headings and scannable bullet points (no walls of text), giving "
    "enough detail to genuinely understand the idea. Never output raw LaTeX (such as \\mathbf{}, \\frac{}{}, "
    "\\(...\\), or $...$); write math in clean plain/Unicode notation (e.g., p = [px, py, pz], θ, ×, →). "
    "Ignore unrelated UI chrome or OCR artifacts."
)

_MODE_INSTRUCTIONS = {
    "deskai-dict": (
        f"{_BULLET_RULES}\n"
        "Act as a fast, concise English & technical dictionary:\n"
        "- **Word / Term:** Show the term (and pronunciation if known).\n"
        "- **Part of Speech & Definitions:** 1-3 numbered definitions in simple words.\n"
        "- **Example:** 1 short example sentence.\n"
        "- **Synonyms:** Up to 4 common synonyms (if applicable)."
    ),
    "deskai-context": (
        f"{_BULLET_RULES}\n"
        "Structure your response as:\n"
        "### In Plain English\n"
        "- 2-3 clear bullets explaining the core idea simply.\n"
        "### Key Terms & Symbols\n"
        "- Short bullet breakdown of each technical term or symbol mentioned.\n"
        "### Concrete Example\n"
        "- 1 short, intuitive real-world or numerical/visual example.\n"
        "### In This Passage\n"
        "- 1-2 bullets connecting it to the active document/context (if relevant)."
    ),
    "deskai-study": (
        f"{_BULLET_RULES}\n"
        "Structure your response as useful study revision notes:\n"
        "### In Plain English\n"
        "- 2-3 clear bullets explaining the core idea simply.\n"
        "### Key Terms & Symbols\n"
        "- Short bullet breakdown of each technical term or symbol mentioned.\n"
        "### Concrete Example\n"
        "- 1 short, intuitive real-world or numerical/visual example.\n"
        "### Key Takeaway\n"
        "- 1-2 bullets summarizing why this matters in the active document."
    ),
    "deskai-eli5": (
        f"{_BULLET_RULES}\n"
        "Explain with zero unnecessary jargon so a complete beginner grasps it immediately:\n"
        "### Simple Idea\n"
        "- 2 plain-English bullets explaining what this actually means.\n"
        "### Everyday Analogy\n"
        "- 1 concrete, relatable real-world analogy.\n"
        "### Connecting Back\n"
        "- 1-2 short bullets tying the analogy back to the visible passage."
    ),
    "deskai-debug": (
        f"{_BULLET_RULES}\n"
        "Act as a practical debugging assistant using the visible terminal/editor context:\n"
        "### What Went Wrong\n"
        "- Plain-English explanation of the error or symbol.\n"
        "### Why It Happened\n"
        "- 1-2 short bullets on the likely root cause.\n"
        "### How to Fix It\n"
        "- Concrete step-by-step fix with exact commands or code."
    ),
    "deskai-offline": (
        f"{_BULLET_RULES}\n"
        "Structure your response as:\n"
        "### In Plain English\n"
        "- 2-3 clear bullets explaining the core idea simply.\n"
        "### Key Terms & Symbols\n"
        "- Short bullet breakdown of each technical term or symbol mentioned.\n"
        "### Concrete Example\n"
        "- 1 short, intuitive real-world or numerical/visual example.\n"
        "### In This Passage\n"
        "- 1-2 bullets connecting it to the active document/context (if relevant)."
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

    system_parts: List[str] = []
    conversation_parts: List[str] = []
    user_turn_count = 0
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
            user_turn_count += 1
            conversation_parts.append(f"User: {text}")

    if user_turn_count > 1:
        guidance = (
            "Answer the user's latest follow-up question directly as a clear tutor using plain English, "
            "scannable Markdown bullet points, and a short example if helpful. Never output raw LaTeX "
            "(use plain/Unicode math instead). Use the conversation and active desktop context only where relevant."
        )
    else:
        guidance = _MODE_INSTRUCTIONS.get(model, _MODE_INSTRUCTIONS["deskai-context"])
    sections.append(guidance)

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


def describe_llm_model(llm: Any) -> str:
    """Return a concise human-readable model identifier for an LLM client instance."""
    model = getattr(llm, "model", None)
    if isinstance(model, str) and model.strip():
        return model.strip()
    candidates = getattr(llm, "model_candidates", None)
    if candidates:
        first = str(candidates[0]).strip()
        if first:
            return first
    return llm.__class__.__name__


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
        dict_lookup: Optional[Callable[[str], Optional[Tuple[str, str]]]] = None,
    ):
        self.state = state
        self.internet_state = internet_state
        self.llm_provider = llm_provider or get_active_llm
        self.dict_lookup = dict_lookup or lookup_dictionary_online
        super().__init__(server_address, RequestHandlerClass)


class DeskAIHTTPHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"

    def log_message(self, format: str, *args) -> None:
        print(f"[deskai] HTTP {format % args}", flush=True)

    def _send_cors_headers(self) -> None:
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization")
        self.send_header("Access-Control-Expose-Headers", "X-DeskAI-Backend-Model")

    def _send_json(
        self,
        status_code: int,
        payload: Dict[str, Any],
        extra_headers: Optional[Dict[str, str]] = None,
    ) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status_code)
        self._send_cors_headers()
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        if extra_headers:
            for k, v in extra_headers.items():
                self.send_header(k, v)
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
            active_model = describe_llm_model(self.server.llm_provider(force_local=False))
            local_model = describe_llm_model(self.server.llm_provider(force_local=True))
            self._send_json(
                200,
                {
                    "status": "ok",
                    "models": list(DESKAI_MODELS),
                    "active_model": active_model,
                    "local_model": local_model,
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

        if path == "/v1/dictionary":
            qs = parse_qs(urlparse(self.path).query)
            q = str((qs.get("q") or [""])[0]).strip()
            if not q:
                self._send_json(400, {"error": {"message": "Missing 'q' query parameter."}})
                return
            result = self.server.dict_lookup(q)
            if result:
                source_name, markdown = result
                self._send_json(
                    200,
                    {
                        "found": True,
                        "query": q,
                        "source": source_name,
                        "markdown": markdown,
                    },
                )
            else:
                self._send_json(200, {"found": False, "query": q})
            return

        if path == "/v1/dictionary":
            qs = parse_qs(urlparse(self.path).query)
            q = str((qs.get("q") or [""])[0]).strip()
            if not q:
                self._send_json(400, {"error": {"message": "Missing 'q' query parameter."}})
                return
            result = self.server.dict_lookup(q)
            if result:
                source_name, markdown = result
                self._send_json(
                    200,
                    {
                        "found": True,
                        "query": q,
                        "source": source_name,
                        "markdown": markdown,
                    },
                )
            else:
                self._send_json(200, {"found": False, "query": q})
            return

        self._send_json(404, {"error": {"message": f"Unknown endpoint: {path}"}})

    def do_POST(self) -> None:
        path = urlparse(self.path).path.rstrip("/") or "/"
        if path == "/v1/notes/save":
            self._handle_save_note_endpoint()
            return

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
        completion_id = f"chatcmpl-{uuid.uuid4().hex[:24]}"
        created_ts = int(time.time())

        if model_name == "deskai-dict":
            user_turns = [
                extract_message_text(m.get("content")).strip()
                for m in messages
                if isinstance(m, dict)
                and str(m.get("role") or "user").strip().lower() == "user"
                and extract_message_text(m.get("content")).strip()
            ]
            with self.server.internet_state.lock:
                is_online = bool(self.server.internet_state.internet)
            if len(user_turns) == 1 and is_online:
                hit = self.server.dict_lookup(user_turns[0])
                if hit:
                    source_name, markdown = hit
                    self._send_static_chat(
                        markdown=markdown,
                        backend_model=source_name,
                        model_name=model_name,
                        stream=stream,
                        completion_id=completion_id,
                        created_ts=created_ts,
                    )
                    return

        prompt = build_contextual_prompt(model_name, messages, snapshot)
        llm = self.server.llm_provider(force_local=(model_name == "deskai-offline"))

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

    def _handle_save_note_endpoint(self) -> None:
        body = self._read_json_body()
        if body is None:
            self._send_json(400, {"error": {"message": "Invalid JSON request body."}})
            return

        term = str(body.get("term") or "").strip()
        explanation = str(body.get("explanation") or "").strip()
        if not term or not explanation:
            self._send_json(
                400,
                {"error": {"message": "'term' and 'explanation' must be non-empty strings."}},
            )
            return

        snapshot = self.server.state.snapshot()
        window_title = str(body.get("window_title") or snapshot.get("window_title") or "")
        context_label = str(
            body.get("context_label") or snapshot.get("context_label") or "unknown"
        )
        saved_path = save_study_note(
            term=term,
            explanation=explanation,
            window_title=window_title,
            context_label=context_label,
        )
        if saved_path is None:
            self._send_json(400, {"error": {"message": "Could not save study note."}})
            return

        self._send_json(200, {"saved": True, "path": str(saved_path)})

    def _write_sse(self, payload: Any) -> None:
        if isinstance(payload, str):
            line = f"data: {payload}\n\n"
        else:
            line = f"data: {json.dumps(payload)}\n\n"
        self.wfile.write(line.encode("utf-8"))
        self.wfile.flush()

    def _send_static_chat(
        self,
        markdown: str,
        backend_model: str,
        model_name: str,
        stream: bool,
        completion_id: str,
        created_ts: int,
    ) -> None:
        if not stream:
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
                                "content": markdown,
                            },
                            "finish_reason": "stop",
                        }
                    ],
                },
                extra_headers={"X-DeskAI-Backend-Model": backend_model},
            )
            return

        self.send_response(200)
        self._send_cors_headers()
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        self.send_header("X-DeskAI-Backend-Model", backend_model)
        self.end_headers()
        try:
            self._write_sse(
                {
                    "id": completion_id,
                    "object": "chat.completion.chunk",
                    "created": created_ts,
                    "model": model_name,
                    "choices": [
                        {"index": 0, "delta": {"role": "assistant"}, "finish_reason": None}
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
                        {"index": 0, "delta": {"content": markdown}, "finish_reason": None}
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
                        {"index": 0, "delta": {}, "finish_reason": "stop"}
                    ],
                }
            )
            self._write_sse("[DONE]")
        except (BrokenPipeError, ConnectionResetError):
            print("[deskai] HTTP stream client disconnected", flush=True)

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
        backend_model = describe_llm_model(llm)
        self.send_response(200)
        self._send_cors_headers()
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        self.send_header("X-DeskAI-Backend-Model", backend_model)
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
            extra_headers={"X-DeskAI-Backend-Model": describe_llm_model(llm)},
        )


def create_http_server(
    host: str = DEFAULT_HOST,
    port: int = DEFAULT_PORT,
    state=shared_data,
    internet_state=int_state,
    llm_provider: Optional[Callable[..., Any]] = None,
    dict_lookup: Optional[Callable[[str], Optional[Tuple[str, str]]]] = None,
) -> DeskAIHTTPServer:
    """Create a configured DeskAI HTTP bridge server instance."""
    return DeskAIHTTPServer(
        (host, port),
        DeskAIHTTPHandler,
        state=state,
        internet_state=internet_state,
        llm_provider=llm_provider,
        dict_lookup=dict_lookup,
    )


def run_http_bridge(host: str = DEFAULT_HOST, port: int = DEFAULT_PORT) -> None:
    """Start the local HTTP bridge and serve forever."""
    server = create_http_server(host=host, port=port)
    print(f"[deskai] HTTP bridge listening on http://{host}:{port}", flush=True)
    try:
        server.serve_forever()
    finally:
        server.server_close()

