from llm.local import LocalLLM

from llm.genai_clint import GeminiClient
from llm.openai_clint import OpenAIClient

import csv
import os

def get_llm():
    keys = {}
    with open("llm_providers.csv") as f:
        reader = csv.DictReader(f)
        for row in reader:
            keys[row["Agent"]] = row["Key"].strip()

    if keys.get("genai"):
        return GeminiClient(api_key=keys["genai"])
    if keys.get("openai"):
        return OpenAIClient(api_key=keys["openai"])
    return LocalLLM()

def get_local_llm():
    return LocalLLM()
