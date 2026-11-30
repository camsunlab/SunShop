"""
Request lifecycle. Every status change goes through here so the rules, the audit
trail and the email notifications stay in one place.
"""
import logging

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.mail import send_mail
from django.db import transaction
from django.utils import timezone

from .models import Event, Method, Status

log_ = logging.getLogger(__name__)

PI_GROUP = "PI"
PURCHASER_GROUP = "Purchaser"


class WorkflowError(Exception):
    pass


# ---------------------------------------------------------------- roles

def is_pi(user):
    return user.is_superuser or user.groups.filter(name=PI_GROUP).exists()


def is_purchaser(user):
    return user.is_superuser or user.groups.filter(name=PURCHASER_GROUP).exists()


def _group_emails(group):
    users = get_user_model().objects.filter(groups__name=group, is_active=True).exclude(email="")
    return list(users.values_list("email", flat=True))


def pi_emails():
    return _group_emails(PI_GROUP)


def purchaser_emails():
    return _group_emails(PURCHASER_GROUP)


# ---------------------------------------------------------------- permissions

EDITABLE_STATUSES = (Status.AWAITING_PI, Status.CHANGES_REQUESTED, Status.TO_ORDER, Status.AWAITING_REIMBURSEMENT)
DELETABLE_STATUSES = EDITABLE_STATUSES + (Status.REJECTED, Status.CANCELLED, Status.BOUGHT_AT_STORE)


def can_edit(req, user):
    """The requester can fix their request until it's been ordered / paid. Saving resubmits it, so an
    approved request that's changed goes back to the PI."""
    if req.requester_id != user.id and not is_purchaser(user):
        return False
    return req.status in EDITABLE_STATUSES


def can_delete(req, user):
    """A request can be deleted outright only if nothing has come of it: it was never approved, ordered or
    imported. Otherwise it should be cancelled, so the record (and the spending history) is kept."""
    if req.requester_id != user.id and not (is_purchaser(user) or user.is_staff):
        return False
    if req.is_imported or req.ordered_at is not None or req.status not in DELETABLE_STATUSES:
        return False
    # A PI decision only blocks deletion if it was an approval.
    return req.pi_decision_at is None or req.status in (Status.CHANGES_REQUESTED, Status.REJECTED)


def can_amend(req, user):
    """The purchaser can correct a request once it's past approval (before that, it's edited and resubmitted)."""
    return is_purchaser(user) and req.status not in (Status.AWAITING_PI, Status.CHANGES_REQUESTED)


def available_actions(req, user):
    """Names of actions `user` may take on `req` right now."""
    mine = req.requester_id == user.id
    actions = []
    if req.status == Status.AWAITING_PI and is_pi(user):
        actions += ["approve", "request_changes", "reject"]
    if req.status == Status.TO_ORDER and is_purchaser(user):
        actions.append("ordered")
    if req.status == Status.ORDERED and (mine or is_purchaser(user)):
        actions.append("received")
    if req.status == Status.AWAITING_REIMBURSEMENT and is_purchaser(user):
        actions.append("reimbursed")
    if req.is_open and req.status != Status.ORDERED and (mine or is_purchaser(user)):
        actions.append("cancel")
    elif req.unconfirmed_import and req.status != Status.CANCELLED and is_purchaser(user):
        actions.append("cancel")  # imported PR that turns out never to have been ordered
    return actions


# ---------------------------------------------------------------- transitions

def log(req, user, action, message=""):
    return Event.objects.create(request=req, actor=user, action=action, message=message)


def route(req):
    """Set the starting status for a new / resubmitted request based on its tier."""
    req.recalculate()
    if req.tier_info.needs_pi:
        req.status = Status.AWAITING_PI
    elif req.method == Method.STORE:
        req.status = Status.BOUGHT_AT_STORE
    elif req.method == Method.REIMBURSEMENT:
        req.status = Status.AWAITING_REIMBURSEMENT
    else:
        req.status = Status.TO_ORDER
    # Any earlier approval no longer applies to a changed request.
    req.pi_decision_at = req.pi_decision_by = None
    req.pi_comment = ""


