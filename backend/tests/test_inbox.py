"""The inbox: one conversation per client, messages in by the portal, a text or an email, answers out on any channel the contact
can be reached on, and the two webhooks proving where they came from. Times are injected; nothing touches the network."""
import base64
import datetime as dt
import hashlib
import hmac
import json

import pytest
from sqlalchemy import select

from app import inbox, models as m
from app.notify import SendResult
from tests.helpers4 import NIGHT_ET, NOON_ET, make_world, token_in

SECRET = "whsec_" + base64.b64encode(b"k" * 32).decode()
DOMAIN = "reply.onboard.test"
HOOK_SMS = "https://onboard.test/api/hooks/twilio/sms"
PAT_PHONE = "+15551234567"


@pytest.fixture()
def w():
    world, client = make_world(inbound_email_domain=DOMAIN, resend_webhook_secret=SECRET)
    world.app.state.clock = lambda: NOON_ET
    with client:
        yield world


def portal(w, links, who="Pat Owner"):
    tok = w.api.post("/api/portal/exchange", json={"token": token_in(links[who]["url"])}).json()["session"]
    return {"Authorization": f"Bearer {tok}"}


def admin(w, org_id, auth_id="u-owner", name="Olive Owner"):
    with w.sm() as db:
        mem = m.OrgMember(org_id=org_id, auth_user_id=auth_id, email=f"{auth_id}@team.test", name=name, role="admin", source="local")
        db.add(mem)
        db.commit()
        return mem.id


def org_of(w, oid):
    return w.get(oid).org_id


def contact(w, client_id, name):
    with w.sm() as db:
        return db.scalar(select(m.Contact).where(m.Contact.client_id == client_id, m.Contact.name == name))


def twilio_post(w, params, signature=None, url=HOOK_SMS):
    data = url + "".join(f"{k}{params[k]}" for k in sorted(params))
    sig = signature or base64.b64encode(hmac.new(b"tok", data.encode(), hashlib.sha1).digest()).decode()
    return w.api.post("/api/hooks/twilio/sms", data=params, headers={"X-Twilio-Signature": sig})


def sms(frm=PAT_PHONE, body="Hi there", sid="SM1", to="+15550001111", **extra):
    return {"From": frm, "To": to, "Body": body, "MessageSid": sid, "AccountSid": "AC123", **extra}


def resend_post(w, event, *, secret=SECRET, ts=None, msg_id="msg_1"):
    raw = json.dumps(event)
    ts = str(ts if ts is not None else int(NOON_ET.timestamp()))
    key = base64.b64decode(secret.removeprefix("whsec_"))
    sig = base64.b64encode(hmac.new(key, f"{msg_id}.{ts}.{raw}".encode(), hashlib.sha256).digest()).decode()
    return w.api.post("/api/hooks/resend/inbound", content=raw,
                      headers={"svix-id": msg_id, "svix-timestamp": ts, "svix-signature": f"v1,{sig}", "content-type": "application/json"})


def received(to, email_id="em_00000001", sender="pat@acme.test", subject="Re: Your onboarding"):
    return {"type": "email.received", "created_at": "2026-11-10T17:00:00Z",
            "data": {"email_id": email_id, "from": sender, "to": [to], "cc": [], "subject": subject, "attachments": []}}


def thread(w, client_id):
    r = w.api.get(f"/api/clients/{client_id}/conversation")
    assert r.status_code == 200, r.text
    return r.json()


def reply_address(w, client_id):
    with w.sm() as db:
        conv = inbox.conversation(db, db.get(m.Client, client_id))
        db.commit()
        return f"reply+{conv.reply_token}@{DOMAIN}"


# ---------------------------------------------------------------- the portal

