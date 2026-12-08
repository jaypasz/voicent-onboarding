"""Branching: steps and stages that apply only when an earlier answer says so.

A step or a stage (a section) may carry `show_if: {step, field, any_of}`: it applies only when the latest answer to that form
question (a pick-one or pick-several question) includes one of the listed options. A step in a stage with a condition carries
both. Whether something applies is worked out from the answers every time, never stored, so changing an answer changes the
branch at once and the answers already given to a branch that no longer applies are kept, just set aside.

A step that doesn't apply is treated like a skipped one everywhere that matters: the client never sees it, nobody is reminded
about it, it doesn't hold up a stage's sign-off or the end of the onboarding, its AIOS task is closed, and its answers don't go
to Voicent-App. Our team still sees it, marked as not needed, with the reason.

Two reasons a step doesn't apply: `waiting` (the question deciding it hasn't been answered yet) and `not_needed` (it was, and
the answer leaves this step out). A condition on a question whose own step doesn't apply never holds, so branches nest safely.
A condition must point at a question that comes earlier in the flow (checked when the template is saved), so there are no loops.
"""
from __future__ import annotations

from dataclasses import dataclass

from . import models as m

WAITING, NOT_NEEDED = "waiting", "not_needed"


@dataclass(frozen=True)
class Hidden:
    kind: str  # WAITING or NOT_NEEDED
    reason: str  # our own words for the team: titles and options we wrote, never an answer's free text


def conditions_of(doc: dict, step_doc: dict) -> list[dict]:
    """A step's own condition and its stage's, in that order of checking (the stage's first)."""
    out = []
    sec = next((s for s in doc.get("sections", []) if s["key"] == step_doc.get("section")), None)
    if sec and sec.get("show_if"):
        out.append(sec["show_if"])
    if step_doc.get("show_if"):
        out.append(step_doc["show_if"])
    return out


def _ordered(doc: dict) -> list[dict]:
    """Document steps in the order the flow is worked through: stage order, then their own order; loose steps last."""
    rank = {sec["key"]: i for i, sec in enumerate(doc.get("sections", []))}
    return [d for _, d in sorted(enumerate(doc.get("steps", [])), key=lambda x: (rank.get(x[1].get("section"), len(rank)), x[0]))]


def _picked(response_data) -> dict:
    return (response_data or {}).get("answers") or {} if isinstance(response_data, dict) else {}


def evaluate(doc: dict, answers: dict[str, dict | None]) -> dict[str, Hidden]:
    """Which steps don't apply, with why. `answers` maps a step key to its latest form answers (None when it has no answer)."""
    titles = {d["key"]: d.get("title", d["key"]) for d in doc.get("steps", [])}
    hidden: dict[str, Hidden] = {}
    for d in _ordered(doc):
        for cond in conditions_of(doc, d):
            source = cond.get("step")
            source_title = titles.get(source, source)
            if source in hidden:
                hidden[d["key"]] = Hidden(hidden[source].kind, f"It depends on “{source_title}”, which isn't needed either." if hidden[source].kind == NOT_NEEDED
                                          else f"Waiting for “{source_title}” to be answered.")
                break
            got = answers.get(source)
            if got is None:
                hidden[d["key"]] = Hidden(WAITING, f"Waiting for “{source_title}” to be answered.")
                break
            value = got.get(cond.get("field"))
            values = value if isinstance(value, list) else [value] if isinstance(value, str) else []
            wanted = cond.get("any_of") or []
            if not set(values) & set(wanted):
                label = _field_label(doc, source, cond.get("field"))
                hidden[d["key"]] = Hidden(NOT_NEEDED, f"Shown only when “{label}” is {_either(wanted)}.")
                break
    return hidden


def _field_label(doc: dict, step_key: str, field_key: str) -> str:
    sd = next((d for d in doc.get("steps", []) if d["key"] == step_key), {})
    f = next((f for f in (sd.get("config") or {}).get("fields", []) if f.get("key") == field_key), None)
    return f["label"] if f else field_key


def _either(options: list[str]) -> str:
    quoted = [f"“{o}”" for o in options]
    return quoted[0] if len(quoted) == 1 else ", ".join(quoted[:-1]) + f" or {quoted[-1]}"


def latest_answers(ob: m.Onboarding) -> dict[str, dict | None]:
    """The latest form answers of each step that something depends on. A skipped step counts as answered with nothing picked."""
    sources = {c["step"] for d in ob.document.get("steps", []) for c in conditions_of(ob.document, d)}
    out: dict[str, dict | None] = {}
    for s in ob.steps:
        if s.key in sources:
            last = s.responses[-1] if s.responses else None
            out[s.key] = {} if s.status == "skipped" else _picked(last.data) if last else None
    return out


def hidden(ob: m.Onboarding) -> dict[str, Hidden]:
    """The steps of this onboarding that don't apply right now, with why."""
    doc = ob.document or {}
    if not any(conditions_of(doc, d) for d in doc.get("steps", [])):
        return {}  # the usual case: nothing branches
    return evaluate(doc, latest_answers(ob))


def hidden_keys(ob: m.Onboarding) -> set[str]:
    return set(hidden(ob))


def live_steps(ob: m.Onboarding) -> list[m.Step]:
    """The steps that apply to this client now."""
    out = hidden_keys(ob)
    return [s for s in ob.steps if s.key not in out]


# ---------------------------------------------------------------- checking a template

PICKS = ("select", "multiselect")


def problems(doc: dict) -> list[str]:
    """Every condition must point at an earlier pick-one or pick-several question and name options it really has.
    Run after the document's shape and step configs have been checked."""
    out: list[str] = []
    steps = {d["key"]: d for d in doc.get("steps", [])}
    order = {d["key"]: i for i, d in enumerate(_ordered(doc))}
    rank = {sec["key"]: i for i, sec in enumerate(doc.get("sections", []))}

    def check(where: str, cond: dict, before) -> None:
        src = steps.get(cond["step"])
        if src is None:
            out.append(f"{where}.show_if.step: '{cond['step']}' isn't a step in this template.")
            return
        if src["type"] != "form":
            out.append(f"{where}.show_if.step: '{src['title']}' isn't a form, so there is no answer to branch on.")
            return
        field = next((f for f in (src.get("config") or {}).get("fields", []) if f.get("key") == cond["field"]), None)
        if field is None:
            out.append(f"{where}.show_if.field: '{src['title']}' has no question '{cond['field']}'.")
            return
        if field["type"] not in PICKS:
            out.append(f"{where}.show_if.field: “{field['label']}” must be a pick-one or pick-several question to branch on.")
            return
        unknown = [o for o in cond["any_of"] if o not in field.get("options", [])]
        if unknown:
            out.append(f"{where}.show_if.any_of: “{field['label']}” has no option {_either(unknown)}.")
        if not before(src):
            out.append(f"{where}.show_if.step: '{src['title']}' must come earlier in the flow than what depends on it.")

    for i, sec in enumerate(doc.get("sections", [])):
        if sec.get("show_if"):
            check(f"sections[{i}] ('{sec['key']}')", sec["show_if"], lambda src, k=sec["key"]: rank.get(src.get("section"), len(rank)) < rank[k])
    for i, d in enumerate(doc.get("steps", [])):
        if d.get("show_if"):
            check(f"steps[{i}] ('{d['key']}')", d["show_if"], lambda src, k=d["key"]: order[src["key"]] < order[k])
    return out
