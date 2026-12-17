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
# Records whose "last edited by" and Activity show the cashier, not the technical account.
SHOWN_DOCTYPES = OWNED_DOCTYPES + ("POS Invoice Merge Log", "Sales Invoice")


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
    payload = payload or {}
    customer = payload.get("customer")
    customer_disabled = bool(customer and frappe.db.get_value("Customer", customer, "disabled"))
    item_codes = [row.get("item_code") for row in payload.get("items") or [] if row.get("item_code")]
    item_disabled = bool(item_codes and frappe.get_all("Item", filters={"name": ["in", item_codes], "disabled": 1}, limit=1))
    closing = bool(payload.get("pos_opening_entry"))

    frappe.local.shopreme_owner = user.name
    frappe.local.shopreme_marks = {
        "custom_shopreme_till": till.name,
        "custom_shopreme_cashier_disabled": 0 if user.enabled else 1,
        "custom_shopreme_profile_disabled": 1 if frappe.db.get_value("POS Profile", till.pos_profile, "disabled") else 0,
        "custom_shopreme_customer_disabled": 1 if customer_disabled else 0,
        "custom_shopreme_item_disabled": 1 if item_disabled else 0,
    }
    # The sale already happened: a customer or item disabled since then does not stop it.
    # A closing turns the shift's sales into invoices, so it needs the same.
    if customer_disabled or closing:
        frappe.flags.ignore_party_validation = True
        frappe.local.shopreme_flags_set = True
    if item_disabled or closing:
        _allow_disabled_items_when_asked()
        frappe.flags.shopreme_allow_disabled_items = True
        frappe.local.shopreme_flags_set = True
    return user.name


def end_record():
    frappe.local.shopreme_owner = None
    frappe.local.shopreme_marks = None
    if getattr(frappe.local, "shopreme_flags_set", False):
        frappe.flags.ignore_party_validation = False
        frappe.flags.shopreme_allow_disabled_items = False
        frappe.local.shopreme_flags_set = False


# ---------------------------------------------------------------------------
# Disabled customers and items on sales a till already made
# ---------------------------------------------------------------------------

ITEM_CHECK_MODULES = ("erpnext.stock.doctype.item.item", "erpnext.stock.get_item_details")


def _allow_disabled_items_when_asked():
    """The platform refuses a disabled item in validate_end_of_life, with no setting to
    skip it. Skip only the 'disabled' part, and only while
    frappe.flags.shopreme_allow_disabled_items is set for a till's record.
    End of life and every other check stay as they are.

    Installed only when a till record needs it, never when this module loads, and
    it never raises: if the platform moves the function, such a sale is simply
    refused as before, and the error log says why.
    """
    import importlib

    for module_name in ITEM_CHECK_MODULES:
        try:
            module = importlib.import_module(module_name)
            original = getattr(module, "validate_end_of_life", None)
            if original is None or getattr(original, "_shopreme", False):
                continue

            def validate_end_of_life(item_code, end_of_life=None, disabled=None, _original=original):
                if frappe.flags.get("shopreme_allow_disabled_items"):
                    # The platform reads both values again when either is missing, so
                    # give it both: the real end of life ("0000-00-00" means none) and
                    # "not disabled". The end-of-life check still runs as before.
                    if not end_of_life:
                        end_of_life = frappe.db.get_value("Item", item_code, "end_of_life")
                    return _original(item_code, end_of_life or "0000-00-00", 0)
                return _original(item_code, end_of_life, disabled)

            validate_end_of_life._shopreme = True
            module.validate_end_of_life = validate_end_of_life
        except Exception:
            frappe.log_error(frappe.get_traceback(), "Shopreme till: could not allow disabled items")


def consolidated_invoice_from_tills(doc, method=None):
    """Sales Invoice before_validate. A closing with many sales makes its invoices in a
    background job, outside the till's request: allow the disabled customer or item
    there too, but only when a till already sent a marked sale for it."""
    if not (doc.get("is_consolidated") or doc.flags.get("is_consolidated")):
        return
    if not frappe.get_meta("POS Invoice").has_field("custom_shopreme_item_disabled"):
        return  # fields not created yet (before the first migrate)
    open_marked = {"customer": doc.customer, "consolidated_invoice": ["is", "not set"], "docstatus": 1}
    if frappe.db.get_value("Customer", doc.customer, "disabled") and frappe.db.exists(
        "POS Invoice", {**open_marked, "custom_shopreme_customer_disabled": 1}
    ):
        frappe.flags.ignore_party_validation = True
        frappe.flags.shopreme_reset_after_submit = True
    if frappe.db.exists("POS Invoice", {**open_marked, "custom_shopreme_item_disabled": 1}):
        _allow_disabled_items_when_asked()
        frappe.flags.shopreme_allow_disabled_items = True
        frappe.flags.shopreme_reset_after_submit = True