def test_a_client_writes_in_the_portal_and_the_onboarding_owner_hears_about_it_without_the_text(w):
    cl, oid, links = w.live()
    owner = admin(w, org_of(w, oid))
    w.api.put(f"/api/onboardings/{oid}/owner", json={"member_id": owner})
    h = portal(w, links)
    r = w.api.post("/api/portal/messages", json={"body": "Can we move the kick-off call to Friday?"}, headers=h)
    assert r.status_code == 201, r.text
    assert [x["body"] for x in r.json()["messages"]] == ["Can we move the kick-off call to Friday?"]

    t = thread(w, cl["id"])
    assert t["conversation"]["unread"] is True and t["conversation"]["status"] == "open"
    [msg] = [i for i in t["items"] if i["kind"] == "message"]
    assert (msg["direction"], msg["channel"], msg["contact"]["name"]) == ("in", "portal", "Pat Owner")
    assert msg["onboarding"]["id"] == oid

    with w.sm() as db:
        notes = list(db.scalars(select(m.Notification).where(m.Notification.member_id == owner, m.Notification.kind == "message")))
        events = list(db.scalars(select(m.AuditEvent).where(m.AuditEvent.action == "message.received")))
    assert len(notes) == 1 and notes[0].client_id == cl["id"]
    assert "Friday" not in notes[0].text and "Pat Owner" in notes[0].text  # our words, never theirs
    assert len(events) == 1 and events[0].actor_kind == "client" and "Friday" not in events[0].summary


def test_a_contact_sees_only_their_own_messages_in_the_portal(w):
    cl, oid, links = w.live()
    w.api.post("/api/portal/messages", json={"body": "From Pat"}, headers=portal(w, links))
    ivy = portal(w, links, "Ivy IT")
    w.api.post("/api/portal/messages", json={"body": "From Ivy"}, headers=ivy)
    pat_id = contact(w, cl["id"], "Pat Owner").id
    w.api.post(f"/api/clients/{cl['id']}/conversation/messages", json={"contact_id": pat_id, "channel": "portal", "body": "Hi Pat"})
    assert [x["body"] for x in w.api.get("/api/portal/messages", headers=ivy).json()["messages"]] == ["From Ivy"]
    pat = w.api.get("/api/portal/messages", headers=portal(w, links)).json()["messages"]
    assert [(x["from"], x["body"]) for x in pat] == [("you", "From Pat"), ("team", "Hi Pat")]


def test_portal_messages_are_redacted_and_wake_a_quiet_onboarding(w):
    cl, oid, links = w.live()
    with w.sm() as db:
        db.get(m.Onboarding, oid).attention = "nudges_exhausted"
        db.commit()
    w.api.post("/api/portal/messages", json={"body": "my key is sk_live_abcdefghijklmnop1234"}, headers=portal(w, links))
    [msg] = thread(w, cl["id"])["items"]
    assert "sk_live" not in msg["body"] and "[redacted]" in msg["body"]
    ob = w.get(oid)
    assert ob.attention is None and inbox._aware(ob.last_activity_at) == NOON_ET


def test_the_portal_needs_a_session_and_an_empty_message_is_refused(w):
    _, _, links = w.live()
    assert w.api.get("/api/portal/messages").status_code == 401
    assert w.api.post("/api/portal/messages", json={"body": "   "}, headers=portal(w, links)).status_code == 422


# ---------------------------------------------------------------- our team answers

def test_an_email_answer_comes_from_the_brand_and_replies_come_back_to_the_conversation(w):
    cl, oid, links = w.live()
    w.api.post("/api/portal/messages", json={"body": "Question"}, headers=portal(w, links))
    w.notifier.emails.clear()
    pat = contact(w, cl["id"], "Pat Owner")
    r = w.api.post(f"/api/clients/{cl['id']}/conversation/messages", json={"contact_id": pat.id, "channel": "email", "body": "Friday works."})
    assert r.status_code == 201 and r.json()["status"] == "sent", r.text
    [mail] = w.notifier.emails
    assert mail["to"] == "pat@acme.test" and "Friday works." in mail["text"]
    assert mail["reply_to"] == reply_address(w, cl["id"])
    assert mail["subject"].startswith("A message from")
    t = thread(w, cl["id"])
    assert t["conversation"]["unread"] is False  # answering it read it
    with w.sm() as db:
        assert db.scalar(select(m.AuditEvent.summary).where(m.AuditEvent.action == "message.sent")) == "Sent Pat Owner a message by email."


