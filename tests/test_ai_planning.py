"""Balance AI and the Planning tab.

The assistant may read the plan, run a what-if on a copy of it, and draft a
change — never save one. These hold that line: a what-if and a proposal leave
the stored plan exactly as it was, a proposal carries the server's own values
for the panel's Apply card, and arithmetic ("two years earlier") happens here,
not in the model.
"""

import pytest

from ai import chat as ai_chat
from ai import tools as ai_tools
from test_chat import FakeBackend, _calls, _says


PLAN_ASK = [{"role": "user", "content": "Help me set up my plan"}]


def _stored(client):
    return client.get("/api/planning").get_json()["plan"]


@pytest.fixture
def saved_plan(client):
    """A plan saved the way the Planning tab saves one."""
    defaults = client.get("/api/planning").get_json()["defaults"]
    # A test database has no transactions, so the "today" figures are written
    # in: with no income and no savings the projection is flat at zero and no
    # what-if could move it.
    assumptions = dict(defaults, age=27, retAge=67, endAge=90, retPre=6.0, pension=0,
                       income=3000, expenses=2000, rent=600, startInv=10000)
    plan = {"scenarios": [{"name": "Base plan", "assumptions": assumptions, "events": []}],
            "current": 0, "unit": "real", "compare": False}
    assert client.put("/api/planning", json=plan).status_code == 200
    return client


def test_overview_before_any_plan_asks_for_what_balance_cannot_know(client):
    out = ai_tools.run_tool("planning_overview", {})
    assert out["saved"] is False
    assert {f["field"] for f in out["ask_the_user"]} == {"age", "retAge", "pension", "pensionAge"}
    assert set(out["from_balance"]) >= {"income_eur", "spending_eur", "rent_eur", "net_worth_eur"}
    sources = {f["field"]: f["source"] for f in out["fields"]}
    assert sources["income"] == "balance" and sources["age"] == "you"
    assert out["outcome"]["net_worth_at_retirement_eur"].endswith("€")


def test_overview_of_a_saved_plan_asks_nothing(saved_plan):
    out = ai_tools.run_tool("planning_overview", {})
    assert out["saved"] is True and out["ask_the_user"] == []
    ages = {f["field"]: f["value"] for f in out["fields"]}
    assert ages["age"] == 27 and ages["retAge"] == 67


def test_what_if_runs_the_projection_and_saves_nothing(saved_plan):
    before = _stored(saved_plan)
    out = ai_tools.run_tool("plan_what_if", {"change_by": {"retAge": -2}})
    assert "error" not in out
    assert out["changes"] == [{"field": "retAge", "label": "Retirement age", "unit": "years",
                               "from": 67, "to": 65, "from_text": "67 years", "to_text": "65 years"}]
    nw = out["comparison"]["net_worth_at_retirement"]
    assert nw["direction"] == "lower"           # two fewer years of saving and growth
    assert out["comparison"]["retirement_year"]["after"] == out["comparison"]["retirement_year"]["before"] - 2
    assert "proposal" not in out                 # a what-if is never offered as a change
    assert _stored(saved_plan) == before


def test_proposal_carries_exact_changes_and_saves_nothing(saved_plan):
    before = _stored(saved_plan)
    out = ai_tools.run_tool("propose_plan_changes", {"set": {"retPre": "6,5", "pension": 1400}})
    assert "error" not in out
    changes = {c["field"]: (c["from"], c["to"], c["to_text"]) for c in out["proposal"]["changes"]}
    assert changes == {"retPre": (6.0, 6.5, "6.5 %"), "pension": (0, 1400, ai_tools._eur(1400))}
    assert _stored(saved_plan) == before


@pytest.mark.parametrize("args, message", [
    ({"set": {"retAge": 20}}, "above current age"),
    ({"set": {"swr": 99}}, "out of range"),
    ({"set": {"salary": 5000}}, "No plan field"),
    ({"set": {"retPre": "lots"}}, "not a number"),
    ({"set": {"retAge": 67}}, "nothing to change"),
])
def test_a_proposal_that_cannot_be_made_is_refused_with_the_reason(saved_plan, args, message):
    out = ai_tools.run_tool("propose_plan_changes", args)
    assert message in out["error"]
    assert "proposal" not in out


def test_the_loop_hands_the_proposal_to_the_panel(saved_plan):
    backend = FakeBackend([
        _calls(("propose_plan_changes", {"change_by": {"retAge": -2}})),
        _says("Here is the change — click Apply to save it."),
    ])
    result = ai_chat.chat([{"role": "user", "content": "Retire two years earlier"}], backend=backend)
    call = result["tool_calls"][0]
    assert call["ok"] is True
    assert call["proposal"]["changes"][0]["field"] == "retAge"
    assert call["proposal"]["changes"][0]["to"] == 65
    # Still nothing saved: the panel's Apply is the only writer.
    assert _stored(saved_plan)["scenarios"][0]["assumptions"]["retAge"] == 67


def test_applying_a_proposal_saves_through_the_planning_route(saved_plan):
    """What the panel's Apply does: the proposal's values, PUT as a plan."""
    out = ai_tools.run_tool("propose_plan_changes", {"set": {"retAge": 62}})
    plan = _stored(saved_plan)
    for change in out["proposal"]["changes"]:
        plan["scenarios"][plan["current"]]["assumptions"][change["field"]] = change["to"]
    assert saved_plan.put("/api/planning", json=plan).status_code == 200
    assert _stored(saved_plan)["scenarios"][0]["assumptions"]["retAge"] == 62


def test_the_prompt_tells_the_model_it_cannot_save():
    prompt = ai_chat.SYSTEM_PROMPT
    assert "propose_plan_changes" in prompt and "plan_what_if" in prompt
    assert "never write that the plan was updated or saved" in prompt
