"""Branching: steps and stages that apply only when an earlier answer says so (conditions.py), and that a step left out
behaves like a skipped one everywhere: portal, finishing, reminders, change notices, AIOS, Voicent-App, the Tasks page."""
import pathlib

import pytest
from sqlalchemy import select

from app import aios_sync, changes, conditions, models as m, nudges, provision
from app.templates import loader
from tests.helpers4 import make_world, token_in

OUT, IN = "Outbound", "Inbound"
FORM = {"fields": [{"key": "name", "label": "Name", "type": "text"}]}
PICK = {"fields": [{"key": "agents", "label": "Which agents?", "type": "multiselect", "required": True, "options": [OUT, IN]},
                   {"key": "note", "label": "Anything else?", "type": "text"}]}


def when(*options, step="pick", field="agents"):
    return {"step": step, "field": field, "any_of": list(options)}


DOC = {
    "name": "Branching", "slug": "branching", "layout": "checklist",
    "sections": [
        {"key": "setup", "title": "Setup", "signoff": False},
        {"key": "outbound", "title": "Outbound agent", "signoff": False, "show_if": when(OUT)},
        {"key": "inbound", "title": "Inbound agent", "signoff": False, "show_if": when(IN)},
        {"key": "launch", "title": "Launch", "signoff": False},
    ],
    "steps": [
        {"key": "pick", "type": "form", "title": "Pick agents", "section": "setup", "assignee_role": "owner", "config": PICK},
        {"key": "out_flow", "type": "form", "title": "Outbound flow", "section": "outbound", "assignee_role": "owner", "config": FORM},
        {"key": "in_flow", "type": "form", "title": "Inbound flow", "section": "inbound", "assignee_role": "owner", "config": FORM},
        {"key": "in_team", "type": "task", "title": "Wire the inbound number", "section": "inbound", "config": {"audience": "team"}},
        {"key": "golive_out", "type": "form", "title": "Outbound go-live", "section": "launch", "assignee_role": "owner", "config": FORM, "show_if": when(OUT)},
        {"key": "wrap", "type": "form", "title": "Wrap up", "section": "launch", "assignee_role": "owner", "config": FORM},
    ],
}


@pytest.fixture()
def w():
    world, client = make_world()
    with client:
        yield world


def portal(w, links, who="Pat Owner"):
    tok = w.api.post("/api/portal/exchange", json={"token": token_in(links[who]["url"])}).json()["session"]
    return {"Authorization": f"Bearer {tok}"}


def pick(w, oid, *agents):
    r = w.api.put(f"/api/onboardings/{oid}/steps/pick", json={"data": {"answers": {"agents": list(agents)}}})
    assert r.status_code == 200, r.text


def answer(w, oid, key, name="x"):
    r = w.api.put(f"/api/onboardings/{oid}/steps/{key}", json={"data": {"answers": {"name": name}}})
    assert r.status_code == 200, r.text


def detail(w, oid):
    return w.api.get(f"/api/onboardings/{oid}").json()


def steps_by_key(d):
    return {s["key"]: s for s in d["steps"]}


# ---------------------------------------------------------------- checking a template

def problems_with(**changes_):
    doc = {**DOC, **changes_}
    return loader.validate_document(doc)


def test_a_valid_branching_template_is_accepted_and_keeps_its_conditions():
    d = loader.check(DOC)
    assert d["sections"][1]["show_if"] == when(OUT) and d["sections"][0]["show_if"] is None
    assert d["steps"][4]["show_if"] == when(OUT) and d["steps"][0]["show_if"] is None


@pytest.mark.parametrize("cond, expect", [
    (when(OUT, step="nope"), "'nope' isn't a step"),
    (when(OUT, field="nope"), "has no question 'nope'"),
    (when(OUT, field="note"), "must be a pick-one or pick-several question"),
    (when("Hybrid"), "has no option “Hybrid”"),
    (when(OUT, step="out_flow", field="name"), "must be a pick-one or pick-several question"),
    ({"step": "pick", "field": "agents", "any_of": []}, "should be non-empty"),
])
def test_a_condition_must_point_at_a_real_pick_question_and_option(cond, expect):
    steps = [dict(s) for s in DOC["steps"]]
    steps[-1] = {**steps[-1], "show_if": cond}
    problems = problems_with(steps=steps)
    assert any(expect in p for p in problems), problems


