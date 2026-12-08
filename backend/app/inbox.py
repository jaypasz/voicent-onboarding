"""The inbox: one conversation per client, on every channel, read and answered by the whole team.

A client writes to us three ways: a message in the portal, a reply to one of our texts (Twilio's webhook), or a reply to one of
our emails (Resend's receiving webhook, addressed to reply+<token>@INBOUND_EMAIL_DOMAIN, which is this conversation's own
address). Our team answers from the inbox on any channel the contact can be reached on. Step comments stay in their step's
thread; the inbox shows the client-visible ones in the timeline too, so nothing a client said is missed.

The rules that hold for every channel:
- Free text is redacted on write. Provider error text is never kept or shown: `reason` is our own wording.
- A text goes only to a contact with recorded consent, and never at night where the client is: a reply written then waits
  (status queued) and the timer sends it in the morning. "STOP" withdraws consent, as it does for reminders.
- A message from a client tells our team (notifications.py), in our own words, never its text: the conversation's assignee,
  else the owner of the client's current onboarding, else the org's admins.
- Every message is an audit entry (who, which channel), never its text.
- A webhook proves where it came from before anything is read: Twilio's signature (HMAC-SHA1 with our auth token over our
  own public address and the form), Resend's (Svix: HMAC-SHA256 over id, timestamp and body, five minutes' tolerance).
- The same text or email delivered twice is kept once (unique channel + provider_ref).
"""
from __future__ import annotations

import base64
import datetime as dt
import hashlib
import hmac
import html
import logging
import re
import secrets
from email.utils import parseaddr
from urllib.parse import unquote

from sqlalchemy import func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from . import audit, branding, notifications, nudges
from . import models as m
from .config import Settings
from .errors import Conflict, Invalid, NotFound
from .notify import Notifier, to_e164
from .redact import redact

log = logging.getLogger("uvicorn.error")

CHANNELS = ("portal", "sms", "email")
CHANNEL_WORDS = {"portal": "the portal", "sms": "text", "email": "email"}
BODY_MAX = 2000  # what our team or a client types in the app
INBOUND_MAX = 5000  # a text or an email, after the quoted part is cut
STOP_WORDS = {"STOP", "STOPALL", "UNSUBSCRIBE", "CANCEL", "END", "QUIT", "REVOKE", "OPTOUT"}
SVIX_TOLERANCE = 300  # seconds
REPLY_ADDRESS = re.compile(r"^reply\+([a-f0-9]{24})@(.+)$")


def _aware(t: dt.datetime | None) -> dt.datetime | None:
    return t if t is None or t.tzinfo else t.replace(tzinfo=dt.timezone.utc)


# ---------------------------------------------------------------- the conversation

def _client(db: Session, org_id: str, client_id: str) -> m.Client:
    c = db.get(m.Client, client_id)
    if c is None or c.org_id != org_id:
        raise NotFound("Client not found.")
    return c


def find(db: Session, client_id: str) -> m.Conversation | None:
    return db.scalar(select(m.Conversation).where(m.Conversation.client_id == client_id))


def conversation(db: Session, client: m.Client) -> m.Conversation:
    """This client's conversation, made the first time it is needed."""
    conv = find(db, client.id)
    if conv is None:
        conv = m.Conversation(org_id=client.org_id, client_id=client.id, status="open", reply_token=secrets.token_hex(12))
        db.add(conv)
        db.flush()
    return conv


def reply_address(settings: Settings, conv: m.Conversation) -> str | None:
    return f"reply+{conv.reply_token}@{settings.inbound_email_domain}" if settings.inbound_email_enabled else None


def reply_to_for(db: Session, settings: Settings, org: m.Org, client_id: str) -> str | None:
    """Where a client's reply to any email of ours should go: this client's conversation when email replies are on, else the
    org's own address (if it set one)."""
    if settings.inbound_email_enabled:
        client = db.get(m.Client, client_id)
        if client is not None and client.org_id == org.id:
            return reply_address(settings, conversation(db, client))
    return branding.reply_to(org)


def unread(conv: m.Conversation) -> bool:
    last_in, read = _aware(conv.last_inbound_at), _aware(conv.read_at)
    return last_in is not None and (read is None or last_in > read)


