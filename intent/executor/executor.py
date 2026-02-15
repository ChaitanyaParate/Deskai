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
    if intent == "summarize":

        for chunk in handle_summarize(context, llm):
            yield chunk

    if intent == "explain_error":
        
        for chunk in handle_explain_error(context, llm):
            yield chunk

    if intent == "search":

        for chunk in handle_search(context, llm):
            yield chunk

    return None
