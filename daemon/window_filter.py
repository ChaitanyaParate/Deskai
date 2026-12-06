def is_ignored_window(title: str) -> bool:
    """Return True for DeskAI overlay windows so desktop context stays on the target app."""
    if not title:
        return False
    normalized = " ".join(title.strip().lower().split())
    return normalized in {
        "deskai",
        "deskai · lookup",
        "deskai - lookup",
        "deskai lookup",
        "deskai · snip",
        "deskai - snip",
        "deskai snip",
    }