def test_reminder_emails_carry_the_conversation_s_reply_address(w):
    cl, oid, _ = w.live()
    w.api.post(f"/api/onboardings/{oid}/nudge")
    mails = [e for e in w.notifier.emails if e["to"] == "pat@acme.test" or e["to"] == "ivy@acme.test"]
    assert mails and all(e["reply_to"] == reply_address(w, cl["id"]) for e in mails)


def test_without_email_replies_set_up_reminders_keep_the_org_s_own_reply_address(w):
    world, client = make_world()
    with client:
        cl, oid, _ = world.live()
        assert world.api.put("/api/org", json={"reply_to_email": "hello@acme-agency.test"}).status_code == 200
        world.api.post(f"/api/onboardings/{oid}/nudge")
        assert world.notifier.emails and all(e["reply_to"] == "hello@acme-agency.test" for e in world.notifier.emails)
        assert thread(world, cl["id"])["reply_address"] is None


def test_a_text_needs_recorded_consent_and_says_why_not(w):
    cl, _, _ = w.live()
    ivy = contact(w, cl["id"], "Ivy IT")
    with w.sm() as db:
        db.get(m.Contact, ivy.id).phone = "555 222 3333"
        db.commit()
    r = w.api.post(f"/api/clients/{cl['id']}/conversation/messages", json={"contact_id": ivy.id, "channel": "sms", "body": "Hi"})
    assert r.status_code == 409 and r.json()["detail"] == "They haven't agreed to texts."
    reach = {c["name"]: c["reach"] for c in thread(w, cl["id"])["contacts"]}
    assert reach["Ivy IT"]["sms"] == "They haven't agreed to texts." and reach["Pat Owner"]["sms"] is None
    assert w.notifier.sms == []


def test_a_text_written_at_night_waits_for_the_morning_and_goes_once(w):
    cl, _, _ = w.live()
    w.app.state.clock = lambda: NIGHT_ET
    pat = contact(w, cl["id"], "Pat Owner")
    r = w.api.post(f"/api/clients/{cl['id']}/conversation/messages", json={"contact_id": pat.id, "channel": "sms", "body": "Morning call?"})
    assert r.json()["status"] == "queued" and w.notifier.sms == []
    assert inbox.send_queued(w.sm, w.settings, w.notifier, now=NIGHT_ET) == {"sent": 0, "failed": 0, "waiting": 1}
    assert inbox.send_queued(w.sm, w.settings, w.notifier, now=NOON_ET)["sent"] == 1
    assert inbox.send_queued(w.sm, w.settings, w.notifier, now=NOON_ET)["sent"] == 0
    assert w.notifier.sms == [(PAT_PHONE, "Voicent: Morning call?")]


def test_a_queued_text_to_someone_who_withdrew_consent_is_not_sent(w):
    cl, _, _ = w.live()
    w.app.state.clock = lambda: NIGHT_ET
    pat = contact(w, cl["id"], "Pat Owner")
    w.api.post(f"/api/clients/{cl['id']}/conversation/messages", json={"contact_id": pat.id, "channel": "sms", "body": "Later"})
    with w.sm() as db:
        db.get(m.Contact, pat.id).sms_consent = False
        db.commit()
    assert inbox.send_queued(w.sm, w.settings, w.notifier, now=NOON_ET)["failed"] == 1
    assert w.notifier.sms == []


def test_a_text_refused_because_they_replied_stop_withdraws_consent(w):
    cl, _, _ = w.live()
    pat = contact(w, cl["id"], "Pat Owner")
    w.notifier.sms_results.append(SendResult(False, "This person has replied STOP, so no more texts.", opted_out=True))
    r = w.api.post(f"/api/clients/{cl['id']}/conversation/messages", json={"contact_id": pat.id, "channel": "sms", "body": "Hello?"})
    assert r.json()["status"] == "failed" and r.json()["reason"] == "This person has replied STOP, so no more texts."
    assert contact(w, cl["id"], "Pat Owner").sms_consent is False


