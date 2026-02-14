import os
from llm.local import LocalLLM

import pandas as pd
import socket

def check_internet(host="8.8.8.8", port=53, timeout=3):
    """
    Check internet connectivity by connecting to a DNS server.
    """
    try:
        socket.setdefaulttimeout(timeout)
        socket.socket(socket.AF_INET, socket.SOCK_STREAM).connect((host, port))
        return True
    except socket.error as ex:
        print(f"Connection error: {ex}")
        return False

if(check_internet):
    from llm.genai_clint import GeminiClient
    from llm.openai_clint import OpenAIClient


def get_llm():
    if(check_internet):
        df = pd.read_csv("key.csv")
        df["Key"] = df["Key"].fillna("").astype(str).str.strip()

        genai_key = df.loc[df["Agent"].eq("genai"), "Key"].iloc[0]
        if genai_key:
            return GeminiClient(api_key=genai_key)

        openai_key = df.loc[df["Agent"].eq("openai"), "Key"].iloc[0]
        if openai_key:
            return OpenAIClient(api_key=openai_key)

    return LocalLLM()
