import re
import subprocess


def normalize_selection_text(raw: str, max_len: int = 2000) -> str:
    """Clean soft hyphens, line-wrapped PDF hyphens, and excess whitespace."""
    if not raw:
        return ""
    cleaned = raw.replace("\u00ad", "")
    cleaned = re.sub(r"([A-Za-z])-\r?\n\s*([A-Za-z])", r"\1\2", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if max_len > 0 and len(cleaned) > max_len:
        cleaned = cleaned[:max_len].rstrip()
    return cleaned


def _run_xsel(flag: str) -> str:
    try:
        proc = subprocess.run(
            ["xsel", "-o", flag],
            capture_output=True,
            text=True,
            timeout=0.5,
            check=False,
        )
        if proc.returncode == 0 and proc.stdout:
            return proc.stdout
    except (OSError, subprocess.TimeoutExpired):
        pass
    return ""


def read_x11_selection(max_len: int = 2000) -> str:
    """Read X11 PRIMARY selection, falling back to CLIPBOARD if empty."""
    raw = _run_xsel("-p")
    if not raw.strip():
        raw = _run_xsel("-b")
    return normalize_selection_text(raw, max_len=max_len)


def ocr_image_file(image_path: str, lang: str = "eng", max_len: int = 2000) -> str:
    """Run Tesseract CLI on a cropped PNG image and normalize the recognized text."""
    try:
        proc = subprocess.run(
            ["tesseract", image_path, "stdout", "--oem", "3", "--psm", "6", "-l", lang],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        if proc.returncode == 0 and proc.stdout:
            return normalize_selection_text(proc.stdout, max_len=max_len)
    except (OSError, subprocess.TimeoutExpired):
        pass
    return ""

