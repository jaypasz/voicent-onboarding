"""Telling the client when their steps change after sending.

Edits are batched: each one marks the onboarding "changed" and starts a quiet period (`CHANGE_NOTICE_DELAY_MINUTES`, 10 by
default); when the period passes with no further edit, the client gets ONE message listing what is different from what they
last saw. Edits that cancel out send nothing, and a save can be marked silent. Only what the client can see counts (steps with
visibility "client"); our internal steps never appear in a notice, and the notice carries step titles we wrote, never an answer
or a comment.

Same rules as reminders (nudges.py): a text only with recorded consent, never at night where the client is (texts or
automatic emails: the notice just waits), a fresh magic link per contact (a link for a failed send is revoked), and a contact
who replied STOP is recorded as having withdrawn consent. A notice is claimed with one conditional UPDATE, so it goes out once.

Branches (conditions.py): a step an earlier answer leaves out isn't something the client sees, so each remembered step says whether
it was left out then. The notice is about our edits, not the client's own answers: a step that appeared or went away only because
the client answered differently (its fingerprint, which includes its condition, is the same) isn't news. A step left out by an
answer that we then changed, or that our edit brought in or left out, is.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import html
import json
import logging
from collections.abc import Callable

from sqlalchemy import select, update
from sqlalchemy.orm import Session, sessionmaker

from . import audit, branding, conditions, inbox, magic_link, nudges
from . import models as m
from .config import Settings
from .notify import Notifier

log = logging.getLogger("uvicorn.error")
MAX_LISTED = 5


def snapshot(document: dict, hidden: set[str] | frozenset[str] = frozenset()) -> list[dict]:
    """The client's steps, in order: key, title, a fingerprint of everything that shapes the step, and whether an earlier answer
    leaves it out right now (`hidden`, only written when true, so snapshots from before branching read the same)."""
    out = []
    for d in document.get("steps", []):
        if d.get("visibility", "client") != "client":
            continue
        shape = {k: d.get(k) for k in ("type", "title", "description", "config", "assignee_role", "section")}
        if d.get("resources"):  # only when there are some, so documents from before resources existed keep their fingerprint
            shape["resources"] = d["resources"]
        conds = conditions.conditions_of(document, d)
        if conds:  # likewise only when it branches
            shape["show_if"] = conds
        row = {"key": d["key"], "title": d.get("title", ""), "sig": hashlib.sha1(json.dumps(shape, sort_keys=True, default=str).encode()).hexdigest()[:12]}
        if d["key"] in hidden:
            row["hidden"] = True
        out.append(row)
    return out


def diff(before: list[dict], after: list[dict]) -> dict:
    """What a client would notice. Titles are of steps we wrote. A step that only came or went because of the client's own
    answer (same fingerprint) isn't news; see the module notes."""
    b, a = {s["key"]: s for s in before}, {s["key"]: s for s in after}
    shown = lambda s: not s.get("hidden")  # noqa: E731
    edited = lambda k: k in b and k in a and b[k]["sig"] != a[k]["sig"]  # noqa: E731
    added = [s["title"] for s in after if shown(s) and (s["key"] not in b or (not shown(b[s["key"]]) and edited(s["key"])))]
    removed = [s["title"] for s in before if shown(s) and (s["key"] not in a or (not shown(a[s["key"]]) and edited(s["key"])))]
    changed = [s["title"] for s in after if shown(s) and s["key"] in b and shown(b[s["key"]]) and edited(s["key"])]
    both = {k for k in b if k in a and shown(b[k]) and shown(a[k])}
    common = [s["key"] for s in before if s["key"] in both]
    reordered = common != [s["key"] for s in after if s["key"] in both]
    return {"added": added, "removed": removed, "changed": changed, "reordered": reordered}


def is_empty(d: dict) -> bool:
    return not (d["added"] or d["removed"] or d["changed"] or d["reordered"])


