from llm.local import LocalLLM

import csv
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
PROVIDERS_CSV_PATH = BASE_DIR / "llm_providers.csv"


def get_llm():
    keys = {}
    if PROVIDERS_CSV_PATH.exists():
        with open(PROVIDERS_CSV_PATH, newline="", encoding="utf-8") as f:
            reader = csv.DictReader(f)
            for row in reader:
                agent = (row.get("Agent") or "").strip()
                key = (row.get("Key") or "").strip()
                if agent:
                    keys[agent] = key

    genai_key = keys.get("genai") or os.environ.get("GEMINI_API_KEY", "").strip()
    if genai_key:
        try:
            from llm.genai_clint import GeminiClient
            return GeminiClient(api_key=genai_key)
        except ImportError:
            pass

    openai_key = keys.get("openai") or os.environ.get("OPENAI_API_KEY", "").strip()
    if openai_key:
        try:
            from llm.openai_clint import OpenAIClient
            return OpenAIClient(api_key=openai_key)
        except ImportError:
            pass

    return LocalLLM()


def get_local_llm():
    return LocalLLM()
