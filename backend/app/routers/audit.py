"""The org-wide audit log: every change in the organization, for its admins. Read only; entries are never changed here."""
from __future__ import annotations

import datetime as dt

from fastapi import APIRouter, HTTPException
from sqlalchemy import select

from .. import audit, models as m
from ..deps import AdminOrg, Db, Session

router = APIRouter(prefix="/audit", tags=["audit"])

KINDS = ("team", "client", "system")


@router.get("")
def audit_log(actor_kind: str | None = None, actor_id: str | None = None, client_id: str | None = None, category: str | None = None,
              since: dt.datetime | None = None, until: dt.datetime | None = None, before: dt.datetime | None = None, limit: int = 100,
              db: Session = Db, org: str = AdminOrg):
    """Newest first. `since`/`until` bound the time (until is exclusive); page back with `before` (the `at` of the last entry)."""
    if actor_kind and actor_kind not in KINDS:
        raise HTTPException(422, f"actor_kind must be one of {', '.join(KINDS)}.")
    if category and category not in audit.CATEGORIES:
        raise HTTPException(422, "Unknown kind of change.")
    rows = audit.search(db, org, actor_kind=actor_kind, actor_id=actor_id, client_id=client_id, category=category,
                        since=since, until=until, before=before, limit=max(1, min(limit, 200)))
    obs = {o.id: o.title for o in db.scalars(select(m.Onboarding).where(m.Onboarding.org_id == org, m.Onboarding.id.in_({r.onboarding_id for r in rows if r.onboarding_id})))}
    clients = {c.id: c.name for c in db.scalars(select(m.Client).where(m.Client.org_id == org, m.Client.id.in_({r.client_id for r in rows if r.client_id})))}
    return [{
        "id": r.id, "at": r.at, "actor_kind": r.actor_kind, "actor_id": r.actor_id, "actor_label": r.actor_label, "action": r.action,
        "category": audit.CATEGORIES.get(r.action.split(".")[0], "Other"), "step_key": r.step_key, "summary": r.summary,
        "onboarding_id": r.onboarding_id, "onboarding_title": obs.get(r.onboarding_id), "client_id": r.client_id, "client_name": clients.get(r.client_id),
    } for r in rows]


@router.get("/filters")
def audit_filters(db: Session = Db, org: str = AdminOrg):
    """What the log can be narrowed by: who has acted here, and the kinds of change (one entry per label)."""
    kinds: dict[str, str] = {}
    for key, label in audit.CATEGORIES.items():
        kinds.setdefault(label, key)
    return {"actors": audit.actors(db, org), "categories": [{"key": k, "label": label} for label, k in kinds.items()]}