def note_edit(ob: m.Onboarding, before: list[dict], now: dt.datetime) -> None:
    """An admin edit of a sent onboarding that the client should hear about. The first edit of a batch remembers what the client
    saw; every edit restarts the quiet period."""
    if ob.client_seen_steps is None:
        ob.client_seen_steps = before
    ob.steps_changed_at = now


def pending(ob: m.Onboarding) -> bool:
    return ob.steps_changed_at is not None


def _listed(titles: list[str]) -> str:
    shown = ", ".join(f"“{t}”" for t in titles[:MAX_LISTED])
    return shown + (f" and {len(titles) - MAX_LISTED} more" if len(titles) > MAX_LISTED else "")


def summary_lines(d: dict) -> list[str]:
    lines = []
    if d["added"]:
        lines.append(f"New: {_listed(d['added'])}")
    if d["changed"]:
        lines.append(f"Updated: {_listed(d['changed'])}")
    if d["removed"]:
        lines.append(f"No longer needed: {_listed(d['removed'])}")
    if d["reordered"]:
        lines.append("The order of the steps changed")
    return lines


def build_message(contact: m.Contact, d: dict, url: str, brand: str) -> dict:
    first = (contact.name.split() or ["there"])[0]
    lines = summary_lines(d)
    n = len(lines)
    sms = f"{brand}: Hi {first}, your onboarding was updated ({'; '.join(lines)[:90]}). See what's new: {url} Reply STOP to opt out."
    subject = f"Your onboarding with {brand} was updated"
    text = (f"Hi {first},\n\nWe made {'a change' if n == 1 else 'some changes'} to your onboarding with {brand}:\n\n" + "\n".join(f"- {x}" for x in lines)
            + f"\n\nSee what's new: {url}\n\nThis link is just for you, so please don't forward it.\n")
    e = html.escape
    page = (f"<p>Hi {e(first)},</p><p>We made {'a change' if n == 1 else 'some changes'} to your onboarding with {e(brand)}:</p>"
            + "<ul>" + "".join(f"<li>{e(x)}</li>" for x in lines) + "</ul>"
            + f'<p><a href="{e(url)}" style="display:inline-block;padding:12px 20px;background:#0b5cff;color:#fff;text-decoration:none;border-radius:8px;font-weight:600">See what\'s new</a></p>'
            + "<p>This link is just for you, so please don't forward it.</p>")
    return {"sms": sms, "subject": subject, "text": text, "html": page}


