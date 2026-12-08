"""The audit trail: who changed what, and when, for every change by our team, a client or the system.

Who is acting is put on the database session (`db.info["who"]`) by the code that knows: `deps._resolve_org` for our team,
`deps.portal_ctx` for a client, and each background job for itself. `record` reads it, so the rules in services.py don't
pass a person around. An entry is added to the same session as the change, so both are committed together or neither is.

What an entry may say: titles, names, statuses, dates, counts. Never an answer, a comment's text, a file's contents, a link
token or a provider's error text. Free text that reaches a summary (a file name, an account label) goes through redact().

Entries are never changed or deleted by the app: the ORM refuses both (`_refuse`), and no route offers either.
"""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass

from sqlalchemy import event, or_, select
from sqlalchemy.orm import Session

from . import models as m
from .redact import redact


@dataclass(frozen=True)
class Who:
    kind: str  # team | client | system
    id: str | None
    label: str


SYSTEM = Who("system", None, "System")


def system(label: str) -> Who:
    """A background job acting on its own: "Reminders", "Change notices", "Voicent-App delivery"."""
    return Who("system", None, label)


def acting(db: Session, who: Who) -> None:
    db.info["who"] = who


def who(db: Session) -> Who:
    return db.info.get("who") or SYSTEM


def record(db: Session, org_id: str, action: str, summary: str, *, onboarding: m.Onboarding | None = None,
           client_id: str | None = None, step_key: str = "", details: dict | None = None, by: Who | None = None,
           at: dt.datetime | None = None) -> m.AuditEvent:
    actor = by or who(db)
    row = m.AuditEvent(
        org_id=org_id, actor_kind=actor.kind, actor_id=actor.id, actor_label=actor.label[:200], action=action,
        onboarding_id=onboarding.id if onboarding is not None else None,
        client_id=client_id or (onboarding.client_id if onboarding is not None else None),
        step_key=step_key, summary=redact(summary)[:500], details=details or {},
        at=at or dt.datetime.now(dt.timezone.utc),  # when it was recorded, so entries of one request keep their order
    )
    db.add(row)
    return row


def for_onboarding(db: Session, org_id: str, ob: m.Onboarding, *, limit: int = 100, before: dt.datetime | None = None) -> list[m.AuditEvent]:
    """This onboarding's trail, newest first, with changes to its client that aren't tied to any onboarding (a contact's
    consent, being marked paying) mixed in."""
    q = select(m.AuditEvent).where(
        m.AuditEvent.org_id == org_id,
        or_(m.AuditEvent.onboarding_id == ob.id, (m.AuditEvent.client_id == ob.client_id) & m.AuditEvent.onboarding_id.is_(None)),
    )
    if before is not None:
        q = q.where(m.AuditEvent.at < before)
    return list(db.scalars(q.order_by(m.AuditEvent.at.desc(), m.AuditEvent.id.desc()).limit(limit)))


# The kinds of change, by the first part of `action`, for the org-wide log's filter.
CATEGORIES = {
    "onboarding": "Onboardings", "step": "Steps", "stage": "Stages and sign-offs", "link": "Links",
    "reminder": "Reminders", "reminders": "Reminders", "change_notice": "Messages to clients", "stage_notice": "Messages to clients",
    "voicent": "Voicent-App", "client": "Clients", "contact": "Contacts and consent", "task": "Tasks",
    "team": "Team", "template": "Templates", "org": "Organization settings",
    "message": "Inbox", "conversation": "Inbox",
}


def search(db: Session, org_id: str, *, actor_kind: str | None = None, actor_id: str | None = None, client_id: str | None = None,
           category: str | None = None, since: dt.datetime | None = None, until: dt.datetime | None = None,
           before: dt.datetime | None = None, limit: int = 100) -> list[m.AuditEvent]:
    """The org's whole trail, newest first, narrowed by who acted, which client, what kind of change and when."""
    q = select(m.AuditEvent).where(m.AuditEvent.org_id == org_id)
    if actor_kind:
        q = q.where(m.AuditEvent.actor_kind == actor_kind)
    if actor_id:
        q = q.where(m.AuditEvent.actor_id == actor_id)
    if client_id:
        q = q.where(m.AuditEvent.client_id == client_id)
    if category:
        prefixes = [k for k, v in CATEGORIES.items() if v == CATEGORIES.get(category, "")] or [category]
        q = q.where(or_(*[m.AuditEvent.action.startswith(p + ".") for p in prefixes]))
    if since is not None:
        q = q.where(m.AuditEvent.at >= since)
    if until is not None:
        q = q.where(m.AuditEvent.at < until)
    if before is not None:
        q = q.where(m.AuditEvent.at < before)
    return list(db.scalars(q.order_by(m.AuditEvent.at.desc(), m.AuditEvent.id.desc()).limit(limit)))


def actors(db: Session, org_id: str) -> list[dict]:
    """Everyone who has done something in this org, for the log's "who" filter: the latest name each went by."""
    rows = db.execute(select(m.AuditEvent.actor_kind, m.AuditEvent.actor_id, m.AuditEvent.actor_label, m.AuditEvent.at)
                      .where(m.AuditEvent.org_id == org_id).order_by(m.AuditEvent.at))
    seen: dict[tuple[str, str], dict] = {}
    for kind, aid, label, _ in rows:
        key = (kind, aid or f"label:{label}")
        seen[key] = {"kind": kind, "id": aid, "label": label}
    order = {"team": 0, "client": 1, "system": 2}
    return sorted(seen.values(), key=lambda a: (order.get(a["kind"], 9), a["label"].lower()))


@event.listens_for(Session, "before_flush")
def _refuse(session: Session, flush_context, instances) -> None:
    for obj in list(session.dirty) + list(session.deleted):
        if isinstance(obj, m.AuditEvent):
            raise RuntimeError("Audit entries are never changed or deleted.")
