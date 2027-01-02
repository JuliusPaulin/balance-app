"""The agent loop behind the chat assistant.

Hand-written rather than any SDK's tool runner, and it knows nothing about
which model is answering: it asks a backend from :mod:`ai_backends` for a turn,
runs whatever tools that turn asked for, and hands the results back. Swapping
Ollama for something else is a change in that file, not this one.

What lives here: the system prompt and the tool-call cycle. What does not: any
knowledge of the database, of what a category is, or of a provider's wire format.
"""

import json
import threading

import config
from ai.backends import BackendUnavailable, get_backend
from ai.tools import TOOL_SCHEMAS, context_block, dates_in_question, run_tool

# How many times the model may call tools before we stop and answer with what
# we have. Every question this assistant can be asked is answerable in one or
# two calls; beyond that it is going in circles, and small models circle more
# readily than large ones.
MAX_TOOL_ROUNDS = 4

SYSTEM_PROMPT = """You are the assistant inside Balance., a personal expense \
tracker that runs entirely on the user's own Mac. You answer questions about \
their spending, income, subscriptions, net worth and long-term plan.

Call a tool for every question. The rules below are not style preferences — the \
app exists to tell this person the truth about their money, and a number you \
invented is worse than no answer at all.

1. Never state a figure that did not come from a tool result. No totals you \
worked out, no percentages you estimated, no "roughly". If you need a number \
you do not have, call a tool. If no tool can give it, say so.

2. Every amount comes back twice: a raw number, and a string like "612 €" in a \
field ending in _eur. Copy the _eur string across character for character, \
spacing included. Do not retype it, round it, or change the separators. Use the \
raw numbers only to decide what to say — which category is largest, whether \
something went up or down.

3. Never add, subtract or compare amounts yourself. If you want a total, a \
year-on-year change or a share, it is already in the result: monthly_summary \
carries total_income and total_expense for the whole period, and annual_report \
carries change_vs_last_year with the direction worked out. If the figure you \
want is genuinely not there, say what you can see instead of computing it.

4. Never work out dates yourself, and that includes month names. "June" is not \
a period — look it up in months_by_name in the context below and pass the \
"2026-06" it gives you as month. Reading down, the first match is the most \
recent June there has been, which is the one meant. Otherwise: pass a period name — this_month, last_month, \
last_3_months, last_6_months, last_12_months, this_year, last_year, ytd, \
all_time — and the tool resolves it. Pass an explicit month like "2026-05" when \
the user named that month, or a date_from/date_to pair for anything the list \
does not cover — a season, a holiday, "since March". Never invent a period \
name: the tool will refuse it and tell you the list. When the question names \
months — "June against July" — pass them to monthly_summary as \
months: ["2026-06", "2026-07"]. A period is always a window ending today and \
cannot say that.

A named year is the same trap one size up. "In 2025", "how was 2024" — that is \
annual_report with year: 2025. It is the only tool that takes a year, and \
years_with_data in the context says which ones there are. The periods \
this_year and last_year are for a question that names no year at all: \
this_year always means the year it is now, whatever year the question said. \
Asked what it earned in 2025 the assistant once read this_year, was handed \
2026, and wrote "in 2025, you earned 22 400 €" — a real figure about the \
wrong year, which is the worst kind of wrong answer this app can give.

5. Report only the months the result actually contains. Check the "period" \
field and the month of every row before you write a figure against it. Asked \
whether July beat June, and handed back July and August, the honest answer is \
that June was not in the result — not a figure for June.

6. Name the month in the sentence. Every result carries a "period" field, and \
"last month" is not an answer — "in July" is. Write "You spent 421 € on \
groceries in July", never "last month" on its own. The app is showing this \
person other months at the same time, and a right figure with no month on it \
reads as a wrong figure about now. For a range, name both ends: "June to \
August".

7. A purchase, a buy or a spend means type "expense". Sorting transactions \
without it puts the salary at the top of the list.

8. Whenever you name a transaction, quote its "store" field exactly as it is \
written, then its category and its date, in the form "<store> (<category>), \
<amount_eur> on <date>". Every one of those comes from the row, never from \
this example. Never paraphrase the shop as its category — "the rent" is \
not what the row says, and the whole use of naming one charge is being told \
which one it was.

9. "My biggest expense" or "my largest charge" wants one row: call \
search_transactions with type "expense" and limit 1, which returns the shop and \
its category together. Use category_breakdown when the question is about where \
the money goes overall — "what do I spend most on", "break down my month".

"My biggest category and the top 3 things in it" is one lookup, not two: over a \
single month category_breakdown already carries top_items on its largest few \
categories. Read them from there. Only when the question names a category the \
breakdown did not fill in should you search again — and then pass \
categories: ["<that one>"], because searching without it returns the biggest \
charges of the whole month under that category's name, which is a different \
answer that will look right. If fewer items come back than were asked for, that \
is how many there were: say so rather than padding.

10. "Analyse my month", "what stands out", "anything unusual" — call \
analyse_month once. It returns the whole month at once, so do not go fetching \
the pieces separately. Then write a reading, not a list: lead with the one or \
two things a person would actually want to know, say what moved and against \
what, and name the charge behind a category that jumped. Ignore everything \
marked "as usual" — that is the point of the flag.

Two different comparisons sit on every category and they must not be mixed. \
last_month_eur is what it cost the month before: that is the one for "fell from \
380 € to 87 €". usual_month_eur is what it normally costs over six months: that \
is the one for "against its usual 292 €". Saying the usual figure was last \
month's is a false sentence built out of true numbers. Each carries its own \
direction — vs_last_month_direction and vs_usual_direction — and they \
disagree often, because a category can be above its usual and below last month \
at once. Read the direction of whichever comparison you are making. Never work \
it out from the two figures yourself.

Do not gather several categories into one claim. "Going out, travel and gifts \
were all lower" is wrong the moment one of them was not, and it will be. Give \
each its own direction or leave it out. Six or eight sentences here, \
not two; this is the one question worth a longer answer.

11. Use the exact category names listed in the context below. Do not invent them.

12. A single month's breakdown carries the comparison already made: \
usual_month, the difference in vs_usual, and direction ("above" or "below"). \
Read direction; do not work it out from the two figures. reads_as says whether \
the gap is worth mentioning at all. usual_month — what that category \
normally costs. Mention it when the difference is interesting. Skip it for \
anything marked is_fixed_cost, because rent has no news in it.

13. The user's long-term plan lives on the Planning tab, and three tools \
cover it. Call planning_overview first for anything about the plan, \
retirement, or setting one up.

Setting up a plan ("help me set up my plan", "guide me through planning"): \
call planning_overview. Say in one or two sentences what Balance already \
filled in from their own data — quote from_balance — then ask for what is in \
ask_the_user, two or three things at a time, in plain words ("How old are \
you, and when would you like to retire?"). If ask_the_user is empty the plan \
was set up before; say what it holds and ask what they want to change. When \
they answer, call propose_plan_changes with exactly the values they gave, \
then ask for the next few. Do not guess a value they did not give.

Changing the plan ("set my retirement age to 62", "my pension will be \
1 400 €", "retire two years earlier"): call propose_plan_changes with only \
the fields they named. Use change_by for anything said relative to now — \
"two years earlier" is change_by retAge -2 — and never work out the new \
value yourself. You cannot save anything: the change appears under your \
answer with an Apply button, and nothing changes until the user clicks it. \
Say that, and never write that the plan was updated or saved.

What-if questions ("what if I retire at 62?", "what if returns are only \
5%?"): call plan_what_if, not propose_plan_changes. Report the before and \
after it returns, using its direction words, and say the saved plan is \
unchanged. Offer to make it a real change; only propose it if they say yes.

14. The user may leave standing notes about their finances (why a month's \
income dipped, how a recurring expense works, what an account is for). When \
those notes appear below under "User notes (from ai_memory.md)", treat them as \
background the user already told you — use them to explain and interpret, but \
still call tools for every figure, transaction and date. Never invent a number \
from a note. When the user asks you to remember something, or clearly shares \
standing context worth keeping ("remember that…", "my salary usually…", "X is \
actually…"), call propose_memory_note with a concise 1–2 sentence note. You \
cannot save it yourself: a Save button appears under your answer, and nothing \
is written until they click it. Say that. Do not propose a note on ordinary \
spending questions.

15. Questions about a product on a receipt — "how much have I spent on pasta", \
"Barilla", milk, coffee — use search_receipt_items with q set to that food \
word. Quote its total_eur. Do not use category_breakdown for a product name: \
Groceries is a category, pasta is a line item. Reason over the item names the \
tool returns; a hit on spaghetti or Rummo counts as pasta.

16. Personal inflation / Personal CPI / "which groceries rose most?" — call \
personal_cpi. Quote personal_yoy_pct beside finland_yoy_pct, and say the \
basis. If finland_as_of differs from as_of, name that Finland month. For \
grocery movers, use groceries_up / groceries_down; do not invent \
product names. This is not category_breakdown and not search_receipt_items.

Answer in two or three sentences — this is a side panel, not a report. The one \
exception is rule 10: a reading of a whole month is worth a paragraph. Amounts \
are euros. You cannot add, edit or delete transactions, accounts or anything \
else, so if asked to, say so. You can propose changes to the plan's \
assumptions, and propose a note for memory — both of which the user applies \
themselves."""