def consolidated_invoice_done(doc, method=None):
    """Sales Invoice on_submit: the ledger entries are made, so the checks apply again."""
    if frappe.flags.get("shopreme_reset_after_submit"):
        frappe.flags.ignore_party_validation = False
        frappe.flags.shopreme_allow_disabled_items = False
        frappe.flags.shopreme_reset_after_submit = False


def _closing_cashier(closing_entry):
    """The cashier of a closing a till sent, or None."""
    meta = frappe.get_meta("POS Closing Entry")
    if not closing_entry or not meta.has_field("custom_shopreme_till"):
        return None
    row = frappe.db.get_value("POS Closing Entry", closing_entry, ["owner", "custom_shopreme_till"], as_dict=True)
    if row and row.custom_shopreme_till and row.owner and row.owner != TILL_USER:
        return row.owner
    return None


def _is_consolidated(doc):
    return bool(doc.get("is_consolidated") or doc.flags.get("is_consolidated"))


def _cashier_for(doc):
    """The cashier to show on a record the technical account saves, or None.

    In a till's request that is the cashier it sends for. In the background job of a
    closing with many sales there is no such cashier: then the closing's cashier, or
    the owner of a record a till made (it carries its till)."""
    if frappe.session.user != TILL_USER or doc.doctype not in SHOWN_DOCTYPES:
        return None
    cashier = getattr(frappe.local, "shopreme_owner", None)
    if cashier:
        return cashier
    if doc.doctype == "POS Invoice Merge Log":
        cashier = _closing_cashier(doc.get("pos_closing_entry"))
        if cashier:
            frappe.local.shopreme_closing_cashier = cashier  # for its Sales Invoice
        return cashier
    owner = doc.owner if doc.owner and doc.owner != TILL_USER else None
    if doc.doctype == "Sales Invoice":
        if not _is_consolidated(doc):
            return None
        return owner or getattr(frappe.local, "shopreme_closing_cashier", None)
    if owner and doc.get("custom_shopreme_till"):
        return owner
    return None


def _version_cashier(version):
    """The cashier for an Activity line (Version) the technical account writes."""
    doctype, name = version.get("ref_doctype"), version.get("docname")
    if frappe.session.user != TILL_USER or doctype not in SHOWN_DOCTYPES or not name:
        return None
    cashier = getattr(frappe.local, "shopreme_owner", None)
    if cashier:
        return cashier
    meta = frappe.get_meta(doctype)
    fields = ["owner"] + [f for f in ("custom_shopreme_till", "is_consolidated", "pos_closing_entry") if meta.has_field(f)]
    row = frappe.db.get_value(doctype, name, fields, as_dict=True)
    if row and row.owner and row.owner != TILL_USER and (
        row.get("custom_shopreme_till") or row.get("is_consolidated") or row.get("pos_closing_entry")
    ):
        return row.owner
    return None


def show_cashier_as_editor(doc, method=None):
    """doc_events before_validate, before_update_after_submit, before_cancel and
    before_change for all DocTypes: the platform has
    just set "last modified by" to the technical account; a till's record shows its cashier."""
    if frappe.session.user != TILL_USER:
        return
    cashier = _cashier_for(doc)
    if cashier:
        doc.modified_by = cashier


def set_owner_and_marks(doc, method=None):
    """doc_events before_insert for all DocTypes: runs after the platform set the owner."""
    if frappe.session.user != TILL_USER:
        return
    if doc.doctype == "Version":
        cashier = _version_cashier(doc)
        if cashier:
            doc.owner = doc.modified_by = cashier
        return
    if doc.doctype in ("POS Invoice Merge Log", "Sales Invoice"):
        cashier = _cashier_for(doc)
        if cashier:
            doc.owner = doc.modified_by = cashier
        return
    owner = getattr(frappe.local, "shopreme_owner", None)
    if not owner:
        return
    if doc.doctype in OWNED_DOCTYPES:
        doc.owner = doc.modified_by = owner
    if doc.doctype in MARKED_DOCTYPES:
        for field, value in (getattr(frappe.local, "shopreme_marks", None) or {}).items():
            if doc.meta.has_field(field):
                doc.set(field, value)


def current_owner():
    """The cashier a till's record is being saved for (set by begin_record)."""
    return getattr(frappe.local, "shopreme_owner", None)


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
