"""The inbox for our team (`/api/inbox`, `/api/clients/{id}/conversation`) and the two doors replies come in by (`/api/hooks/...`).

The hooks are the only /api routes besides /api/health without a login: Twilio and Resend can't sign in. Each proves where it
came from with its signature before anything is read, and a request that doesn't is refused the same way whatever was wrong.
"""
from __future__ import annotations

import datetime as dt
import json
import logging

from fastapi import APIRouter, BackgroundTasks, HTTPException, Request, Response
from pydantic import BaseModel, Field

from .. import audit, inbox, notifications
from ..deps import Db, Org, Session

log = logging.getLogger("uvicorn.error")
router = APIRouter(tags=["inbox"])
hooks = APIRouter(prefix="/hooks", tags=["hooks"])
EMPTY_TWIML = '<?xml version="1.0" encoding="UTF-8"?><Response></Response>'


class SendIn(BaseModel):
    contact_id: str = Field(min_length=1, max_length=36)
    channel: str = Field(max_length=10)
    body: str = Field(min_length=1, max_length=inbox.BODY_MAX)


class ConversationPatch(BaseModel):
    status: str | None = Field(default=None, max_length=10)
    assignee_id: str | None = Field(default=None, max_length=36)
    read: bool | None = None


def _now(request: Request) -> dt.datetime:
    return request.app.state.clock()


@router.get("/inbox")
def list_inbox(request: Request, view: str = "open", mine: bool = False, unread: bool = False, db: Session = Db, org: str = Org):
    return inbox.listing(db, org, view=view, member_id=request.state.member_id, mine=mine, unread_only=unread)


@router.get("/inbox/summary")
def inbox_summary(db: Session = Db, org: str = Org):
    return inbox.summary(db, org)


@router.get("/clients/{client_id}/conversation")
def get_conversation(client_id: str, request: Request, before: dt.datetime | None = None, db: Session = Db, org: str = Org):
    return inbox.thread(db, request.app.state.settings, org, client_id, before=before)


@router.post("/clients/{client_id}/conversation/messages", status_code=201)
def send_message(client_id: str, body: SendIn, request: Request, db: Session = Db, org: str = Org):
    st = request.app.state
    msg = inbox.send(db, st.settings, st.notifier, org, client_id, contact_id=body.contact_id, channel=body.channel, body=body.body,
                     member_id=request.state.member_id, author_label=audit.who(db).label.removesuffix(" (service)"), now=_now(request))
    return {"id": msg.id, "status": msg.status, "reason": msg.reason, "channel": msg.channel}


@router.patch("/clients/{client_id}/conversation")
def patch_conversation(client_id: str, body: ConversationPatch, request: Request, background: BackgroundTasks, db: Session = Db, org: str = Org):
    notifications.kick(request, background)  # email a new assignee who wants that
    inbox.update_conversation(db, org, client_id, by_member_id=request.state.member_id, now=_now(request), status=body.status,
                              assignee_id=body.assignee_id, assign="assignee_id" in body.model_fields_set, read=body.read)
    return inbox.thread(db, request.app.state.settings, org, client_id)["conversation"]


# ---------------------------------------------------------------- replies coming in

def _refused() -> HTTPException:
    return HTTPException(403, "Not accepted.")


@hooks.post("/twilio/sms")
async def twilio_sms(request: Request, background: BackgroundTasks, db: Session = Db):
    st = request.app.state
    settings = st.settings
    if not settings.inbound_sms_enabled:
        raise HTTPException(404, "Not found")
    form = await request.form()
    params = [(k, v) for k, v in form.multi_items() if isinstance(v, str)]
    url = f"{settings.app_url}{request.url.path}" + (f"?{request.url.query}" if request.url.query else "")
    if not inbox.twilio_signature_ok(settings.twilio_auth_token, url, params, request.headers.get("X-Twilio-Signature", "")):
        raise _refused()
    if dict(params).get("AccountSid") not in (None, settings.twilio_account_sid):
        raise _refused()
    if inbox.handle_sms(db, settings, dict(params), _now(request)):
        notifications.kick(request, background)
    return Response(EMPTY_TWIML, media_type="text/xml")  # an empty answer: no automatic reply goes back


@hooks.post("/resend/inbound")
async def resend_inbound(request: Request, background: BackgroundTasks, db: Session = Db):
    st = request.app.state
    settings = st.settings
    if not settings.inbound_email_enabled:
        raise HTTPException(404, "Not found")
    raw = await request.body()
    h = request.headers
    if not inbox.svix_signature_ok(settings.resend_webhook_secret, h.get("svix-id", ""), h.get("svix-timestamp", ""),
                                   h.get("svix-signature", ""), raw, _now(request)):
        raise _refused()
    try:
        event = json.loads(raw)
    except ValueError:
        raise HTTPException(400, "Not JSON.") from None
    if not isinstance(event, dict):
        raise HTTPException(400, "Not an event.")
    outcome = inbox.handle_email(db, settings, st.notifier, event, _now(request))
    if outcome == "stored":
        notifications.kick(request, background)
    if outcome == "retry":
        raise HTTPException(503, "Couldn't read that email yet. Try again later.")
    return {"ok": True, "outcome": outcome}