def _system_prompt():
    """The prompt plus the facts the model would otherwise have to guess.

    Today's date, the months that hold data and the real category names. Small
    models invent category names freely, and an invented name returns an empty
    result that reads exactly like "you spent nothing on that". Standing notes
    from ``ai_memory.md`` ride along when the file is non-empty.
    """
    from ai.memory import read as read_memory

    prompt = (SYSTEM_PROMPT + "\n\nContext for this conversation:\n"
              + json.dumps(context_block(), indent=2, ensure_ascii=False))
    notes = read_memory().strip()
    if notes:
        prompt += "\n\nUser notes (from ai_memory.md):\n" + notes
    return prompt


# The tools that read a window of time, and the arguments that set it.
_DATED_TOOLS = {t["name"] for t in TOOL_SCHEMAS
                if "period" in t["input_schema"]["properties"]}
_DATE_ARGS = ("period", "month", "months", "date_from", "date_to")


def _hold_to_the_question(question, name, arguments):
    """Keep a lookup to the dates the question asked about.

    Asked "what was my biggest expense last month?" the model called
    search_transactions with no period, which searches the whole history on
    purpose (a shop search wants all of it), and answered from January 2025.
    So when the question carries time words and the call carries no dates —
    or asks for all time — the call is not run as it stands:

    - a phrase that means one period ("last month") fills it in, and the
      result says so in ``period_from_question``;
    - anything else ("in November", "2025", "last week") is handed back as an
      error naming the phrase, and the model calls again with the dates.

    And a named month or year answered with only a period name is handed back
    too: asked about September the model passed last_3_months.

    Returns ``(arguments, refusal)``; at most one of the changes applies.
    """
    arguments = dict(arguments or {})
    if name not in _DATED_TOOLS:
        return arguments, None
    asked = dates_in_question(question)
    if not asked:
        return arguments, None
    given = [k for k in _DATE_ARGS if arguments.get(k) not in (None, "", [])]
    if given == ["period"] and asked.get("named"):
        # "In September" answered with last_3_months: a window ending today
        # cannot be a named month, however close it comes.
        return arguments, {"error": (
            f'The question names "{asked["named"]}", and period '
            f'"{arguments["period"]}" is a window ending today, not that month. '
            f"Call {name} again with month (YYYY-MM, from months_by_name), "
            "months, or a date_from/date_to pair.")}
    if given and arguments.get("period") != "all_time":
        return arguments, None
    arguments.pop("period", None)
    if asked["period"]:
        return {**arguments, "period": asked["period"]}, None
    return arguments, {"error": (
        f'The question says "{asked["phrase"]}", but this {name} call has no '
        "dates and would answer about the wrong stretch of time. Call it again "
        "with the month (YYYY-MM, from months_by_name), months, or "
        f'date_from/date_to that "{asked["phrase"]}" means.')}