def submit(req, user, resubmit=False, changes=()):
    route(req)
    req.save()
    tier = req.tier_info
    log(req, user, "resubmitted" if resubmit else "submitted",
        "\n".join([f"£{req.total:,.2f} – {tier.label} purchase ({tier.range_label}).", *changes]))

    if tier.needs_pi:
        cc = purchaser_emails() if tier.cc_purchaser else []
        notify(req, pi_emails(), f"Approval needed: {req.item_name} (£{req.total:,.2f})",
               f"{user_name(req.requester)} has {'re' if resubmit else ''}submitted a purchase request that needs your approval.",
               cc=cc)
    elif req.status in (Status.TO_ORDER, Status.AWAITING_REIMBURSEMENT):
        notify(req, purchaser_emails(), f"New small purchase: {req.item_name} (£{req.total:,.2f})",
               f"{user_name(req.requester)} submitted a small purchase – {req.get_status_display().lower()}.")


def perform(req, user, action, data=None, files=None):
    """Run `action` on `req` as `user`. `data` is the cleaned form data for that action."""
    if action not in available_actions(req, user):
        raise WorkflowError("You can't do that on this request right now.")
    data = data or {}
    note = data.get("note", "")
    now = timezone.now()

    if action == "approve":
        req.pi_decision_by, req.pi_decision_at, req.pi_comment = user, now, note
        req.status = Status.TO_ORDER
        req.save()
        log(req, user, "approved", note)
        notify(req, [req.requester.email], f"Approved: {req.item_name}",
               f"{user_name(user)} approved your request. It's now with the purchaser to order.")
        notify(req, purchaser_emails(), f"Ready to order: {req.item_name} (£{req.total:,.2f})",
               f"Approved by {user_name(user)}.")

    elif action in ("request_changes", "reject"):
        if not note:
            raise WorkflowError("Please add a comment explaining why.")
        req.pi_decision_by, req.pi_decision_at, req.pi_comment = user, now, note
        req.status = Status.CHANGES_REQUESTED if action == "request_changes" else Status.REJECTED
        req.save()
        log(req, user, "changes requested" if action == "request_changes" else "rejected", note)
        notify(req, [req.requester.email], f"{req.get_status_display()}: {req.item_name}",
               f"{user_name(user)}: {note}")

    elif action == "ordered":
        req.purchaser = user
        req.ordered_at = data.get("ordered_at") or now.date()
        req.order_reference = data.get("order_reference", "")
        req.actual_price = data.get("actual_price")
        req.replacement_purchased = bool(data.get("replacement_purchased"))
        req.replacement_details = data.get("replacement_details", "") if req.replacement_purchased else ""
        req.status = Status.ORDERED
        req.save()
        details = [
            req.order_reference and f"Ref {req.order_reference}",
            req.actual_price is not None and f"Actual price £{req.actual_price:,.2f}",
            req.replacement_purchased and f"Replacement purchased instead: {req.replacement_details}",
            note,
        ]
        log(req, user, "ordered", " – ".join(filter(None, details)))
        body = f"{user_name(user)} placed the order."
        if req.replacement_purchased:
            body += f"\n\nThe requested item wasn't available, so a replacement was purchased instead:\n{req.replacement_details}"
        notify(req, [req.requester.email], f"Ordered{' (replacement)' if req.replacement_purchased else ''}: {req.item_name}", body)

    elif action == "received":
        req.received_by = user
        req.received_at = data.get("received_at") or now.date()
        req.status = Status.RECEIVED
        req.save()
        log(req, user, "received", note)

    elif action == "reimbursed":
        req.status = Status.REIMBURSED
        req.save()
        log(req, user, "reimbursed", note)
        notify(req, [req.requester.email], f"Reimbursed: {req.item_name}", "Your reimbursement has been processed.")

    elif action == "cancel":
        req.status = Status.CANCELLED
        req.save()
        log(req, user, "cancelled", note)

    return req


LONG_TEXT_FIELDS = ("spec", "notes", "replacement_details")


def _show(value):
    if value is None or value == "":
        return "(blank)"
    if isinstance(value, bool):
        return "yes" if value else "no"
    if hasattr(value, "strftime"):
        return f"{value.day} {value:%b %Y}"  # e.g. 3 Nov 2026 (%-d isn't available on Windows)
    return str(value)


def snapshot(req, fields):
    """The current values of `fields` on `req`, to pass to describe_changes() after a form updates it."""
    return {name: getattr(req, name) for name in fields}


def describe_changes(req, before):
    """Human-readable list of what differs between `before` (from snapshot()) and `req` now."""
    labels = {f.name: f.verbose_name for f in req._meta.fields}
    changes = []
    for name, old in before.items():
        if name not in labels:
            continue
        new = getattr(req, name)
        if old == new or (old in (None, "") and new in (None, "")):
            continue
        label = labels[name][:1].upper() + labels[name][1:]
        if name in LONG_TEXT_FIELDS:
            changes.append(f"{label} updated")
        else:
            changes.append(f"{label}: {_show(old)} → {_show(new)}")
    return changes


