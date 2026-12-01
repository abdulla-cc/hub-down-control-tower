"""Ask the Tower in the terminal (for trying it out; the app uses POST /api/v1/chat).

    python -m backend.ask                      # interactive, uses the LLM from .env
    python -m backend.ask --offline            # no LLM: answers are quoted from the sources
    python -m backend.ask "May S1760 wait 8 hours at SIN?"   # one question, then exit

Type a question and press Enter; 'quit' (or an empty line twice) to stop.
Prefix a question with '@S1760 ' to ask as if that shipment were open on screen.
"""

from __future__ import annotations

import sys
import textwrap
import time

from backend.api.app import create_app
from backend.llm import OffLLM, get_llm


def show(state, question: str) -> None:
    ctx = None
    if question.startswith("@") and " " in question:
        ctx, question = question[1:].split(" ", 1)
    t = time.perf_counter()
    a = state.tower().ask(question, context_shipment=ctx.upper() if ctx else None)
    secs = time.perf_counter() - t
    if a.reported_to_security:
        state.report_chat(question, a.refusal_reason or "hostile instruction")
    flags = [name for name, on in (("REFUSED", a.refused), ("REPORTED TO SECURITY", a.reported_to_security),
                                   ("NOT FOUND", a.not_found)) if on]
    print()
    print(textwrap.fill(a.answer, width=100))
    print(f"\n  answered by: {a.composed_by}   ({secs:.1f} s)" + (f"   [{' | '.join(flags)}]" if flags else ""))
    if a.refusal_reason:
        print(f"  why refused: {a.refusal_reason}")
    if a.used_version:
        print(f"  current source used: {a.used_version}")
    for c in a.citations:
        snippet = c.text.replace("\n", " ")
        print(f"  - [{c.sid}] {snippet[:110]}{'...' if len(snippet) > 110 else ''}")
    for r in a.replaced_versions:
        print(f"  ~ replaced: [{r['doc_id']}] {r['value'][:90]}...")
    print()


def main() -> None:
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    llm = OffLLM() if "--offline" in sys.argv else get_llm()
    print(f"Loading data, plan and index (LLM: {llm.provider} {llm.model or ''}, available: {llm.available}) ...")
    state = create_app(serve_frontend=False, llm=llm).state.tower
    if args:
        show(state, " ".join(args))
        return
    print("Ask the Tower. Type a question, 'quit' to stop. '@S1760 why?' = ask about an open shipment.\n")
    empty = 0
    while True:
        try:
            q = input("you> ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if q.lower() in ("quit", "exit", "q"):
            break
        if not q:
            empty += 1
            if empty >= 2:
                break
            continue
        empty = 0
        show(state, q)


if __name__ == "__main__":
    main()
