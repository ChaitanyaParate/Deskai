import os
from llm.local import LocalLLM

import pandas as pd
import socket


from llm.genai_clint import GeminiClient
from llm.openai_clint import OpenAIClient


def get_llm():

    df = pd.read_csv("key.csv")
    df["Key"] = df["Key"].fillna("").astype(str).str.strip()

    genai_key = df.loc[df["Agent"].eq("genai"), "Key"].iloc[0]
    if genai_key:
        return GeminiClient(api_key=genai_key)

    openai_key = df.loc[df["Agent"].eq("openai"), "Key"].iloc[0]
    if openai_key:
        return OpenAIClient(api_key=openai_key)

    return LocalLLM()

def get_local_llm():
    return LocalLLM()
