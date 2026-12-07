import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import unittest
import urllib.request

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from context_model.type import ScreenContext
from daemon.dictionary import (
    clean_dictionary_query,
    format_dictionaryapi_entry,
    format_wikipedia_summary,
)
from daemon.frame_diff import compute_frame_fingerprint, is_frame_unchanged
from daemon.http_bridge import DESKAI_MODELS, create_http_server
from daemon.window_filter import is_ignored_window
from intent.executor.handlers.search import handle_search
from intent.router.router import route_intent
from notes.study_notes import sanitize_source_name, save_study_note
from overlay.client_api import check_health, save_note_api, stream_chat
from overlay.selection import normalize_selection_text
from state import GlobalState, InternetState


class FakeLLM:
    def __init__(self, recorder, force_local):
        self.recorder = recorder
        self.force_local = force_local
        self.model = "fake-local-3b" if force_local else "fake-qwen2.5:3b"

    def generate_stream(self, prompt: str):
        self.recorder.append({"prompt": prompt, "force_local": self.force_local})
        yield "Attention "
        yield "computes weighted context."


class TestDeskAIHTTPBridge(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.old_notes_dir = os.environ.get("DESKAI_NOTES_DIR")
        os.environ["DESKAI_NOTES_DIR"] = self.temp_dir.name

        self.state = GlobalState()
        with self.state.lock:
            self.state.context = ScreenContext("pdf", 0.96)
            self.state.window_title = "Attention Is All You Need.pdf - Evince"
            self.state.window_id = "0x1234"
            self.state.text = (
                "Scaled Dot-Product Attention computes attention weights using queries and keys."
            )

        self.int_state = InternetState()
        with self.int_state.lock:
            self.int_state.internet = True

        self.recorded_calls = []

        def fake_provider(force_local=False):
            return FakeLLM(self.recorded_calls, force_local)

        def fake_dict_lookup(query):
            if query.strip().lower() == "kinematics":
                return ("dictionary", "## kinematics\n\n### *noun*\n1. Study of motion.")
            return None

        self.server = create_http_server(
            host="127.0.0.1",
            port=0,
            state=self.state,
            internet_state=self.int_state,
            llm_provider=fake_provider,
            dict_lookup=fake_dict_lookup,
        )
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        if self.old_notes_dir is None:
            os.environ.pop("DESKAI_NOTES_DIR", None)
        else:
            os.environ["DESKAI_NOTES_DIR"] = self.old_notes_dir
        self.temp_dir.cleanup()

    def _url(self, path: str) -> str:
        return f"http://127.0.0.1:{self.port}{path}"

    def test_window_filter(self):
        self.assertTrue(is_ignored_window("DeskAI · Lookup"))
        self.assertTrue(is_ignored_window("DeskAI · Snip"))
        self.assertTrue(is_ignored_window("DeskAI"))
        self.assertFalse(is_ignored_window("deskai - Antigravity IDE - main.py"))
        self.assertFalse(is_ignored_window("Attention Is All You Need.pdf - Evince"))

    def test_normalize_selection_text(self):
        raw = "kine-\n  matics\u00ad   and   \t dynamics"
        self.assertEqual(normalize_selection_text(raw), "kinematics and dynamics")

    def test_frame_diff_skips_static_and_detects_change(self):
        import numpy as np

        rng = np.random.default_rng(42)
        base = rng.integers(0, 255, size=(1080, 1920, 3), dtype=np.uint8)
        fp_base = compute_frame_fingerprint(base)
        self.assertIsNotNone(fp_base)
        self.assertTrue(is_frame_unchanged(fp_base, compute_frame_fingerprint(base.copy())))

        cursor_flicker = base.copy()
        cursor_flicker[100:116, 200:202] = 255
        fp_cursor = compute_frame_fingerprint(cursor_flicker)
        self.assertTrue(is_frame_unchanged(fp_base, fp_cursor))

        new_page = rng.integers(0, 255, size=(1080, 1920, 3), dtype=np.uint8)
        fp_new = compute_frame_fingerprint(new_page)
        self.assertFalse(is_frame_unchanged(fp_base, fp_new))

    def test_router_none_context_and_search_handler(self):
        self.assertEqual(route_intent("explain_error", None), "Noop")
        chunks = list(handle_search({"query": ""}, None))
        self.assertEqual(chunks, ["No search query provided.\n"])

    def test_save_study_note_direct(self):
        self.assertEqual(
            sanitize_source_name("Attention Is All You Need.pdf - Evince"),
            "Attention_Is_All_You_Need",
        )
        self.assertEqual(
            sanitize_source_name("*Any Book (Author).pdf - Xournal++"),
            "Any_Book_Author",
        )
        self.assertEqual(
            sanitize_source_name("/home/user/docs/Control Theory.pdf"),
            "Control_Theory",
        )
        self.assertEqual(
            sanitize_source_name("paper.epub - Some Unknown Viewer"),
            "paper",
        )
        self.assertEqual(
            sanitize_source_name("Kinematics Lecture - Google Chrome"),
            "Kinematics_Lecture",
        )
        out_path = save_study_note(
            term="Jacobian",
            explanation="Matrix of all first-order partial derivatives.",
            window_title="Robotics_Notes.pdf - Okular",
            context_label="pdf",
            notes_dir=Path(self.temp_dir.name),
        )
        self.assertIsNotNone(out_path)
        content = out_path.read_text(encoding="utf-8")
        self.assertIn("## Jacobian", content)
        self.assertIn("Robotics_Notes.pdf - Okular", content)
        self.assertIn("Matrix of all first-order partial derivatives.", content)

    def test_options_cors_and_discovery_endpoints(self):
        req = urllib.request.Request(self._url("/v1/chat/completions"), method="OPTIONS")
        with urllib.request.urlopen(req) as resp:
            self.assertEqual(resp.status, 204)
            self.assertEqual(resp.headers.get("Access-Control-Allow-Origin"), "*")

        with urllib.request.urlopen(self._url("/health")) as resp:
            self.assertEqual(resp.status, 200)
            data = json.loads(resp.read().decode("utf-8"))
            self.assertEqual(data["status"], "ok")
            self.assertEqual(data["models"], list(DESKAI_MODELS))
            self.assertTrue(data["internet"])
            self.assertEqual(data["context"]["context_label"], "pdf")

        with urllib.request.urlopen(self._url("/api/tags")) as resp:
            self.assertEqual(resp.status, 200)
            tags = json.loads(resp.read().decode("utf-8"))
            self.assertEqual([m["name"] for m in tags["models"]], list(DESKAI_MODELS))

        with urllib.request.urlopen(self._url("/v1/models")) as resp:
            self.assertEqual(resp.status, 200)
            models = json.loads(resp.read().decode("utf-8"))
            self.assertEqual([m["id"] for m in models["data"]], list(DESKAI_MODELS))

    def test_streaming_chat_with_context_and_followup(self):
        payload = {
            "model": "deskai-context",
            "stream": True,
            "messages": [
                {"role": "system", "content": "Be concise."},
                {"role": "user", "content": "What is Scaled Dot-Product Attention?"},
                {"role": "assistant", "content": "It scales dot products by 1/sqrt(d_k)."},
                {"role": "user", "content": "Why scale by sqrt(d_k)?"},
            ],
        }
        req = urllib.request.Request(
            self._url("/v1/chat/completions"),
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req) as resp:
            self.assertEqual(resp.status, 200)
            raw_sse = resp.read().decode("utf-8")

        lines = [ln for ln in raw_sse.splitlines() if ln.startswith("data: ")]
        self.assertGreaterEqual(len(lines), 4)
        self.assertEqual(lines[-1], "data: [DONE]")

        assembled = []
        for ln in lines[:-1]:
            obj = json.loads(ln[len("data: "):])
            delta = obj["choices"][0]["delta"]
            if "content" in delta:
                assembled.append(delta["content"])
        self.assertEqual("".join(assembled), "Attention computes weighted context.")

        self.assertEqual(len(self.recorded_calls), 1)
        prompt = self.recorded_calls[0]["prompt"]
        self.assertFalse(self.recorded_calls[0]["force_local"])
        self.assertNotIn("[DeskAI Mode:", prompt)
        self.assertIn("Answer the user's latest follow-up question directly", prompt)
        self.assertIn(self.state.window_title, prompt)
        self.assertIn(self.state.text, prompt)
        self.assertIn("What is Scaled Dot-Product Attention?", prompt)
        self.assertIn("Why scale by sqrt(d_k)?", prompt)

    def test_non_streaming_chat(self):
        payload = {
            "model": "deskai-context",
            "stream": False,
            "messages": [{"role": "user", "content": "Define attention"}],
        }
        req = urllib.request.Request(
            self._url("/v1/chat/completions"),
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req) as resp:
            self.assertEqual(resp.status, 200)
            body = json.loads(resp.read().decode("utf-8"))
        self.assertEqual(body["object"], "chat.completion")
        self.assertEqual(
            body["choices"][0]["message"]["content"],
            "Attention computes weighted context.",
        )

    def test_study_mode_writes_note_and_offline_forces_local(self):
        study_payload = {
            "model": "deskai-study",
            "stream": True,
            "messages": [{"role": "user", "content": "Scaled Dot-Product Attention"}],
        }
        req = urllib.request.Request(
            self._url("/v1/chat/completions"),
            data=json.dumps(study_payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req) as resp:
            resp.read()

        expected_note = Path(self.temp_dir.name) / "Attention_Is_All_You_Need.md"
        self.assertTrue(expected_note.exists())
        note_text = expected_note.read_text(encoding="utf-8")
        self.assertIn("## Scaled Dot-Product Attention", note_text)
        self.assertIn("Attention computes weighted context.", note_text)

        offline_payload = {
            "model": "deskai-offline",
            "stream": False,
            "messages": [{"role": "user", "content": "Softmax"}],
        }
        req2 = urllib.request.Request(
            self._url("/v1/chat/completions"),
            data=json.dumps(offline_payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req2) as resp:
            self.assertEqual(resp.status, 200)
        self.assertTrue(self.recorded_calls[-1]["force_local"])

    def test_eli5_and_overlay_client_api_and_save_note_endpoint(self):
        self.assertIn("deskai-eli5", DESKAI_MODELS)
        base_url = self._url("")

        health = check_health(base_url=base_url)
        self.assertEqual(health["status"], "ok")
        self.assertIn("deskai-eli5", health["models"])
        self.assertEqual(health["active_model"], "fake-qwen2.5:3b")
        self.assertEqual(health["local_model"], "fake-local-3b")

        seen_backend = []
        chunks = list(
            stream_chat(
                "deskai-eli5",
                [{"role": "user", "content": "Jacobian"}],
                base_url=base_url,
                on_backend_model=seen_backend.append,
            )
        )
        self.assertEqual(seen_backend, ["fake-qwen2.5:3b"])
        self.assertEqual("".join(chunks), "Attention computes weighted context.")
        self.assertIn("Analogy", self.recorded_calls[-1]["prompt"])
        self.assertNotIn("[DeskAI Mode:", self.recorded_calls[-1]["prompt"])

        saved_path = save_note_api(
            term="Homogeneous Transform",
            explanation="4x4 SE(3) matrix combining rotation and translation.",
            base_url=base_url,
        )
        note_file = Path(saved_path)
        self.assertTrue(note_file.exists())
        text = note_file.read_text(encoding="utf-8")
        self.assertIn("## Homogeneous Transform", text)
        self.assertIn("4x4 SE(3) matrix", text)

    def test_dictionary_formatters_and_hybrid_routing(self):
        self.assertEqual(clean_dictionary_query("  kinematics, "), "kinematics")
        self.assertEqual(clean_dictionary_query("one two three four five six"), "")

        sample_dict = [
            {
                "word": "kinematics",
                "phonetic": "/ˌkɪnəˈmætɪks/",
                "meanings": [
                    {
                        "partOfSpeech": "noun",
                        "definitions": [
                            {
                                "definition": "Branch of mechanics studying motion without forces.",
                                "example": "Robot arm kinematics.",
                                "synonyms": ["motion-geometry"],
                            }
                        ],
                    }
                ],
            }
        ]
        md = format_dictionaryapi_entry(sample_dict)
        self.assertIn("## kinematics", md)
        self.assertIn("/ˌkɪnəˈmætɪks/", md)
        self.assertIn("### *noun*", md)
        self.assertIn("Branch of mechanics studying motion", md)
        self.assertIn("**Synonyms:** motion-geometry", md)

        wiki_md = format_wikipedia_summary(
            {
                "type": "standard",
                "title": "Jacobian matrix",
                "description": "Matrix of first-order partial derivatives",
                "extract": "In vector calculus, the Jacobian matrix represents best linear approximation.",
            }
        )
        self.assertIn("## Jacobian matrix", wiki_md)
        self.assertIn("*Matrix of first-order partial derivatives*", wiki_md)

        with urllib.request.urlopen(self._url("/v1/dictionary?q=kinematics")) as resp:
            self.assertEqual(resp.status, 200)
            body = json.loads(resp.read().decode("utf-8"))
        self.assertTrue(body["found"])
        self.assertEqual(body["source"], "dictionary")

        # Online hit bypasses LLM and reports backend model "dictionary"
        calls_before = len(self.recorded_calls)
        seen_backend = []
        chunks = list(
            stream_chat(
                "deskai-dict",
                [{"role": "user", "content": "kinematics"}],
                base_url=self._url(""),
                on_backend_model=seen_backend.append,
            )
        )
        self.assertEqual(seen_backend, ["dictionary"])
        self.assertEqual("".join(chunks), "## kinematics\n\n### *noun*\n1. Study of motion.")
        self.assertEqual(len(self.recorded_calls), calls_before)

        # Offline falls back cleanly to LLM
        with self.int_state.lock:
            self.int_state.internet = False
        seen_offline = []
        chunks_offline = list(
            stream_chat(
                "deskai-dict",
                [{"role": "user", "content": "kinematics"}],
                base_url=self._url(""),
                on_backend_model=seen_offline.append,
            )
        )
        self.assertEqual(seen_offline, ["fake-qwen2.5:3b"])
        self.assertEqual("".join(chunks_offline), "Attention computes weighted context.")
        self.assertEqual(len(self.recorded_calls), calls_before + 1)


if __name__ == "__main__":
    unittest.main()

