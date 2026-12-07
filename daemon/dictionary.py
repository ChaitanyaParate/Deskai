import json
import re
from typing import Any, Dict, List, Optional, Tuple
import urllib.error
import urllib.parse
import urllib.request

_STRIP_PUNCT = ".,;:!?\"'“”‘’()[]{}<>"
_USER_AGENT = "DeskAI/1.0"


def clean_dictionary_query(text: str) -> str:
    """Normalize a highlighted word/short phrase for fast dictionary lookup."""
    collapsed = re.sub(r"\s+", " ", (text or "").strip())
    cleaned = collapsed.strip(_STRIP_PUNCT).strip()
    if not cleaned:
        return ""
    if len(cleaned) > 80 or len(cleaned.split()) > 5:
        return ""
    return cleaned


def format_dictionaryapi_entry(entries: Any) -> str:
    """Format dictionaryapi.dev JSON payload into clean Markdown."""
    if not isinstance(entries, list) or not entries:
        return ""

    first = entries[0] if isinstance(entries[0], dict) else {}
    word = str(first.get("word") or "").strip()
    if not word:
        return ""

    phonetic = str(first.get("phonetic") or "").strip()
    if not phonetic:
        for ph in first.get("phonetics") or []:
            if isinstance(ph, dict) and str(ph.get("text") or "").strip():
                phonetic = str(ph["text"]).strip()
                break

    lines: List[str] = [f"## {word}" + (f"  `{phonetic}`" if phonetic else "")]

    for entry in entries[:2]:
        if not isinstance(entry, dict):
            continue
        for meaning in entry.get("meanings") or []:
            if not isinstance(meaning, dict):
                continue
            pos = str(meaning.get("partOfSpeech") or "").strip()
            defs = meaning.get("definitions") or []
            if not defs:
                continue

            if pos:
                lines.append(f"\n### *{pos}*")

            syns: List[str] = [
                str(s).strip() for s in (meaning.get("synonyms") or []) if str(s).strip()
            ]
            ants: List[str] = [
                str(a).strip() for a in (meaning.get("antonyms") or []) if str(a).strip()
            ]

            for idx, d in enumerate(defs[:3], start=1):
                if not isinstance(d, dict):
                    continue
                definition = str(d.get("definition") or "").strip()
                if not definition:
                    continue
                lines.append(f"{idx}. {definition}")
                example = str(d.get("example") or "").strip()
                if example:
                    lines.append(f'   *Example: "{example}"*')
                for s in d.get("synonyms") or []:
                    s_str = str(s).strip()
                    if s_str and s_str not in syns:
                        syns.append(s_str)
                for a in d.get("antonyms") or []:
                    a_str = str(a).strip()
                    if a_str and a_str not in ants:
                        ants.append(a_str)

            if syns:
                lines.append(f"**Synonyms:** {', '.join(syns[:5])}")
            if ants:
                lines.append(f"**Antonyms:** {', '.join(ants[:5])}")

    return "\n".join(lines).strip() if len(lines) > 1 else ""


def format_wikipedia_summary(data: Any) -> str:
    """Format Wikipedia REST page summary JSON into clean Markdown."""
    if not isinstance(data, dict):
        return ""
    if data.get("type") == "disambiguation":
        return ""

    title = str(data.get("title") or "").strip()
    extract = str(data.get("extract") or "").strip()
    if not title or not extract:
        return ""

    desc = str(data.get("description") or "").strip()
    lines = [f"## {title}"]
    if desc:
        lines.append(f"*{desc}*")
    lines.append("")
    lines.append(extract)
    return "\n".join(lines).strip()


def _fetch_json(url: str, timeout: float = 2.5) -> Optional[Any]:
    req = urllib.request.Request(
        url,
        headers={"User-Agent": _USER_AGENT, "Accept": "application/json"},
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if resp.status != 200:
                return None
            return json.loads(resp.read().decode("utf-8"))
    except (OSError, urllib.error.URLError, json.JSONDecodeError, ValueError):
        return None


def lookup_dictionary_online(
    query: str, timeout: float = 2.5
) -> Optional[Tuple[str, str]]:
    """Look up a word/short term online via DictionaryAPI then Wikipedia summary."""
    cleaned = clean_dictionary_query(query)
    if not cleaned:
        return None

    words = cleaned.split()
    if len(words) <= 2:
        dict_url = (
            "https://api.dictionaryapi.dev/api/v2/entries/en/"
            + urllib.parse.quote(cleaned.lower(), safe="")
        )
        entries = _fetch_json(dict_url, timeout=timeout)
        md = format_dictionaryapi_entry(entries)
        if md:
            return ("dictionary", md)

    wiki_title = cleaned.replace(" ", "_")
    wiki_url = (
        "https://en.wikipedia.org/api/rest_v1/page/summary/"
        + urllib.parse.quote(wiki_title, safe="")
    )
    wiki_data = _fetch_json(wiki_url, timeout=timeout)
    wiki_md = format_wikipedia_summary(wiki_data)
    if wiki_md:
        return ("wikipedia", wiki_md)

    return None