def test_another_client_s_contact_or_another_org_s_client_is_not_found(w):
    cl, _, _ = w.live()
    other, _, _ = w.live(name="Other Co")
    theirs = contact(w, other["id"], "Pat Owner")
    r = w.api.post(f"/api/clients/{cl['id']}/conversation/messages", json={"contact_id": theirs.id, "channel": "portal", "body": "x"})
    assert r.status_code == 404
    with w.sm() as db:
        org = m.Org(name="Elsewhere", slug="elsewhere")
        db.add(org)
        db.flush()
        stranger = m.Client(org_id=org.id, name="Not yours")
        db.add(stranger)
        db.commit()
        sid = stranger.id
    assert w.api.get(f"/api/clients/{sid}/conversation").status_code == 404
    assert w.api.patch(f"/api/clients/{sid}/conversation", json={"status": "done"}).status_code == 404


# ---------------------------------------------------------------- the list, assignment, done

def test_the_list_filters_by_unread_mine_and_done_and_a_new_message_reopens_a_done_one(w):
    a, _, la = w.live(name="Alpha")
    b, _, lb = w.live(name="Beta")
    w.api.post("/api/portal/messages", json={"body": "a"}, headers=portal(w, la))
    w.api.post("/api/portal/messages", json={"body": "b"}, headers=portal(w, lb))
    assert [i["client_name"] for i in w.api.get("/api/inbox").json()["items"]] == ["Beta", "Alpha"]
    assert w.api.get("/api/inbox/summary").json() == {"unread": 2}

    w.api.patch(f"/api/clients/{a['id']}/conversation", json={"read": True})
    assert [i["client_name"] for i in w.api.get("/api/inbox?unread=true").json()["items"]] == ["Beta"]
    w.api.patch(f"/api/clients/{b['id']}/conversation", json={"status": "done"})
    assert [i["client_name"] for i in w.api.get("/api/inbox").json()["items"]] == ["Alpha"]
    assert [i["client_name"] for i in w.api.get("/api/inbox?view=done").json()["items"]] == ["Beta"]

    w.api.post("/api/portal/messages", json={"body": "b again"}, headers=portal(w, lb))
    assert {i["client_name"] for i in w.api.get("/api/inbox").json()["items"]} == {"Alpha", "Beta"}
    item = w.api.get("/api/inbox").json()["items"][0]
    assert item["last"]["preview"] == "b again" and item["unread"] is True


def test_assigning_a_conversation_tells_the_assignee_and_they_hear_of_new_messages_first(w):
    cl, oid, links = w.live()
    org = org_of(w, oid)
    owner, helper = admin(w, org), admin(w, org, "u-helper", "Hal Helper")
    w.api.put(f"/api/onboardings/{oid}/owner", json={"member_id": owner})
    r = w.api.patch(f"/api/clients/{cl['id']}/conversation", json={"assignee_id": helper})
    assert r.status_code == 200 and r.json()["assignee"] == {"id": helper, "name": "Hal Helper"}
    w.api.post("/api/portal/messages", json={"body": "hello"}, headers=portal(w, links))
    with w.sm() as db:
        kinds = {(n.member_id, n.kind) for n in db.scalars(select(m.Notification).where(m.Notification.kind.in_(("message", "assigned_conversation"))))}
    assert kinds == {(helper, "assigned_conversation"), (helper, "message")}
    assert w.api.patch(f"/api/clients/{cl['id']}/conversation", json={"assignee_id": "nobody"}).status_code == 404
    assert w.api.patch(f"/api/clients/{cl['id']}/conversation", json={"assignee_id": None}).json()["assignee"] is None


