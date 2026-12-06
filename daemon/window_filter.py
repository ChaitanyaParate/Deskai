def is_ignored_window(title: str) -> bool:
    """Return True for Definer overlay/options windows so desktop context stays on the target app."""
    if not title:
        return False
    normalized = " ".join(title.strip().lower().split())
    if normalized == "definer":
        return True
    if normalized in {
        "definer · search",
        "definer - search",
        "definer search",
        "definer · options",
        "definer - options",
        "definer options",
    }:
        return True
    if (
        normalized.startswith("definer")
        and ("search" in normalized or "options" in normalized)
        and "reader" not in normalized
    ):
        return True
    return False