def tell(db: Session, settings: Settings, notifier: Notifier, ob: m.Onboarding, now: dt.datetime, *,
         wants: Callable[[m.Contact, m.Contact | None], bool], build: Callable[[m.Contact, str, str], dict], what: str) -> int:
    """Send one message to each contact `wants` picks, on their first working channel, with a fresh magic link. Returns how many were
    reached. A contact that can't be reached, or a send that fails, is logged and not retried: a failure must not loop, and the client
    sees the news in their portal anyway. Shared by the change notice and the stage-opened notice (stage_notices.py)."""
    org = db.get(m.Org, ob.org_id)
    contacts = list(db.scalars(select(m.Contact).where(m.Contact.client_id == ob.client_id, m.Contact.org_id == ob.org_id).order_by(m.Contact.created_at)))
    primary = contacts[0] if contacts else None
    reached = 0
    key = "change_notice" if what == "Change notice" else "stage_notice"
    news = "the message about their changed steps" if key == "change_notice" else "the message that the next stage is open"
    for c in contacts:
        if not wants(c, primary):
            continue
        chans, why = nudges._channels(settings, c, False, False)
        if not chans:
            log.info("%s: onboarding %s contact %s not reachable (%s)", what, ob.id, c.id, "; ".join(why) or "no address")
            continue
        for channel, address in chans:
            raw, link = magic_link.issue_link(db, settings, ob.org_id, ob.id, c.id)
            msg = build(c, f"{settings.app_url}/c/{raw}", branding.display_name(org, settings))
            if channel == "sms":
                result = notifier.send_sms(address, msg["sms"], sender=branding.sms_from(org, settings))
            else:
                result = notifier.send_email(address, msg["subject"], msg["text"], msg["html"], sender=branding.email_from(org, settings), reply_to=inbox.reply_to_for(db, settings, org, ob.client_id))
            by, word = audit.system(what + "s"), nudges.CHANNEL_WORDS[channel]
            if result.ok:
                reached += 1
                audit.record(db, ob.org_id, f"{key}.sent", f"Sent {c.name} {news} by {word}.", onboarding=ob, by=by, at=now,
                             details={"contact_id": c.id, "channel": channel})
                break
            link.revoked_at = now  # nobody received this link
            audit.record(db, ob.org_id, f"{key}.failed", f"Couldn't send {c.name} {news} by {word}; its link was cancelled.",
                         onboarding=ob, by=by, at=now, details={"contact_id": c.id, "channel": channel})
            if result.opted_out:
                c.sms_consent, c.sms_consent_at = False, None
                c.sms_consent_source = f"replied STOP ({now.date().isoformat()})"
                audit.record(db, ob.org_id, "contact.sms_consent_withdrawn", f"{c.name} replied STOP, so they get no more texts.", onboarding=ob,
                             by=audit.system("Twilio"), at=now, details={"contact_id": c.id})
            log.warning("%s: onboarding %s contact %s by %s failed: %s", what, ob.id, c.id, channel, result.reason)
    db.flush()
    return reached


def _tell(db: Session, settings: Settings, notifier: Notifier, ob: m.Onboarding, d: dict, now: dt.datetime) -> int:
    """The change notice, to each contact with something to do."""
    return tell(db, settings, notifier, ob, now, what="Change notice",
                wants=lambda c, primary: bool(nudges.open_steps(ob, c, primary)), build=lambda c, url, brand: build_message(c, d, url, brand))


def run_notices(sm: sessionmaker, settings: Settings, notifier: Notifier, now: dt.datetime | None = None) -> dict:
    """One pass: tell the clients whose steps changed and then sat quiet for the delay. Returns counts."""
    now = now or dt.datetime.now(dt.timezone.utc)
    cutoff = now - dt.timedelta(minutes=settings.change_notice_delay_minutes)
    out = {"considered": 0, "sent": 0, "waiting": 0, "nothing_to_say": 0}
    with sm() as db:
        ids = list(db.scalars(select(m.Onboarding.id).where(m.Onboarding.steps_changed_at.is_not(None), m.Onboarding.status == "active")))
    for oid in ids:
        with sm() as db:
            ob = db.get(m.Onboarding, oid)
            if ob is None or ob.steps_changed_at is None:
                continue
            out["considered"] += 1
            seen = ob.steps_changed_at
            if nudges._aware(seen) > cutoff:
                out["waiting"] += 1  # still being edited
                continue
            client = db.get(m.Client, ob.client_id)
            if nudges.in_quiet_hours(now, client.timezone, settings.nudge_quiet_start, settings.nudge_quiet_end, settings.default_timezone):
                out["waiting"] += 1  # night where they are: it stays pending
                continue
            claimed = db.execute(update(m.Onboarding).where(m.Onboarding.id == oid, m.Onboarding.steps_changed_at == seen).values(steps_changed_at=None))
            if claimed.rowcount != 1:
                db.rollback()
                continue  # another run took it, or it was edited again meanwhile
            before = ob.client_seen_steps or []
            d = diff(before, snapshot(ob.document, conditions.hidden_keys(ob)))
            ob.client_seen_steps = None
            if is_empty(d):
                out["nothing_to_say"] += 1
            else:
                _tell(db, settings, notifier, ob, d, now)
                out["sent"] += 1
            db.commit()
    return out
