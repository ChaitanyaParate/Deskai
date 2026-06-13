from context_model.type import ScreenContext

from .handlers.summarize import handle_summarize
from .handlers.explain_error import handle_explain_error
from .handlers.search import handle_search

from llm.factory import get_llm, get_local_llm

from state import int_state
# ------------ Deside Behavior -------------------
_llm = None
_online_llm = None

def _get_llm():
    global _llm
    global _online_llm
    if _llm is None or _online_llm is None:

        _online_llm = get_llm()

        _llm = get_local_llm()
    with int_state.lock:
        
        if int_state.internet:
            print("Online API Initiated", flush=True)
            return _online_llm
        else:
            print("Local Model Initiated", flush=True)
            return _llm


def execute_intent(intent, context):
    print(f"[deskai] worker executed")
    llm = _get_llm()

    # intent from router may be a list [name, params] for search
    intent_name = intent[0] if isinstance(intent, list) else intent

    if intent_name == "summarize":
        yield from handle_summarize(context, llm)

    elif intent_name == "explain_error":
        yield from handle_explain_error(context, llm)

    elif intent_name == "search":
        yield from handle_search(context, llm)