def resubmit(req, user, before):
    """The requester has edited their request (`req`, already updated in memory): record what changed
    and send it through approval again."""
    was_ready = before.get("status") == Status.TO_ORDER
    submit(req, user, resubmit=True, changes=describe_changes(req, before))
    if was_ready and req.status == Status.AWAITING_PI:
        notify(req, purchaser_emails(), f"Don't order yet: {req.item_name}",
               f"{user_name(user)} changed this request after it was approved, so it has gone back to the PI. "
               "It'll come back to you once it's approved again.")


def delete(req, user):
    """Delete a request that never went anywhere (see can_delete), and tell anyone waiting on it."""
    if not can_delete(req, user):
        raise WorkflowError("This request can't be deleted – cancel it instead.")
    if req.status == Status.AWAITING_PI:
        to = pi_emails() + (purchaser_emails() if req.tier_info.cc_purchaser else [])
    elif req.status in (Status.TO_ORDER, Status.AWAITING_REIMBURSEMENT):
        to = purchaser_emails()
    else:
        to = []
    if req.requester_id != user.id:
        to.append(req.requester.email)
    to = [e for e in dict.fromkeys(to) if e != user.email]
    notify(req, to, f"Request deleted: {req.item_name}",
           f"{user_name(user)} deleted this request, so there's nothing more to do on it.", link=False)
    log_.info("Request #%s (%s, £%s) deleted by %s", req.pk, req.item_name, req.total, user_name(user))
    files = [a.file for a in req.attachments.all()]
    req.delete()
    # Remove the uploaded files too, but only once the deletion has definitely happened.
    transaction.on_commit(lambda: [f.storage.delete(f.name) for f in files if f.name])


def amend(req, user, before, reason):
    """
    Save a purchaser's corrections to `req` (already updated in memory) and record what changed.
    `before` maps field name -> value before the change. The status is left alone, unless the change
    means the request now needs PI approval it hasn't had - then it goes back to the PI.
    """
    old_tier = before.pop("tier")
    changes = describe_changes(req, before)
    if not changes:
        return []

    req.save()  # recalculates the total and tier
    needs_approval = (req.status in (Status.TO_ORDER, Status.AWAITING_REIMBURSEMENT) and req.tier_info.needs_pi
                      and (req.pi_decision_at is None or req.tier > old_tier))
    log(req, user, "amended", "\n".join(changes + [f"Reason: {reason}"]))
    if needs_approval:
        submit(req, user, resubmit=True)
    if req.requester_id != user.id:
        body = (f"{user_name(user)} corrected your request:\n\n" + "\n".join(f"- {c}" for c in changes)
                + f"\n\nReason: {reason}")
        if needs_approval:
            body += "\n\nThe new total needs PI approval, so it has gone back to the PI."
        notify(req, [req.requester.email], f"Request amended: {req.item_name}", body)
    return changes


def comment(req, user, message):
    log(req, user, "comment", message)
    recipients = {req.requester.email}
    if req.tier_info.needs_pi:
        recipients.update(pi_emails())
    if req.tier >= 3 or req.status not in (Status.AWAITING_PI, Status.CHANGES_REQUESTED):
        recipients.update(purchaser_emails())
    recipients.discard(user.email)
    notify(req, recipients, f"New comment on: {req.item_name}", f"{user_name(user)}: {message}")


# ---------------------------------------------------------------- email

def user_name(user):
    return user.get_full_name() or user.username


def site_url(req):
    return settings.SUNSHOP_SITE_URL.rstrip("/") + req.get_absolute_url()


def notify(req, to, subject, body, cc=(), link=True):
    to = [e for e in to if e]
    cc = [e for e in cc if e and e not in to]
    if not to and not cc:
        return
    body = f"{body}\n\n#{req.pk} {req.item_name} – £{req.total:,.2f}\n{site_url(req) if link else ''}\n"
    # cc'd people are sent the same message; send_mail has no cc argument.
    # A mail problem shouldn't stop the request going through, but it should show up in the log.
    try:
        send_mail(f"[SunShop] {subject}", body, None, to + cc)
    except Exception:
        log_.exception("Couldn't send email %r to %s", subject, ", ".join(to + cc))