def _current_onboarding(client: m.Client) -> m.Onboarding | None:
    """The onboarding a message is most likely about: the newest one under way, else the newest of any."""
    obs = sorted(client.onboardings, key=lambda o: _aware(o.created_at) or dt.datetime.min.replace(tzinfo=dt.timezone.utc), reverse=True)
    return next((o for o in obs if o.status in ("active", "paused")), obs[0] if obs else None)


# ---------------------------------------------------------------- how a contact can be reached

def reach(settings: Settings, contact: m.Contact) -> dict[str, str | None]:
    """For each channel: None if we can write to them on it, else why not, in our own words."""
    out: dict[str, str | None] = {"portal": None}
    if not settings.email_enabled:
        out["email"] = "Email isn't set up here."
    elif not contact.email:
        out["email"] = "No email address for them."
    else:
        out["email"] = None
    if not settings.sms_enabled:
        out["sms"] = "Texting isn't set up here."
    elif not contact.phone:
        out["sms"] = "No phone number for them."
    elif to_e164(contact.phone) is None:
        out["sms"] = "Their phone number can't receive texts."
    elif not contact.sms_consent:
        out["sms"] = "They haven't agreed to texts."
    else:
        out["sms"] = None
    return out


def withdraw_sms_consent(db: Session, contact: m.Contact, now: dt.datetime, onboarding: m.Onboarding | None = None) -> None:
    if not contact.sms_consent and contact.sms_consent_source.startswith("replied STOP"):
        return
    contact.sms_consent, contact.sms_consent_at = False, None
    contact.sms_consent_source = f"replied STOP ({now.date().isoformat()})"
    audit.record(db, contact.org_id, "contact.sms_consent_withdrawn", f"{contact.name} replied STOP, so they get no more texts.",
                 onboarding=onboarding, client_id=contact.client_id, by=audit.system("Twilio"), at=now, details={"contact_id": contact.id})


# ---------------------------------------------------------------- a client writes

def _who_to_tell(db: Session, conv: m.Conversation, client: m.Client) -> list[str]:
    if conv.assignee_id:
        return [conv.assignee_id]
    ob = _current_onboarding(client)
    if ob is not None and ob.owner_member_id:
        return [ob.owner_member_id]
    return list(db.scalars(select(m.OrgMember.id).where(m.OrgMember.org_id == client.org_id, m.OrgMember.role == "admin")))


def receive(db: Session, client: m.Client, *, channel: str, body: str, now: dt.datetime, contact: m.Contact | None,
            author_label: str = "", subject: str = "", onboarding_id: str | None = None, provider_ref: str | None = None,
            by: audit.Who | None = None) -> m.Message | None:
    """Keep a message from the client and tell our team. None if there was nothing to keep or it was already kept."""
    if provider_ref and db.scalar(select(m.Message.id).where(m.Message.channel == channel, m.Message.provider_ref == provider_ref)):
        return None
    limit = BODY_MAX if channel == "portal" else INBOUND_MAX
    body = redact((body or "").strip())[:limit]
    if not body:
        return None
    conv = conversation(db, client)
    label = (contact.name if contact else author_label) or "Someone"
    ob = db.get(m.Onboarding, onboarding_id) if onboarding_id else _current_onboarding(client)
    msg = m.Message(org_id=client.org_id, conversation_id=conv.id, direction="in", channel=channel, contact_id=contact.id if contact else None,
                    author_label=label[:200], subject=redact(subject)[:300], body=body, onboarding_id=ob.id if ob else None,
                    status="received", provider_ref=provider_ref, created_at=now)
    db.add(msg)
    try:
        with db.begin_nested():
            db.flush()
    except IntegrityError:  # a webhook delivered twice at the same moment
        return None
    conv.last_message_at = conv.last_inbound_at = now
    conv.status = "open"
    for o in client.onboardings:  # writing to us is the client acting: the quiet timer starts again and the flag clears
        if o.status == "active":
            o.last_activity_at = now
            o.attention = None
    audit.record(db, client.org_id, "message.received", f"{label} sent a message by {CHANNEL_WORDS[channel]}.", onboarding=ob,
                 client_id=client.id, by=by, at=now, details={"channel": channel, "contact_id": contact.id if contact else None})  # never the text
    who = contact.name if contact else "Someone"
    for member_id in _who_to_tell(db, conv, client):
        notifications.notify(db, client.org_id, member_id, "message", f"{who} at {client.name} sent a message by {CHANNEL_WORDS[channel]}.",
                             client_id=client.id)
    db.flush()
    return msg


