"""The order-intake graph: extractor agent -> verifier -> (back to the extractor, or) writer.

The agent decides how to read the document. Code checks every value, decides the route, and
writes the order.

Run from the project folder (saves nothing, prints the result):

    python -m app.agent path/to/order.pdf
"""
import logging
import sys
from functools import partial
from typing import Callable, Literal

import pymupdf
from langchain.agents import create_agent
from langchain_core.messages import HumanMessage
from langgraph.errors import GraphRecursionError
from langgraph.graph import END, START, StateGraph

from app import config
from app.prompts import FIRST_MESSAGE, RETRY_MESSAGE, SYSTEM_PROMPT
from app.schemas import ExtractedFields, OrderFields, OrderState
from app.tools import describe_pages, make_page_tools
from app.validate import LABELS, verify

log = logging.getLogger(__name__)

# save(user_id, fields, status, review_reasons) -> order id. Passed in so tests need no database.
SaveOrder = Callable[[int, OrderFields, str, list[str]], int]


# ---- the agent --------------------------------------------------------------------

def run_agent(model, ocr_model, doc: pymupdf.Document, page_text: dict[int, str],
              message: str) -> ExtractedFields | None:
    """One agent run over the document. Returns None if it ran out of steps without answering."""
    agent = create_agent(model=model, tools=make_page_tools(doc, ocr_model, page_text),
                         system_prompt=SYSTEM_PROMPT, response_format=ExtractedFields)
    try:
        result = agent.invoke({"messages": [HumanMessage(message)]},
                              {"recursion_limit": config.AGENT_STEP_LIMIT})
    except GraphRecursionError:
        log.info("agent: ran out of steps")
        return None
    calls = [c["name"] for m in result["messages"] for c in getattr(m, "tool_calls", [])]
    log.info("agent: tool calls=%s answered=%s", calls, "structured_response" in result)
    return result.get("structured_response")


def agent_message(state: OrderState, doc: pymupdf.Document) -> str:
    pages = describe_pages(doc)
    if not state.failures:
        return FIRST_MESSAGE.format(count=doc.page_count, pages=pages)
    current = state.fields.model_dump()
    failures = "\n".join(f"- {f.field} (you read {current[f.field]!r}): {f.reason}"
                         for f in open_failures(state))
    read = ", ".join(str(p) for p in sorted(state.page_text)) or "none"
    return RETRY_MESSAGE.format(count=doc.page_count, pages=pages, read=read, failures=failures)


def same(a: str | None, b: str | None) -> bool:
    return (a or "").replace(" ", "").casefold() == (b or "").replace(" ", "").casefold()


def merge(old: ExtractedFields, new: ExtractedFields | None,
          failed: set[str]) -> tuple[ExtractedFields, set[str]]:
    """On a retry, replace only the fields that failed, and find the ones the agent confirmed.

    A field is confirmed when the re-read gives the same answer, or no answer at all: the agent
    may not erase what it read. No reply from the agent (None) confirms nothing.
    """
    values = old.model_dump()
    if new is None:
        return old, set()
    confirmed = set()
    for field in failed:
        value = new.model_dump()[field]
        if same(value, values[field]) or value is None:
            confirmed.add(field)
        else:
            values[field] = value
    return ExtractedFields(**values), confirmed


# ---- nodes -----------------------------------------------------------------------------

def extract(state: OrderState, model, ocr_model) -> dict:
    """The extractor agent reads the document; on a retry, only the failed fields are replaced."""
    page_text = dict(state.page_text)
    with pymupdf.open(state.pdf_path) as doc:
        found = run_agent(model, ocr_model, doc, page_text, agent_message(state, doc))
    if not state.failures:
        return {"fields": found or ExtractedFields(), "page_text": page_text}
    open_fields = {f.field for f in state.failures} - set(state.confirmed)
    fields, confirmed = merge(state.fields, found, open_fields)
    return {"fields": fields, "page_text": page_text, "handoffs": state.handoffs + 1,
            "confirmed": sorted(set(state.confirmed) | confirmed)}


def verify_fields(state: OrderState) -> dict:
    """Run every check. Fields that pass are stored cleaned; failed ones keep what was read."""
    clean, failures = verify(state.fields, state.page_text)
    log.info("verify: handoffs=%d failed=%s", state.handoffs, [f.field for f in failures])
    return {"failures": failures, "fields": ExtractedFields(**clean.model_dump())}


def open_failures(state: OrderState) -> list:
    """Failures a re-read might still fix: not yet confirmed by the agent."""
    return [f for f in state.failures if f.field not in state.confirmed]


def after_verifier(state: OrderState) -> Literal["extract", "write"]:
    """Back to the extractor while a re-read might fix something and handoffs remain."""
    if open_failures(state) and state.handoffs < config.MAX_HANDOFFS:
        return "extract"
    return "write"


def write(state: OrderState, save: SaveOrder) -> dict:
    """Save the order: verified if every check passed, otherwise needs_review with the reasons."""
    status = "needs_review" if state.failures else "verified"
    reasons = [f"{LABELS[f.field]}: {f.reason}"
               + (" Read the same way twice, so the document likely says this." if
                  f.field in state.confirmed else "") for f in state.failures]
    order_id = save(state.user_id, OrderFields(**state.fields.model_dump()), status, reasons)
    log.info("order %s saved: status=%s handoffs=%d failed=%s", order_id, status,
             state.handoffs, [f.field for f in state.failures])
    return {"status": status, "review_reasons": reasons, "order_id": order_id}


# ---- graph ---------------------------------------------------------------------------------

def build_graph(model, ocr_model, save: SaveOrder):
    graph = StateGraph(OrderState)
    graph.add_node("extract", partial(extract, model=model, ocr_model=ocr_model))
    graph.add_node("verify", verify_fields)
    graph.add_node("write", partial(write, save=save))
    graph.add_edge(START, "extract")
    graph.add_edge("extract", "verify")
    graph.add_conditional_edges("verify", after_verifier, ["extract", "write"])
    graph.add_edge("write", END)
    return graph.compile()


def process(pdf_path: str, user_id: int, model, ocr_model, save: SaveOrder) -> OrderState:
    """Run one uploaded PDF through the graph and return the final state."""
    graph = build_graph(model, ocr_model, save)
    result = graph.invoke(OrderState(user_id=user_id, pdf_path=pdf_path))
    return OrderState(**result)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    final = process(sys.argv[1], user_id=0, model=config.chat(), ocr_model=config.ocr(),
                    save=lambda *args: 0)
    print(final.model_dump_json(indent=2, exclude={"page_text"}))
