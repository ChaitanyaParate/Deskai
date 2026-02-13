import os
from google import genai
from google.genai import errors

class GeminiClient:
    def __init__(self, api_key: str = None):
        self.api_key = api_key or os.environ.get("GEMINI_API_KEY")
        if not self.api_key:
            raise ValueError("GEMINI_API_KEY is missing from environment variables.")
        
        self.client = genai.Client(api_key=self.api_key)
        
        # Priority list for 2026 Free Tier models
        self.model_candidates = [
            "gemini-2.5-flash",        # Primary stable model
            "gemini-2.5-flash-lite",   # Higher quota, lower reasoning
            "gemini-3-flash-preview",  # Cutting edge preview
            "gemini-1.5-flash-latest"  # Legacy fallback
        ]

    def generate_stream(self, content: str):
        last_error = ""
        for model_id in self.model_candidates:
            try:
                response = self.client.models.generate_content_stream(
                    model=model_id,
                    contents=content
                )
                for chunk in response:
                    if chunk.text:
                        yield chunk.text
                return  # Success! Exit the fallback loop
            
            except errors.ClientError as e:
                last_error = str(e)
                # If it's a 404 (Not Found) or 429 (No Quota), try the next model
                if "404" in last_error or "429" in last_error:
                    print(f"[GeminiClient] Fallback: {model_id} failed, trying next...")
                    continue
                break # For other errors (Auth, etc.), stop immediately

        yield f"\n[Critical Error] All models failed. Last error: {last_error}"