def test_with_no_owner_every_admin_hears_of_a_new_message(w):
    _, oid, links = w.live()
    org = org_of(w, oid)
    a, b = admin(w, org, "u-a", "A"), admin(w, org, "u-b", "B")
    w.api.post("/api/portal/messages", json={"body": "anyone?"}, headers=portal(w, links))
    with w.sm() as db:
        assert {n.member_id for n in db.scalars(select(m.Notification).where(m.Notification.kind == "message"))} == {a, b}


def test_the_timeline_shows_client_visible_step_comments_but_never_team_notes(w):
    cl, oid, links = w.live()
    w.api.post("/api/portal/steps/basics/comments", json={"body": "Which name do you mean?"}, headers=portal(w, links))
    w.api.post(f"/api/onboardings/{oid}/steps/basics/comments", json={"body": "The trading name.", "client_visible": True})
    w.api.post(f"/api/onboardings/{oid}/steps/basics/comments", json={"body": "secret team note", "client_visible": False})
    w.api.post(f"/api/onboardings/{oid}/steps/build/comments", json={"body": "internal step talk"})
    items = thread(w, cl["id"])["items"]
    assert [(i["kind"], i["direction"], i["body"]) for i in items] == [("comment", "out", "The trading name."), ("comment", "in", "Which name do you mean?")]
    assert items[0]["step"] == {"key": "basics", "title": "Company basics"}


# ---------------------------------------------------------------- texts coming in

def test_a_text_back_lands_in_the_client_s_conversation_once(w):
    cl, _, _ = w.live()
    assert twilio_post(w, sms(body="Running late, will finish tonight")).status_code == 200
    assert twilio_post(w, sms(body="Running late, will finish tonight")).status_code == 200  # Twilio retried
    [msg] = thread(w, cl["id"])["items"]
    assert (msg["channel"], msg["contact"]["name"], msg["body"]) == ("sms", "Pat Owner", "Running late, will finish tonight")


def test_a_text_with_a_bad_signature_or_from_another_account_is_refused(w):
    cl, _, _ = w.live()
    assert twilio_post(w, sms(), signature="bad").status_code == 403
    assert twilio_post(w, sms(AccountSid="ACsomeoneelse")).status_code == 403
    assert twilio_post(w, sms(), url="https://elsewhere.test/api/hooks/twilio/sms").status_code == 403
    assert thread(w, cl["id"])["items"] == []


def test_a_text_from_an_unknown_number_is_dropped_and_stop_withdraws_consent(w):
    cl, _, _ = w.live()
    assert twilio_post(w, sms(frm="+15559999999", sid="SMx")).status_code == 200
    with w.sm() as db:
        assert db.scalar(select(m.Message.id)) is None
    twilio_post(w, sms(body="STOP", sid="SM2"))
    pat = contact(w, cl["id"], "Pat Owner")
    assert pat.sms_consent is False and pat.sms_consent_source.startswith("replied STOP")


def test_a_text_goes_to_the_conversation_we_wrote_in_last_when_a_number_is_on_two_clients(w):
    a, _, _ = w.live(name="Alpha")
    b, _, _ = w.live(name="Beta")
    pat_b = contact(w, b["id"], "Pat Owner")
    w.api.post(f"/api/clients/{b['id']}/conversation/messages", json={"contact_id": pat_b.id, "channel": "portal", "body": "hi"})
    twilio_post(w, sms(sid="SM9", body="answer"))
    assert [i["body"] for i in thread(w, b["id"])["items"]] == ["answer", "hi"]
    assert thread(w, a["id"])["items"] == []


def test_the_text_hook_is_off_without_texting_set_up():
    world, client = make_world(twilio_account_sid="", twilio_auth_token="", twilio_from_number="")
    with client:
        assert world.api.post("/api/hooks/twilio/sms", data=sms()).status_code == 404


# ---------------------------------------------------------------- emails coming in