def test_a_condition_must_point_at_something_earlier_so_there_are_no_loops():
    steps = [dict(s) for s in DOC["steps"]]
    steps[0] = {**steps[0], "show_if": when(OUT, step="golive_out", field="name")}  # pick depends on a later step
    assert any("isn't a form" in p or "pick-one" in p or "earlier" in p for p in problems_with(steps=steps))
    steps = [dict(s) for s in DOC["steps"]]
    steps[0] = {**steps[0], "show_if": when(OUT)}  # depends on itself
    assert any("must come earlier" in p for p in problems_with(steps=steps))
    sections = [dict(s) for s in DOC["sections"]]
    sections[0] = {**sections[0], "show_if": when(OUT)}  # a stage depending on its own step
    assert any("sections[0]" in p and "must come earlier" in p for p in problems_with(sections=sections))
    sections = [dict(s) for s in DOC["sections"]]
    sections[0] = {**sections[0], "show_if": {"step": "pick"}}
    assert any("sections[0]" in p for p in problems_with(sections=sections))  # shape is checked too


def test_the_voice_agent_preset_branches_on_the_agents_picked():
    d = loader.check(loader.parse_yaml(pathlib.Path(loader.PRESET_DIR / "voice-agent-kickoff.yaml").read_text()))
    field = next(f for f in d["steps"][1]["config"]["fields"] if f["key"] == "solutions")
    out, inb = field["options"]
    client = lambda h: {s["key"] for s in d["steps"] if s["visibility"] == "client" and s["key"] not in h}  # noqa: E731
    only_out = client(conditions.evaluate(d, {"project_setup": {"solutions": [out]}}))
    only_in = client(conditions.evaluate(d, {"project_setup": {"solutions": [inb]}}))
    both = client(conditions.evaluate(d, {"project_setup": {"solutions": [out, inb]}}))
    assert "out_greeting" in only_out and "in_greeting" not in only_out and "go_live_outbound" in only_out and "go_live_inbound" not in only_out
    assert "in_greeting" in only_in and "out_greeting" not in only_in and "flow_approval_inbound" in only_in
    assert both == only_out | only_in
    shared = {"twilio_profile", "crm_integration", "project_setup", "knowledge_base"}
    assert shared <= only_out and shared <= only_in  # business details are asked once, whatever is picked


# ---------------------------------------------------------------- working it out

def test_waiting_until_answered_then_needed_or_not_and_branches_nest():
    doc = loader.check({**DOC, "steps": DOC["steps"] + [
        {"key": "deeper", "type": "form", "title": "Deeper", "section": "launch", "config": PICK, "show_if": when(IN)},
        {"key": "deepest", "type": "form", "title": "Deepest", "section": "launch", "config": FORM, "show_if": when(OUT, step="deeper")},
    ]})
    h = conditions.evaluate(doc, {"pick": None})
    assert {k: v.kind for k, v in h.items()} == {"out_flow": "waiting", "in_flow": "waiting", "in_team": "waiting", "golive_out": "waiting",
                                                 "deeper": "waiting", "deepest": "waiting"}
    assert h["out_flow"].reason == "Waiting for “Pick agents” to be answered."
    h = conditions.evaluate(doc, {"pick": {"agents": [OUT]}})
    assert set(h) == {"in_flow", "in_team", "deeper", "deepest"} and h["in_flow"].kind == "not_needed"
    assert h["in_flow"].reason == "Shown only when “Which agents?” is “Inbound”."
    assert h["deepest"].kind == "not_needed"  # what depends on a step that isn't needed isn't needed either
    h = conditions.evaluate(doc, {"pick": {"agents": [OUT, IN]}, "deeper": {"agents": [IN]}})
    assert set(h) == {"deepest"}
    assert conditions.evaluate(doc, {"pick": {}})["out_flow"].kind == "not_needed"  # answered (or skipped) with nothing picked


# ---------------------------------------------------------------- the portal

def test_the_client_sees_only_what_applies_and_is_told_more_comes_after_their_answer(w):
    _, oid, links = w.live(doc=DOC)
    s = portal(w, links)
    view = w.api.get("/api/portal/onboarding", headers=s).json()
    assert [x["key"] for x in view["steps"]] == ["pick", "wrap"]
    assert [x["key"] for x in view["stages"]] == ["setup", "launch"]
    assert view["more_steps_after"] == ["Pick agents"]
    assert "Outbound flow" not in str(view) and "Outbound agent" not in str(view) and "Inbound flow" not in str(view)
    assert view["progress"] == {"done": 0, "total": 2}
    # a step that doesn't apply is the same 404 as one that doesn't exist
    assert w.api.put("/api/portal/steps/out_flow", json={"data": {"answers": {"name": "x"}}}, headers=s).status_code == 404
    assert w.api.get("/api/portal/steps/out_flow", headers=s).status_code in (404, 405)

    r = w.api.put("/api/portal/steps/pick", json={"data": {"answers": {"agents": [OUT]}}}, headers=s)
    assert r.status_code == 200, r.text
    view = w.api.get("/api/portal/onboarding", headers=s).json()
    assert [x["key"] for x in view["steps"]] == ["pick", "out_flow", "golive_out", "wrap"]
    assert [x["key"] for x in view["stages"]] == ["setup", "outbound", "launch"]
    assert view["more_steps_after"] == [] and "Inbound flow" not in str(view) and "Inbound agent" not in str(view)
    assert w.api.put("/api/portal/steps/out_flow", json={"data": {"answers": {"name": "x"}}}, headers=s).status_code == 200
    assert w.api.put("/api/portal/steps/in_flow", json={"data": {"answers": {"name": "x"}}}, headers=s).status_code == 404


