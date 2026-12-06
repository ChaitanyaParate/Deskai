import threading
from typing import Optional
from context_model.type import ScreenContext

# ---- Shared Data ----
class GlobalState:
    def __init__(self):
        self.lock = threading.Lock()

        self.context: Optional[ScreenContext] = None
        self.text: str = ""

        self.value: int = 0

        self.window_id: Optional[str] = None
        self.window_title: str = ""
        self.last_window_id: Optional[str] = None
        self.last_window_time: float = 0.0
        self.last_capture_time: float = 0.0

        self.streak_count: int = 0
        self.streak_label: str = ""

        self.last_text_hash: Optional[str] = None
        self.last_context: Optional[ScreenContext] = None

    def snapshot(self) -> dict:
        """Return a thread-safe copy of the current desktop context."""
        with self.lock:
            return {
                "text": self.text,
                "context_label": self.context.label if self.context else "unknown",
                "confidence": self.context.confidence if self.context else 0.0,
                "window_title": self.window_title,
                "window_id": self.window_id,
                "last_capture_time": self.last_capture_time,
            }

class InternetState:
    def __init__(self):
        self.lock = threading.Lock()
        self.internet: bool = False



shared_data = GlobalState()

int_state = InternetState()