# ---------------------------------------------------------------- our team writes

def _subject(db: Session, conv: m.Conversation, brand: str) -> str:
    last = db.scalar(select(m.Message.subject).where(m.Message.conversation_id == conv.id, m.Message.channel == "email",
                                                     m.Message.subject != "").order_by(m.Message.created_at.desc()).limit(1))
    if last:
        return last if last.lower().startswith("re:") else f"Re: {last}"
    return f"A message from {brand}"


def _deliver(db: Session, settings: Settings, notifier: Notifier, msg: m.Message, contact: m.Contact, client: m.Client,
             conv: m.Conversation, now: dt.datetime, by: audit.Who | None = None) -> None:
    """Send one message out of the app on its channel and record what happened. Portal messages are simply there."""
    org = db.get(m.Org, client.org_id)
    brand = branding.display_name(org, settings)
    if msg.channel == "portal":
        result_ok, reason, opted_out = True, "", False
    elif msg.channel == "email":
        text = f"{msg.body}\n\n{msg.author_label}, {brand}\n"
        page = f"<p>{html.escape(msg.body).replace(chr(10), '<br>')}</p><p>{html.escape(msg.author_label)}, {html.escape(brand)}</p>"
        r = notifier.send_email(contact.email, msg.subject, text, page, sender=branding.email_from(org, settings),
                                reply_to=reply_address(settings, conv) or branding.reply_to(org))
        result_ok, reason, opted_out = r.ok, r.reason, False
    else:
        r = notifier.send_sms(to_e164(contact.phone) or "", f"{brand}: {msg.body}", sender=branding.sms_from(org, settings))
        result_ok, reason, opted_out = r.ok, r.reason, r.opted_out
    words = CHANNEL_WORDS[msg.channel]
    ob = db.get(m.Onboarding, msg.onboarding_id) if msg.onboarding_id else None
    if result_ok:
        msg.status, msg.sent_at, msg.reason = "sent", now, ""
        audit.record(db, client.org_id, "message.sent", f"Sent {contact.name} a message by {words}.", onboarding=ob, client_id=client.id,
                     by=by, at=now, details={"channel": msg.channel, "contact_id": contact.id})
    else:
        msg.status, msg.reason = "failed", reason[:300]
        audit.record(db, client.org_id, "message.failed", f"Couldn't send {contact.name} a message by {words}.", onboarding=ob,
                     client_id=client.id, by=by, at=now, details={"channel": msg.channel, "contact_id": contact.id})  # never the provider's text
        if opted_out:
            withdraw_sms_consent(db, contact, now, ob)


def send(db: Session, settings: Settings, notifier: Notifier, org_id: str, client_id: str, *, contact_id: str, channel: str,
         body: str, member_id: str | None, author_label: str, now: dt.datetime) -> m.Message:
    client = _client(db, org_id, client_id)
    contact = db.get(m.Contact, contact_id) if contact_id else None
    if contact is None or contact.client_id != client.id:
        raise NotFound("That person isn't one of this client's contacts.")
    if channel not in CHANNELS:
        raise Invalid("Pick the portal, a text or an email.")
    why = reach(settings, contact)[channel]
    if why:
        raise Conflict(why)
    body = redact((body or "").strip())
    if not body or len(body) > BODY_MAX:
        raise Invalid(f"A message needs 1 to {BODY_MAX} characters.")
    conv = conversation(db, client)
    org = db.get(m.Org, org_id)
    ob = _current_onboarding(client)
    msg = m.Message(org_id=org_id, conversation_id=conv.id, direction="out", channel=channel, contact_id=contact.id, member_id=member_id,
                    author_label=(author_label or "Our team")[:200], body=body, onboarding_id=ob.id if ob else None, status="sending",
                    subject=_subject(db, conv, branding.display_name(org, settings)) if channel == "email" else "", created_at=now)
    db.add(msg)
    db.flush()
    conv.last_message_at = now
    conv.read_at = now  # answering it means it has been read
    quiet = nudges.in_quiet_hours(now, client.timezone, settings.nudge_quiet_start, settings.nudge_quiet_end, settings.default_timezone)
    if channel == "sms" and quiet:
        msg.status, msg.reason = "queued", "It's night where they are, so this text goes in the morning."
        audit.record(db, org_id, "message.queued", f"Wrote {contact.name} a text that goes when it's daytime where they are.", onboarding=ob,
                     client_id=client.id, at=now, details={"channel": channel, "contact_id": contact.id})
    else:
        _deliver(db, settings, notifier, msg, contact, client, conv, now)
    db.flush()
    return msg


