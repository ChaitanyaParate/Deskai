from datetime import datetime
import os
from pathlib import Path
import re
import threading
from typing import Optional

_NOTE_LOCK = threading.Lock()

_VIEWER_SUFFIXES = (
    " - Definer · Reader",
    " — Definer · Reader",
    " - Document Viewer",
    " — Document Viewer",
    " - Visual Studio Code",
    " — Visual Studio Code",
    " - Mozilla Firefox",
    " — Mozilla Firefox",
    " - Google Chrome",
    " — Google Chrome",
    " - Xournal++",
    " — Xournal++",
    " - Evince",
    " — Evince",
    " - Okular",
    " — Okular",
    " - Zathura",
    " — Zathura",
)

_DOC_FILENAME_RE = re.compile(r"([^/\\]+?)\.(?:pdf|epub|xopp)\b", flags=re.IGNORECASE)


def get_notes_dir() -> Path:
    """Resolve the target directory for study notes."""
    return Path(os.environ.get("DESKAI_NOTES_DIR", os.path.expanduser("~/DeskAI_Notes")))


def sanitize_source_name(window_title: str) -> str:
    """Normalize a window title into a safe Markdown filename stem."""
    name = (window_title or "").lstrip("*• \t").strip()

    match = _DOC_FILENAME_RE.search(name)
    if match:
        name = match.group(1).lstrip("*• \t").strip()
    else:
        for suffix in _VIEWER_SUFFIXES:
            if name.lower().endswith(suffix.lower()):
                name = name[: -len(suffix)].strip()
                break

    safe = re.sub(r"[^A-Za-z0-9._-]+", "_", name)
    safe = re.sub(r"_+", "_", safe).strip("._-")
    if not safe:
        return "general_notes"
    return safe[:80].rstrip("._-") or "general_notes"


def save_study_note(
    term: str,
    explanation: str,
    window_title: str = "",
    context_label: str = "unknown",
    notes_dir: Optional[Path] = None,
) -> Optional[Path]:
    """Append a Markdown study note entry for a looked-up term."""
    clean_term = " ".join((term or "").split()).strip()
    clean_explanation = (explanation or "").strip()

    if not clean_term or not clean_explanation:
        return None
    if clean_explanation.startswith("[Critical Error]"):
        return None

    target_dir = Path(notes_dir) if notes_dir is not None else get_notes_dir()
    stem = sanitize_source_name(window_title)
    note_path = target_dir / f"{stem}.md"

    source_display = (window_title or "").strip() or "Unknown"
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M")
    entry = (
        f"## {clean_term}\n"
        f"- **Source:** {source_display} (`{context_label or 'unknown'}`)\n"
        f"- **Saved:** {timestamp}\n\n"
        f"{clean_explanation}\n\n"
        f"---\n\n"
    )

    with _NOTE_LOCK:
        target_dir.mkdir(parents=True, exist_ok=True)
        with open(note_path, "a", encoding="utf-8") as f:
            f.write(entry)

    return note_path