def test_the_hint_never_points_at_internal_steps(w):
    doc = {**DOC, "steps": [s for s in DOC["steps"] if s["key"] in ("pick", "in_team", "wrap")]}
    doc["sections"] = [s for s in DOC["sections"] if s["key"] != "outbound"]
    _, oid, links = w.live(doc=doc)
    view = w.api.get("/api/portal/onboarding", headers=portal(w, links)).json()
    assert view["more_steps_after"] == []  # only a team step waits on that answer


# ---------------------------------------------------------------- the team's view and finishing

def test_the_team_sees_every_step_with_why_one_doesnt_apply_and_progress_counts_only_what_applies(w):
    _, oid, _ = w.live(doc=DOC)
    pick(w, oid, OUT)
    d = detail(w, oid)
    s = steps_by_key(d)
    assert set(s) == {x["key"] for x in DOC["steps"]}
    assert s["out_flow"]["applies"] and s["out_flow"]["not_applicable"] is None
    assert not s["in_flow"]["applies"] and s["in_flow"]["not_applicable"] == {"kind": "not_needed", "reason": "Shown only when “Which agents?” is “Inbound”."}
    assert s["in_flow"]["conditions"] == [when(IN)] and s["golive_out"]["conditions"] == [when(OUT)]
    assert [x["key"] for x in d["stages"]] == ["setup", "outbound", "launch"]
    assert d["progress"] == {"done": 1, "total": 4}


def test_it_finishes_when_everything_that_applies_is_done_and_reopens_if_the_answer_brings_more_in(w):
    _, oid, _ = w.live(doc=DOC)
    pick(w, oid, OUT)
    for k in ("out_flow", "golive_out", "wrap"):
        answer(w, oid, k)
    assert detail(w, oid)["status"] == "completed"  # the inbound steps never applied
    assert w.api.post(f"/api/onboardings/{oid}/steps/pick/reopen").status_code == 200
    pick(w, oid, OUT, IN)
    d = detail(w, oid)
    assert d["status"] == "active" and steps_by_key(d)["in_flow"]["applies"]


def test_changing_the_answer_keeps_what_was_given_and_records_which_steps_changed(w):
    _, oid, _ = w.live(doc=DOC)
    pick(w, oid, OUT)
    answer(w, oid, "out_flow", "kept")
    pick(w, oid, IN)
    s = steps_by_key(detail(w, oid))
    assert not s["out_flow"]["applies"] and s["out_flow"]["response"]["data"] == {"answers": {"name": "kept"}}
    assert s["in_flow"]["applies"]
    events = w.api.get(f"/api/onboardings/{oid}/activity").json()
    branch = [e for e in events if e["action"] == "onboarding.branch_changed"]
    assert branch[0]["summary"] == ("That answer changed which steps apply; now needed: “Inbound flow”, “Wire the inbound number”; "
                                    "no longer needed: “Outbound flow”, “Outbound go-live”.")
    assert branch[0]["actor_kind"] == "system" and len(branch) == 2  # once when it was first answered, once now
    pick(w, oid, IN)
    assert len([e for e in w.api.get(f"/api/onboardings/{oid}/activity").json() if e["action"] == "onboarding.branch_changed"]) == 2


def test_skipping_the_deciding_step_leaves_its_branches_out(w):
    _, oid, _ = w.live(doc=DOC)
    assert w.api.post(f"/api/onboardings/{oid}/steps/pick/skip").status_code == 200
    s = steps_by_key(detail(w, oid))
    assert not s["out_flow"]["applies"] and s["out_flow"]["not_applicable"]["kind"] == "not_needed"
    answer(w, oid, "wrap")
    assert detail(w, oid)["status"] == "completed"