def send_queued(sm: sessionmaker, settings: Settings, notifier: Notifier, now: dt.datetime | None = None) -> dict:
    """Send texts that were written at night once it is daytime where the client is. Each is claimed with one conditional UPDATE,
    so it goes once."""
    now = now or dt.datetime.now(dt.timezone.utc)
    out = {"sent": 0, "failed": 0, "waiting": 0}
    with sm() as db:
        ids = list(db.scalars(select(m.Message.id).where(m.Message.status == "queued").order_by(m.Message.created_at).limit(200)))
    for mid in ids:
        with sm() as db:
            msg = db.get(m.Message, mid)
            contact = db.get(m.Contact, msg.contact_id) if msg and msg.contact_id else None
            conv = db.get(m.Conversation, msg.conversation_id) if msg else None
            client = db.get(m.Client, conv.client_id) if conv else None
            if msg is None or msg.status != "queued" or client is None:
                continue
            if contact is None or reach(settings, contact)[msg.channel]:
                why = "They can't be texted any more." if contact else "That contact was removed."
                db.execute(update(m.Message).where(m.Message.id == mid, m.Message.status == "queued").values(status="failed", reason=why))
                db.commit()
                out["failed"] += 1
                continue
            if nudges.in_quiet_hours(now, client.timezone, settings.nudge_quiet_start, settings.nudge_quiet_end, settings.default_timezone):
                out["waiting"] += 1
                continue
            claimed = db.execute(update(m.Message).where(m.Message.id == mid, m.Message.status == "queued").values(status="sending"))
            if claimed.rowcount != 1:
                continue
            db.commit()
            db.refresh(msg)
            _deliver(db, settings, notifier, msg, contact, client, conv, now, by=audit.system("Inbox"))
            out["sent" if msg.status == "sent" else "failed"] += 1
            db.commit()
    return out


def update_conversation(db: Session, org_id: str, client_id: str, *, by_member_id: str | None, now: dt.datetime,
                        status: str | None = None, assignee_id: str | None = None, assign: bool = False, read: bool | None = None) -> m.Conversation:
    client = _client(db, org_id, client_id)
    conv = conversation(db, client)
    if status is not None and status != conv.status:
        if status not in ("open", "done"):
            raise Invalid("A conversation is open or done.")
        conv.status = status
        audit.record(db, org_id, "conversation.closed" if status == "done" else "conversation.reopened",
                     f"Marked the conversation with {client.name} {'done' if status == 'done' else 'open again'}.", client_id=client.id, at=now)
    if assign and assignee_id != conv.assignee_id:
        member = db.get(m.OrgMember, assignee_id) if assignee_id else None
        if assignee_id and (member is None or member.org_id != org_id):
            raise NotFound("That person isn't on this team.")
        conv.assignee_id = assignee_id
        if member:
            audit.record(db, org_id, "conversation.assigned", f"Gave the conversation with {client.name} to {member.name or member.email}.",
                         client_id=client.id, at=now, details={"member_id": member.id})
            notifications.notify(db, org_id, member.id, "assigned_conversation", f"You now look after the conversation with {client.name}.",
                                 client_id=client.id, by_member_id=by_member_id)
        else:
            audit.record(db, org_id, "conversation.assigned", f"Nobody looks after the conversation with {client.name} now.", client_id=client.id, at=now)
    if read is True:
        conv.read_at = now
    elif read is False:
        conv.read_at = None
    db.flush()
    return conv


# ---------------------------------------------------------------- what our team sees

def _member_names(db: Session, org_id: str) -> dict[str, str]:
    return {i: (n or e) for i, n, e in db.execute(select(m.OrgMember.id, m.OrgMember.name, m.OrgMember.email).where(m.OrgMember.org_id == org_id))}


