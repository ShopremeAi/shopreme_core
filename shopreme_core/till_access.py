"""
Till access: tills sync with their own key, never with a person's login.

A till sends
    Authorization: token <api_key>:<api_secret>
    Frappe-Authorization-Source: Shopreme Till
The platform checks the key against the Shopreme Till record (frappe/auth.py,
validate_api_key_secret) and runs the request as that record's `user`, the one
technical account below. The cashier is only recorded on each document.

See docs/till-access-design.md in the POS project.
"""

import frappe
from frappe import _
from frappe.utils import get_datetime, now_datetime


def combine_datetime(posting_date, posting_time):
    """posting_time comes back as a timedelta from the database."""
    return get_datetime(f"{posting_date} {posting_time}".split(".")[0])


TILL_DOCTYPE = "Shopreme Till"
TILL_USER = "tills@shopreme.invalid"
TILL_MANAGER_ROLE = "Shopreme Till Manager"
# What the platform's own POS code needs to read and close shifts. A till key can
# still only reach the functions in TILL_API (see guard_till_session).
TILL_USER_ROLES = ("Sales User", "Sales Manager", "Accounts User", "Stock User")
TILL_API = "shopreme_core.till_api."
# Records a till creates on behalf of a cashier: they belong to the cashier.
OWNED_DOCTYPES = ("POS Invoice", "POS Opening Entry", "POS Closing Entry", "Customer", "Contact", "Address")
MARKED_DOCTYPES = ("POS Invoice", "POS Opening Entry", "POS Closing Entry")


# ---------------------------------------------------------------------------
# Request guard (auth_hooks): a till key reaches our till functions only
# ---------------------------------------------------------------------------

def guard_till_session():
    """Refuse every request made as the till account that is not a till function.

    Runs after the platform has checked the key, so the session user is known.
    Also covers `cmd=` requests, which the platform runs before looking at the path.
    """
    if frappe.session.user != TILL_USER:
        return
    request = getattr(frappe.local, "request", None)
    if request is None:  # background job, not a request
        return
    cmd = (frappe.form_dict or {}).get("cmd")
    if cmd:
        allowed = str(cmd).startswith(TILL_API)
    else:
        path = request.path or ""
        allowed = path.startswith("/api/method/" + TILL_API) or path.startswith("/api/v2/method/" + TILL_API)
    if not allowed:
        frappe.throw(_("A till key can only be used for till sync."), frappe.PermissionError)


# ---------------------------------------------------------------------------
# Which till is calling
# ---------------------------------------------------------------------------

def current_till(required=False):
    """The Shopreme Till that sent this request, or None for any other caller."""
    if hasattr(frappe.local, "shopreme_till"):
        till = frappe.local.shopreme_till
    else:
        till = None
        if frappe.session.user == TILL_USER and frappe.get_request_header("Frappe-Authorization-Source") == TILL_DOCTYPE:
            parts = (frappe.get_request_header("Authorization") or "").split(" ")
            if len(parts) == 2 and parts[0].lower() == "token" and ":" in parts[1]:
                api_key = parts[1].split(":", 1)[0]
                till = frappe.db.get_value(
                    TILL_DOCTYPE, {"api_key": api_key, "enabled": 1},
                    ["name", "pos_profile", "company", "device_id"], as_dict=True,
                )
        frappe.local.shopreme_till = till
    if required and not till:
        frappe.throw(_("Only a linked till may call this."), frappe.PermissionError)
    return till


# ---------------------------------------------------------------------------
# Records sent by a till: checked, owned by the cashier, marked
# ---------------------------------------------------------------------------

def begin_record(cashier, payload=None):
    """Called by the receiver before it creates a record for a till.

    Checks the cashier and the POS Profile, and remembers the cashier as owner.
    A disabled cashier or POS Profile does not stop the record: it is marked.
    """
    till = current_till(required=True)
    if not cashier:
        frappe.throw(_("The till did not say which cashier made this record."))
    user = frappe.db.get_value("User", cashier, ["name", "enabled", "custom_shopreme_pos_user"], as_dict=True)
    if not user:
        frappe.throw(_("Unknown cashier {0}.").format(cashier))
    if not user.custom_shopreme_pos_user:
        frappe.throw(_("{0} is not a POS user. Tick POS User on the user.").format(cashier))
    profile = (payload or {}).get("pos_profile")
    if profile and profile != till.pos_profile:
        frappe.throw(_("This till is linked to POS Profile {0}, not {1}.").format(till.pos_profile, profile))
    frappe.local.shopreme_owner = user.name
    frappe.local.shopreme_marks = {
        "custom_shopreme_till": till.name,
        "custom_shopreme_cashier_disabled": 0 if user.enabled else 1,
        "custom_shopreme_profile_disabled": 1 if frappe.db.get_value("POS Profile", till.pos_profile, "disabled") else 0,
    }
    return user.name


def end_record():
    frappe.local.shopreme_owner = None
    frappe.local.shopreme_marks = None


def set_owner_and_marks(doc, method=None):
    """doc_events before_insert for all DocTypes: runs after the platform set the owner."""
    owner = getattr(frappe.local, "shopreme_owner", None)
    if not owner or frappe.session.user != TILL_USER:
        return
    if doc.doctype in OWNED_DOCTYPES:
        doc.owner = owner
    if doc.doctype in MARKED_DOCTYPES:
        for field, value in (getattr(frappe.local, "shopreme_marks", None) or {}).items():
            if doc.meta.has_field(field):
                doc.set(field, value)


def from_till():
    return frappe.session.user == TILL_USER and bool(getattr(frappe.local, "shopreme_owner", None))


def shift_invoices(opening_entry, cashier, period_end):
    """Submitted, not yet consolidated sales and refunds of a shift, as the platform's
    closing check expects them: same POS Profile, owned by the shift's cashier,
    from the start of the shift until its end."""
    opening = frappe.db.get_value("POS Opening Entry", opening_entry, ["pos_profile", "period_start_date"], as_dict=True)
    if not opening:
        return []
    start = get_datetime(opening.period_start_date)
    end = get_datetime(period_end) if period_end else now_datetime()
    rows = frappe.get_all(
        "POS Invoice",
        filters={
            "docstatus": 1,
            "pos_profile": opening.pos_profile,
            "owner": cashier,
            "consolidated_invoice": ["is", "not set"],
            "posting_date": ["between", [start.date(), end.date()]],
        },
        fields=["name", "posting_date", "posting_time"],
        order_by="posting_date asc, posting_time asc",
    )
    return [r.name for r in rows if start <= combine_datetime(r.posting_date, r.posting_time) <= end]


# ---------------------------------------------------------------------------
# Keys
# ---------------------------------------------------------------------------

def new_keys(till_doc):
    """Give a till a new key and secret. The old ones stop working at once."""
    till_doc.api_key = frappe.generate_hash(length=16)
    secret = frappe.generate_hash(length=32)
    till_doc.api_secret = secret
    return till_doc.api_key, secret