def test_an_email_reply_keeps_only_the_new_part_and_finds_its_contact(w):
    cl, _, _ = w.live()
    to = reply_address(w, cl["id"])
    w.notifier.received["em_00000001"] = {
        "text": "Sounds good, see you Friday.\n\nOn Tue, Nov 10, 2026 at 9:00 AM Voicent <hi@onboard.test> wrote:\n> Can we meet?\n",
        "attachments": [{"id": "a1"}]}
    r = resend_post(w, received(to, sender="PAT@acme.test"))
    assert r.status_code == 200 and r.json()["outcome"] == "stored", r.text
    [msg] = thread(w, cl["id"])["items"]
    assert msg["contact"]["name"] == "Pat Owner" and msg["subject"] == "Re: Your onboarding"
    assert msg["body"].startswith("Sounds good, see you Friday.") and "Can we meet" not in msg["body"]
    assert "attached 1 file" in msg["body"]
    assert resend_post(w, received(to)).json()["outcome"] == "ignored"  # delivered twice, kept once
    assert w.notifier.fetched == ["em_00000001"]


def test_an_email_reply_from_someone_else_is_kept_under_their_address(w):
    cl, _, _ = w.live()
    w.notifier.received["em_00000002"] = {"text": "I'm Pat's assistant."}
    resend_post(w, received(reply_address(w, cl["id"]), email_id="em_00000002", sender="assistant@acme.test"))
    [msg] = thread(w, cl["id"])["items"]
    assert msg["contact"] is None and msg["author_label"] == "assistant@acme.test"


def test_email_hook_refuses_bad_or_stale_signatures_and_ignores_unknown_addresses(w):
    cl, _, _ = w.live()
    to = reply_address(w, cl["id"])
    w.notifier.received["em_00000001"] = {"text": "hi"}
    other = "whsec_" + base64.b64encode(b"x" * 32).decode()
    assert resend_post(w, received(to), secret=other).status_code == 403
    assert resend_post(w, received(to), ts=int(NOON_ET.timestamp()) - 3600).status_code == 403
    assert resend_post(w, received(f"reply+{'0' * 24}@{DOMAIN}")).json()["outcome"] == "ignored"
    assert resend_post(w, received(to.replace(DOMAIN, "evil.test"))).json()["outcome"] == "ignored"
    assert resend_post(w, {"type": "email.sent", "data": {}}).json()["outcome"] == "ignored"
    assert thread(w, cl["id"])["items"] == [] and w.notifier.fetched == []


def test_when_the_body_can_t_be_fetched_resend_is_asked_to_try_again(w):
    cl, _, _ = w.live()
    w.notifier.received["em_00000001"] = None
    assert resend_post(w, received(reply_address(w, cl["id"]))).status_code == 503
    assert thread(w, cl["id"])["items"] == []


def test_the_email_hook_is_off_until_its_settings_are_set():
    world, client = make_world()
    with client:
        assert world.api.post("/api/hooks/resend/inbound", json={}).status_code == 404


def test_reply_text_cuts_common_quote_styles():
    assert inbox.reply_text("Yes\n\n-----Original Message-----\nFrom: x") == "Yes"
    assert inbox.reply_text("Yes\nOn Tue, Nov 10, 2026 at 9:00 AM Voicent <\nhi@x.test> wrote:\n> q") == "Yes"
    assert inbox.reply_text("> only a quote") == "> only a quote"  # nothing new: keep it all rather than lose it


def test_settings_half_set_turn_email_replies_off_with_a_warning():
    from app.config import Settings
    s = Settings(inbound_email_domain=DOMAIN, resend_api_key="re_x", resend_from="a <a@b.test>")
    assert not s.inbound_email_enabled and any("RESEND_WEBHOOK_SECRET" in x for x in s.optional_warnings())
    s = Settings(inbound_email_domain=DOMAIN, resend_webhook_secret=SECRET, resend_api_key="re_x", resend_from="a <a@b.test>")
    assert s.inbound_email_enabled and not [x for x in s.optional_warnings() if x.startswith("Inbox email")]