def _conv_view(conv: m.Conversation | None, names: dict[str, str]) -> dict:
    if conv is None:
        return {"status": "open", "assignee": None, "unread": False, "last_message_at": None}
    return {"status": conv.status, "unread": unread(conv), "last_message_at": _aware(conv.last_message_at),
            "assignee": {"id": conv.assignee_id, "name": names.get(conv.assignee_id, "")} if conv.assignee_id else None}


def listing(db: Session, org_id: str, *, view: str = "open", member_id: str | None = None, mine: bool = False,
            unread_only: bool = False, limit: int = 200) -> dict:
    names = _member_names(db, org_id)
    q = (select(m.Conversation, m.Client).join(m.Client, m.Client.id == m.Conversation.client_id)
         .where(m.Conversation.org_id == org_id, m.Conversation.last_message_at.is_not(None)))
    if view in ("open", "done"):
        q = q.where(m.Conversation.status == view)
    if mine:
        q = q.where(m.Conversation.assignee_id == member_id)
    if unread_only:
        q = q.where(m.Conversation.last_inbound_at.is_not(None),
                    or_(m.Conversation.read_at.is_(None), m.Conversation.last_inbound_at > m.Conversation.read_at))
    rows = db.execute(q.order_by(m.Conversation.last_message_at.desc()).limit(limit)).all()
    items = []
    for conv, client in rows:
        last = db.scalar(select(m.Message).where(m.Message.conversation_id == conv.id).order_by(m.Message.created_at.desc()).limit(1))
        items.append({"client_id": client.id, "client_name": client.name, **_conv_view(conv, names),
                      "last": {"direction": last.direction, "channel": last.channel, "author_label": last.author_label,
                               "preview": " ".join(last.body.split())[:140], "status": last.status} if last else None})
    return {"items": items, "unread": summary(db, org_id)["unread"]}


def summary(db: Session, org_id: str) -> dict:
    n = db.scalar(select(func.count()).select_from(m.Conversation).where(
        m.Conversation.org_id == org_id, m.Conversation.status == "open", m.Conversation.last_inbound_at.is_not(None),
        or_(m.Conversation.read_at.is_(None), m.Conversation.last_inbound_at > m.Conversation.read_at)))
    return {"unread": n or 0}


def _message_view(msg: m.Message, contacts: dict[str, m.Contact], obs: dict[str, m.Onboarding]) -> dict:
    c = contacts.get(msg.contact_id) if msg.contact_id else None
    ob = obs.get(msg.onboarding_id) if msg.onboarding_id else None
    return {"kind": "message", "id": msg.id, "direction": msg.direction, "channel": msg.channel, "author_label": msg.author_label,
            "contact": {"id": c.id, "name": c.name} if c else None, "subject": msg.subject, "body": msg.body, "status": msg.status,
            "reason": msg.reason, "created_at": _aware(msg.created_at), "sent_at": _aware(msg.sent_at),
            "onboarding": {"id": ob.id, "title": ob.title} if ob else None}


def thread(db: Session, settings: Settings, org_id: str, client_id: str, *, before: dt.datetime | None = None, limit: int = 100) -> dict:
    """The conversation, the ways each contact can be reached, and the timeline (newest first): messages on every channel and
    the client-visible comments on the client's steps."""
    client = _client(db, org_id, client_id)
    conv = find(db, client.id)
    names = _member_names(db, org_id)
    contacts = {c.id: c for c in client.contacts}
    obs = {o.id: o for o in client.onboardings}
    items: list[dict] = []
    if conv is not None:
        q = select(m.Message).where(m.Message.conversation_id == conv.id)
        if before is not None:
            q = q.where(m.Message.created_at < before)
        items += [_message_view(x, contacts, obs) for x in db.scalars(q.order_by(m.Message.created_at.desc()).limit(limit))]
    if obs:
        q = (select(m.StepComment, m.Step).join(m.Step, m.Step.id == m.StepComment.step_id)
             .where(m.StepComment.org_id == org_id, m.Step.onboarding_id.in_(list(obs)), m.StepComment.client_visible.is_(True),
                    m.Step.visibility == "client"))
        if before is not None:
            q = q.where(m.StepComment.created_at < before)
        for c, step in db.execute(q.order_by(m.StepComment.created_at.desc()).limit(limit)):
            ob = obs[step.onboarding_id]
            items.append({"kind": "comment", "id": c.id, "direction": "in" if c.author_kind == "client" else "out", "channel": "comment",
                          "author_label": c.author_label, "body": c.body, "created_at": _aware(c.created_at),
                          "onboarding": {"id": ob.id, "title": ob.title}, "step": {"key": step.key, "title": step.title}})
    items.sort(key=lambda i: i["created_at"], reverse=True)
    items = items[:limit]
    return {
        "client": {"id": client.id, "name": client.name, "timezone": client.timezone},
        "conversation": _conv_view(conv, names),
        "reply_address": reply_address(settings, conv) if conv else None,
        "contacts": [{"id": c.id, "name": c.name, "role": c.role, "email": c.email, "phone": c.phone, "reach": reach(settings, c)}
                     for c in client.contacts],
        "items": items,
        "more": len(items) == limit,
    }