def test_the_tasks_page_leaves_out_team_steps_that_dont_apply(w):
    _, oid, _ = w.live(doc=DOC)
    pick(w, oid, OUT)
    assert [t["key"] for t in w.api.get("/api/tasks/in-onboardings").json()] == []
    pick(w, oid, IN)
    assert [t["key"] for t in w.api.get("/api/tasks/in-onboardings").json()] == ["in_team"]


# ---------------------------------------------------------------- reminders and notices

def test_nobody_is_reminded_about_a_step_that_doesnt_apply(w):
    _, oid, _ = w.live(doc=DOC)
    pick(w, oid, OUT)
    with w.sm() as db:
        ob = db.get(m.Onboarding, oid)
        pat = db.scalar(select(m.Contact).where(m.Contact.name == "Pat Owner"))
        assert [s.key for s in nudges.open_steps(ob, pat, pat)] == ["out_flow", "golive_out", "wrap"]


def test_a_change_notice_is_about_our_edits_never_the_clients_own_answer():
    doc = loader.check(DOC)
    hidden_then = conditions.evaluate(doc, {"pick": None}).keys()
    before = changes.snapshot(doc, set(hidden_then))
    hidden_now = set(conditions.evaluate(doc, {"pick": {"agents": [OUT]}}))
    assert changes.is_empty(changes.diff(before, changes.snapshot(doc, hidden_now)))  # their answer brought steps in: not news

    edited = {**doc, "steps": [dict(s) for s in doc["steps"]]}
    edited["steps"][1]["title"] = "Outbound flow, renamed"  # a step they can't see yet: still not news
    edited["steps"][5]["title"] = "Wrap it up"  # one they can see
    d = changes.diff(before, changes.snapshot(edited, set(hidden_then)))
    assert d == {"added": [], "removed": [], "changed": ["Wrap it up"], "reordered": False}

    edited = {**doc, "steps": [dict(s) for s in doc["steps"]]}
    edited["steps"][4]["show_if"] = None  # we made "Outbound go-live" apply to everyone: that is news
    d = changes.diff(before, changes.snapshot(edited, set(hidden_then) - {"golive_out"}))
    assert d["added"] == ["Outbound go-live"]
    seen = changes.snapshot(edited, set(hidden_then) - {"golive_out"})
    d = changes.diff(seen, changes.snapshot(doc, set(hidden_then)))
    assert d["removed"] == ["Outbound go-live"]  # and so is taking it back


def test_snapshots_from_before_branching_read_the_same():
    plain = {k: v for k, v in DOC.items() if k != "sections"} | {"steps": [{k: v for k, v in s.items() if k not in ("show_if", "section")} for s in DOC["steps"]]}
    rows = changes.snapshot(loader.check(plain))
    assert all("hidden" not in r for r in rows)


# ---------------------------------------------------------------- what leaves

def test_aios_gets_tasks_only_for_steps_that_apply_and_closes_and_reopens_them_as_the_answer_changes(w):
    _, oid, _ = w.live(doc=DOC)
    sync = lambda: aios_sync.sync_onboarding(w.sm, w.settings, w.get(oid).org_id, oid, w.app.state.aios)  # noqa: E731
    pick(w, oid, OUT)
    sync()
    links = lambda: {t["link"].rsplit("#", 1)[1]: t for t in w.aios.tasks.values()}  # noqa: E731
    t = links()
    assert "step-out_flow" in t and "step-in_flow" not in t and "step-in_team" not in t
    pick(w, oid, IN)
    sync()
    t = links()
    assert t["step-out_flow"]["status"] == "done" and t["step-out_flow"]["title"].startswith("(Not needed)")
    assert t["step-in_flow"]["status"] == "todo" and "step-in_team" in t
    pick(w, oid, OUT)
    sync()
    t = links()
    assert t["step-out_flow"]["status"] != "done" and t["step-out_flow"]["title"] == "[Outbound agent] Waiting on client: Outbound flow"
    assert t["step-in_flow"]["title"].startswith("(Not needed)")
    n = len(w.aios.tasks)
    assert sync().changes == 0 and len(w.aios.tasks) == n  # settled


def test_voicent_app_never_gets_answers_from_a_branch_that_no_longer_applies(w):
    _, oid, _ = w.live(doc=DOC)
    pick(w, oid, OUT)
    answer(w, oid, "out_flow", "outbound answer")
    pick(w, oid, IN)
    answer(w, oid, "in_flow", "inbound answer")
    with w.sm() as db:
        payload = provision.build_payload(db, w.settings, db.get(m.Onboarding, oid), m.now())
    assert "in_flow" in payload["answers"] and "out_flow" not in payload["answers"]
    assert "outbound answer" not in str(payload)
