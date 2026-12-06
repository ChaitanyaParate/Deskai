import webbrowser
import urllib.parse

def handle_search(payload, llm=None):
    query = payload.get("query", "")
    if not query:
        yield "No search query provided.\n"
        return

    url = "https://www.google.com/search?q=" + urllib.parse.quote(query)
    webbrowser.open(url)
    yield f"Opened browser search for: {query}\n"