# ---------------------------------------------------------------- what a client sees in the portal

def portal_messages(db: Session, contact: m.Contact) -> list[dict]:
    """The messages between our team and this one contact, oldest first. Never another contact's, never a note, never a failed
    or waiting send."""
    conv = find(db, contact.client_id)
    if conv is None:
        return []
    q = (select(m.Message).where(m.Message.conversation_id == conv.id, m.Message.contact_id == contact.id,
                                 m.Message.status.in_(("received", "sent"))).order_by(m.Message.created_at.desc()).limit(200))
    return [{"id": x.id, "from": "you" if x.direction == "in" else "team", "channel": x.channel,
             "author_label": x.author_label if x.direction == "out" else contact.name, "body": x.body, "created_at": _aware(x.created_at)}
            for x in reversed(list(db.scalars(q)))]


# ---------------------------------------------------------------- webhooks

def twilio_signature_ok(auth_token: str, url: str, params: list[tuple[str, str]], signature: str) -> bool:
    data = url + "".join(k + v for k, v in sorted(params))
    expected = base64.b64encode(hmac.new(auth_token.encode(), data.encode(), hashlib.sha1).digest()).decode()
    return bool(signature) and hmac.compare_digest(expected, signature)


def svix_signature_ok(secret: str, msg_id: str, timestamp: str, signature_header: str, body: bytes, now: dt.datetime) -> bool:
    try:
        ts = int(timestamp)
        key = base64.b64decode(secret.removeprefix("whsec_"))
    except (TypeError, ValueError):
        return False
    if not msg_id or abs(now.timestamp() - ts) > SVIX_TOLERANCE:
        return False
    expected = base64.b64encode(hmac.new(key, f"{msg_id}.{timestamp}.".encode() + body, hashlib.sha256).digest()).decode()
    for part in (signature_header or "").split():
        version, _, sig = part.partition(",")
        if version == "v1" and hmac.compare_digest(sig, expected):
            return True
    return False


def handle_sms(db: Session, settings: Settings, params: dict[str, str], now: dt.datetime) -> m.Message | None:
    """A text to one of our numbers. Matched to a contact by their number, among the orgs that send from the number it was sent
    to; when the same person is a contact in several places, the conversation we wrote in most recently wins."""
    frm, to, sid = params.get("From", ""), params.get("To", ""), params.get("MessageSid") or params.get("SmsSid") or ""
    if not frm or not sid:
        return None
    org_ids = [o.id for o in db.scalars(select(m.Org)) if branding.sms_from(o, settings) == to]
    if not org_ids:
        return None
    found = [c for c in db.scalars(select(m.Contact).where(m.Contact.org_id.in_(org_ids), m.Contact.phone != "")) if to_e164(c.phone) == frm]
    if not found:
        log.info("A text from a number that isn't any contact's was ignored.")
        return None
    body = (params.get("Body") or "").strip()
    if body.upper().strip(" .!") in STOP_WORDS:
        for c in found:
            withdraw_sms_consent(db, c, now)

    def recency(c: m.Contact):
        conv = find(db, c.client_id)
        last = _aware(conv.last_message_at) if conv and conv.last_message_at else dt.datetime.min.replace(tzinfo=dt.timezone.utc)
        return (last, _aware(c.created_at))

    contact = max(found, key=recency)
    try:
        media = int(params.get("NumMedia") or 0)
    except ValueError:
        media = 0
    if media:
        body += f"\n(They also sent {media} picture{'s' if media != 1 else ''}, which can't be shown here.)"
    client = db.get(m.Client, contact.client_id)
    return receive(db, client, channel="sms", body=body, now=now, contact=contact, provider_ref=sid[:120],
                   by=audit.Who("client", contact.id, contact.name))