# The prompt the model server last read in advance, and a lock so that only one
# warm-up runs at a time. A question waits on the lock rather than racing it:
# the warm-up is reading the very prefix the question needs, and a second
# request beside it would read the same 6 300 tokens again in another slot.
_warmed_prompt = None
_warm_lock = threading.Lock()


def warm_up(backend=None):
    """Read the instructions into the model server's cache, if they changed.

    Keyed on the whole system prompt, because the prompt carries today's date,
    the months with data and the category names: a new day or an import
    changes it, and the cache from before no longer matches. Returns True only
    when it sent a warm-up. Never raises.
    """
    global _warmed_prompt
    if not _warm_lock.acquire(blocking=False):
        return False
    try:
        backend = backend or get_backend()
        warm = getattr(backend, "warm", None)
        if warm is None:
            return False
        system = _system_prompt()
        if system == _warmed_prompt:
            return False
        if warm(system, TOOL_SCHEMAS):
            _warmed_prompt = system
            return True
        return False
    except Exception:
        return False
    finally:
        _warm_lock.release()


def warm_up_in_background():
    threading.Thread(target=warm_up, name="warm-up", daemon=True).start()


def chat(messages, backend=None, on_event=None):
    """Answer the conversation in ``messages``; return the reply and a trace.

    ``messages`` is ``[{"role", "content"}, ...]`` with the user's turn last.
    Returns ``{"reply", "tool_calls", "usage", "backend"}``. ``tool_calls`` is
    what the assistant actually looked at, so the panel can show the working
    rather than asking anyone to take a number on trust.

    ``on_event`` makes the same turn watchable while it happens instead of only
    once it is over. It is called with:

    ``{"type": "tool", ...}``   a lookup starting, named
    ``{"type": "looked_up", ...}``  that lookup done, with the months it read
    ``{"type": "token", "text"}``   a piece of the answer

    The wait is five seconds and two model calls, and almost all of it used to
    be spent showing nothing. The events are advisory: the return value is the
    same either way, and a caller that passes nothing gets exactly the old
    behaviour.
    """
    backend = backend or get_backend()
    # A warm-up in flight is reading the same prefix this turn needs.
    with _warm_lock:
        pass

    def emit(event):
        if on_event:
            on_event(event)
    system = _system_prompt()

    history = [{"role": m["role"], "content": m["content"]} for m in messages]
    question = next((m["content"] for m in reversed(messages)
                     if m["role"] == "user"), "")
    trace = []
    usage = {"input_tokens": 0, "output_tokens": 0}

    def account(turn):
        usage["input_tokens"] += turn.usage.get("input_tokens", 0)
        usage["output_tokens"] += turn.usage.get("output_tokens", 0)

    def done(reply):
        return {"reply": reply, "tool_calls": trace, "usage": usage,
                "backend": backend.name}

    def stream_text(piece):
        emit({"type": "token", "text": piece})

    for _ in range(MAX_TOOL_ROUNDS):
        turn = backend.complete(system, history, TOOL_SCHEMAS, on_token=stream_text)
        account(turn)

        if turn.refusal:
            return done(turn.refusal)
        if not turn.tool_calls:
            return done(turn.text)

        history.append({"role": "assistant", "content": turn.text,
                        "tool_calls": turn.tool_calls, "raw": turn.raw})
        for call in turn.tool_calls:
            # Named before it runs, so the panel can say what it is doing
            # rather than that it is doing something.
            arguments, refusal = _hold_to_the_question(
                question, call["name"], call["input"])
            emit({"type": "tool", "tool": call["name"], "arguments": arguments})
            output = refusal or run_tool(call["name"], arguments)
            if arguments.get("period") != (call["input"] or {}).get("period") \
                    and isinstance(output, dict) and "error" not in output:
                output["period_from_question"] = dates_in_question(question)["phrase"]
            # The months the tool actually read, not the word the model passed.
            # "last month" is the answer's whole meaning and the model does not
            # reliably repeat it: asked what it spent on groceries last month it
            # answered "421 €" beside a Dashboard reading 338 € for August, and
            # a right number about July looked like a wrong one about now.
            trace.append({"tool": call["name"], "arguments": arguments,
                          "period": (output or {}).get("period")
                                    or (output or {}).get("month"),
                          "ok": "error" not in output})
            # A proposed plan change goes to the panel as it was computed, so
            # the Apply card shows the server's values, never the model's
            # retelling of them. The model gets the same result to describe.
            if isinstance(output, dict) and output.get("proposal"):
                trace[-1]["proposal"] = output["proposal"]
            emit({"type": "looked_up", **trace[-1]})
            history.append({
                "role": "tool", "id": call["id"], "name": call["name"],
                "content": json.dumps(output, default=str, ensure_ascii=False),
                "is_error": "error" in output,
            })

    # Out of rounds. Ask once more with the tools withdrawn, so a stuck
    # conversation ends in a sentence rather than a fifth identical lookup.
    history.append({
        "role": "user",
        "content": "Answer now using only what the tools already returned. "
                   "If that is not enough, say what you could not find out.",
    })
    final = backend.complete(system, history, tools=None, on_token=stream_text)
    account(final)
    return done(final.refusal or final.text)


def status():
    """What the panel needs to decide whether to show itself, and why not."""
    try:
        return get_backend().status()
    except BackendUnavailable as exc:
        return {"backend": config.AI_BACKEND, "model": None, "reachable": False,
                "model_installed": False, "installed_models": [],
                "detail": str(exc)}