_QUOTE_STARTS = [
    re.compile(r"^On .{3,300}wrote:\s*$", re.S),
    re.compile(r"^-{2,}\s*Original Message\s*-{2,}", re.I),
    re.compile(r"^From:\s.+", re.I),
    re.compile(r"^_{10,}\s*$"),
    re.compile(r"^Sent from my ", re.I),
]


def reply_text(text: str) -> str:
    """The new part of an email reply: everything above the quoted message it answers."""
    lines = (text or "").replace("\r\n", "\n").split("\n")
    out: list[str] = []
    for i, line in enumerate(lines):
        s = line.strip()
        two = f"{s} {lines[i + 1].strip()}" if i + 1 < len(lines) else s  # "On ... <\naddress> wrote:" wraps in some mail apps
        if s.startswith(">") or any(p.match(s) or p.match(two) for p in _QUOTE_STARTS[:1]) or any(p.match(s) for p in _QUOTE_STARTS[1:]):
            break
        out.append(line)
    new = "\n".join(out).strip()
    return new or (text or "").strip()


def _html_text(page: str) -> str:
    if page.startswith("data:"):
        head, _, data = page.partition(",")
        try:
            page = base64.b64decode(data).decode("utf-8", "replace") if ";base64" in head else unquote(data)
        except ValueError:
            return ""
    page = re.sub(r"(?is)<(script|style|head)\b.*?</\1>", "", page)
    page = re.sub(r"(?i)<br\s*/?>|</p\s*>|</div\s*>", "\n", page)
    page = re.sub(r"(?i)<blockquote\b.*", "", page, flags=re.S)  # the quoted message, in most mail apps
    return html.unescape(re.sub(r"<[^>]+>", "", page))


def conversation_for_address(db: Session, settings: Settings, addresses: list[str]) -> m.Conversation | None:
    for a in addresses:
        hit = REPLY_ADDRESS.match(parseaddr(a or "")[1].lower())
        if hit and hit.group(2) == settings.inbound_email_domain:
            conv = db.scalar(select(m.Conversation).where(m.Conversation.reply_token == hit.group(1)))
            if conv is not None:
                return conv
    return None


def handle_email(db: Session, settings: Settings, notifier: Notifier, event: dict, now: dt.datetime) -> str:
    """Resend says an email arrived. 'stored', 'ignored' (not for any conversation, or already kept), or 'retry' (we couldn't
    fetch its body; Resend will send the event again)."""
    if event.get("type") != "email.received":
        return "ignored"
    data = event.get("data") or {}
    email_id = str(data.get("email_id") or "")
    addresses = [*(data.get("to") or []), *(data.get("cc") or []), *(data.get("received_for") or [])]
    conv = conversation_for_address(db, settings, [a for a in addresses if isinstance(a, str)])
    if conv is None or not email_id:
        return "ignored"
    if db.scalar(select(m.Message.id).where(m.Message.channel == "email", m.Message.provider_ref == email_id)):
        return "ignored"
    full = notifier.fetch_received_email(email_id)
    if full is None:
        return "retry"
    text = full.get("text") or _html_text(full.get("html") or "")
    body = reply_text(text)
    attachments = len(full.get("attachments") or data.get("attachments") or [])
    if attachments:
        body += f"\n(They also attached {attachments} file{'s' if attachments != 1 else ''}, which can't be shown here.)"
    sender = parseaddr(str(data.get("from") or ""))[1].lower()
    client = db.get(m.Client, conv.client_id)
    contact = next((c for c in client.contacts if c.email and c.email.strip().lower() == sender), None) if sender else None
    by = audit.Who("client", contact.id, contact.name) if contact else audit.Who("client", None, sender or "Unknown sender")
    msg = receive(db, client, channel="email", body=body, now=now, contact=contact, author_label=sender, subject=str(data.get("subject") or ""),
                  provider_ref=email_id[:120], by=by)
    return "stored" if msg else "ignored"
