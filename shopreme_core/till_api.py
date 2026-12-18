"""
The Shopreme till contract: the only functions a till key can call.

Names and data are Shopreme's own. Turning them into the platform's documents
happens behind these functions, so a till never needs to know the platform.
"""

import frappe
from frappe import _
from frappe.rate_limiter import rate_limit
from frappe.utils import cint, get_datetime, now_datetime

from shopreme_core.till_access import (
    TILL_DOCTYPE, TILL_MANAGER_ROLE, TILL_USER, current_till, new_keys,
)


# ---------------------------------------------------------------------------
# Linking (called by a person during the till's setup, not with a till key)
# ---------------------------------------------------------------------------

@frappe.whitelist(methods=["POST"])
def link_till(pos_profile, device_id, device_name=None, platform=None, app_version=None, replace=0):
    """Link this till to a POS Profile and give it its own key.

    Needs the role Shopreme Till Manager (or System Manager). The person's
    login is used only for this call; the till keeps only its own key.
    The key and secret are returned once and never shown again.
    """
    frappe.only_for([TILL_MANAGER_ROLE, "System Manager"])
    if frappe.session.user == TILL_USER:
        frappe.throw(_("A till cannot link itself."), frappe.PermissionError)
    if not device_id:
        frappe.throw(_("Device ID is missing."))

    profile = frappe.db.get_value("POS Profile", pos_profile, ["name", "disabled", "company"], as_dict=True)
    if not profile:
        frappe.throw(_("POS Profile {0} does not exist.").format(pos_profile))
    if profile.disabled:
        frappe.throw(_("POS Profile {0} is disabled.").format(pos_profile))

    other = frappe.db.get_value(TILL_DOCTYPE, {"pos_profile": pos_profile, "device_id": ["!=", device_id]}, ["name", "enabled"], as_dict=True)
    if other:
        if other.enabled and not cint(replace):
            frappe.throw(_("POS Profile {0} is already used by till {1}.").format(pos_profile, other.name))
        # Replacing a till: the old one is blocked and frees the POS Profile.
        old = frappe.get_doc(TILL_DOCTYPE, other.name)
        old.enabled = 0
        old.pos_profile = None
        old.flags.ignore_mandatory = True
        old.save(ignore_permissions=True)

    if frappe.db.exists(TILL_DOCTYPE, device_id):
        till = frappe.get_doc(TILL_DOCTYPE, device_id)
    else:
        till = frappe.new_doc(TILL_DOCTYPE)
        till.device_id = device_id

    till.update({
        "pos_profile": pos_profile,
        "device_name": device_name,
        "platform": platform,
        "app_version": app_version,
        "enabled": 1,
        "user": TILL_USER,
        "linked_by": frappe.session.user,
        "linked_on": now_datetime(),
    })
    api_key, api_secret = new_keys(till)
    till.save(ignore_permissions=True)

    # Kept for tills of the previous version, which read this field.
    frappe.db.set_value("POS Profile", pos_profile, "custom_shopreme_bound_device_id", device_id)
    frappe.db.commit()
    return {
        "till": till.name,
        "api_key": api_key,
        "api_secret": api_secret,
        "pos_profile": pos_profile,
        "company": profile.company,
    }


def _setup_person():
    """Setup is done by a person who may link tills, never by a till."""
    frappe.only_for([TILL_MANAGER_ROLE, "System Manager"])
    if frappe.session.user == TILL_USER:
        frappe.throw(_("A till cannot set itself up."), frappe.PermissionError)


@frappe.whitelist(methods=["GET", "POST"])
def setup_stores():
    """The stores a till can be set up in: warehouses marked as retail stores."""
    _setup_person()
    rows = frappe.get_all(
        "Warehouse",
        filters={"is_group": 0, "disabled": 0, "custom_shopreme_retail_store": 1},
        fields=["name", "warehouse_name", "company"],
        order_by="warehouse_name asc",
    )
    return [{"id": row.name, "name": row.warehouse_name or row.name, "company": row.company} for row in rows]


@frappe.whitelist(methods=["GET", "POST"])
def setup_tills(store):
    """The POS Profiles of a store, and which device uses each, if any."""
    _setup_person()
    tills = []
    for profile in frappe.get_all("POS Profile", filters={"warehouse": store, "disabled": 0}, pluck="name", order_by="name asc"):
        used = frappe.db.get_value(
            TILL_DOCTYPE, {"pos_profile": profile, "enabled": 1}, ["name", "device_id", "device_name"], as_dict=True,
        )
        tills.append({
            "id": profile,
            "store": store,
            "used_by_device": used.device_id if used else None,
            "used_by_name": (used.device_name or used.name) if used else None,
        })
    return tills


# ---------------------------------------------------------------------------
# Release Till (the button on POS Profile in Desk)
# ---------------------------------------------------------------------------

@frappe.whitelist(methods=["GET", "POST"])
def till_of_profile(pos_profile):
    """The till linked to a POS Profile, and what it last said about its unsent records, for
    the warning before it is released. None when no till is linked."""
    _setup_person()
    till = frappe.db.get_value(
        TILL_DOCTYPE, {"pos_profile": pos_profile, "enabled": 1},
        ["name", "device_name", "last_contact", "pending", "failed", "oldest_unsent"], as_dict=True,
    )
    return till or None


@frappe.whitelist(methods=["POST"])
def release_till(pos_profile):
    """Free a POS Profile, so another computer can be linked to it. The till that had it is
    blocked at once: its key stops working. Its record stays on Shopreme Till as history, and the
    same computer can be linked again later (to this or another POS Profile) without a new record."""
    _setup_person()
    if not frappe.db.exists("POS Profile", pos_profile):
        frappe.throw(_("POS Profile {0} does not exist.").format(pos_profile))
    released = []
    for name in frappe.get_all(TILL_DOCTYPE, filters={"pos_profile": pos_profile, "enabled": 1}, pluck="name"):
        till = frappe.get_doc(TILL_DOCTYPE, name)
        till.enabled = 0
        till.save(ignore_permissions=True)
        till.add_comment("Info", _("Released from POS Profile {0} by {1}.").format(pos_profile, frappe.session.user))
        released.append(name)
    # Also a binding left by a till of the previous version, which has no record.
    frappe.db.set_value("POS Profile", pos_profile, "custom_shopreme_bound_device_id", None)
    frappe.db.commit()
    return {"pos_profile": pos_profile, "released": released}


# ---------------------------------------------------------------------------
# Backups on a replacement computer (B14)
# ---------------------------------------------------------------------------

@frappe.whitelist(methods=["POST"])
def store_db_key(key):
    """A till keeps the key of its own database here, encrypted (a Password field), so its
    backups can be opened on a replacement computer. Called by the till with its own key."""
    import re

    till = current_till(required=True)
    if not re.fullmatch(r"[0-9a-f]{64}", key or ""):
        frappe.throw(_("That is not a database key."))
    doc = frappe.get_doc(TILL_DOCTYPE, till.name)
    if doc.get_password("db_key", raise_exception=False) != key:
        doc.db_key = key
        doc.flags.ignore_mandatory = True
        doc.save(ignore_permissions=True)
    return {"till": till.name}


@frappe.whitelist(methods=["GET", "POST"])
def restore_key(till):
    """The database key of a till, to open its backup on a replacement computer. Needs a Till
    Manager (or System Manager); every read is noted on the till's record."""
    _setup_person()
    if not frappe.db.exists(TILL_DOCTYPE, till):
        frappe.throw(_("There is no till {0}.").format(till))
    doc = frappe.get_doc(TILL_DOCTYPE, till)
    key = doc.get_password("db_key", raise_exception=False)
    if not key:
        frappe.throw(_("Till {0} never sent its database key, so its backups cannot be opened elsewhere.").format(till))
    doc.add_comment("Info", _("Database key read to restore a backup, by {0}.").format(frappe.session.user))
    frappe.db.commit()
    return {"till": doc.name, "pos_profile": doc.pos_profile, "key": key}


# ---------------------------------------------------------------------------
# Called by a till with its own key
# ---------------------------------------------------------------------------

@frappe.whitelist(allow_guest=True, methods=["GET"])
def ping():
    """Is a Shopreme Backend here? Answers anyone: a till checks its connection,
    and setup checks the address before anyone logs in."""
    return "pong"


@frappe.whitelist(methods=["GET", "POST"])
def whoami():
    """Is this till linked and enabled? Also the till's 'are you there' check."""
    till = current_till(required=True)
    _touch(till.name)
    return {"till": till.name, "pos_profile": till.pos_profile, "company": till.company}


@frappe.whitelist(methods=["POST"])
def report_status(pending=0, failed=0, oldest_unsent=None, app_version=None):
    """The till's own sync state, shown as columns of the Shopreme Till list."""
    till = current_till(required=True)
    values = {
        "last_contact": now_datetime(),
        "pending": max(cint(pending), 0),
        "failed": max(cint(failed), 0),
        "oldest_unsent": get_datetime(oldest_unsent) if oldest_unsent else None,
    }
    if app_version:
        values["app_version"] = str(app_version)[:40]
    frappe.db.set_value(TILL_DOCTYPE, till.name, values, update_modified=False)
    return {"ok": True}


@frappe.whitelist(methods=["POST"])
def send_records(**kwargs):
    """Receive a batch of records from the till (sales, refunds, shifts, customers)."""
    till = current_till(required=True)
    _touch(till.name)
    from shopreme_core.sync_batch_receiver import receive_sync_batch
    return receive_sync_batch(**kwargs)


@frappe.whitelist(methods=["POST"])
@rate_limit(limit=20, seconds=60)
def check_cashier(usr, pwd):
    """Is this the cashier's password? Asked by a till, with its own key.

    The cashier is not logged in on the Backend and gets no keys: the till only
    learns that the password is right and who the person is. Refused for anyone
    who is disabled or not a POS user.
    """
    from frappe.utils.password import check_password

    current_till(required=True)
    name = frappe.db.get_value("User", {"name": usr}) or frappe.db.get_value("User", {"username": usr}) \
        or frappe.db.get_value("User", {"email": usr}) or frappe.db.get_value("User", {"mobile_no": usr})
    user = frappe.db.get_value(
        "User", name, ["name", "full_name", "email", "username", "enabled", "custom_shopreme_pos_user",
                       "role_profile_name", "language"], as_dict=True
    ) if name else None
    wrong = _("Invalid username or password")
    if not user or not user.enabled or not user.custom_shopreme_pos_user:
        frappe.throw(wrong, frappe.AuthenticationError)
    try:
        check_password(user.name, pwd, delete_tracker_cache=False)
    except frappe.AuthenticationError:
        frappe.throw(wrong, frappe.AuthenticationError)
    return {
        "name": user.name, "full_name": user.full_name, "email": user.email, "username": user.username,
        "pos_user": True, "admin": "admin" in (user.role_profile_name or "").lower(), "language": user.language,
    }


# ---------------------------------------------------------------------------
# Downloads and lookups
# ---------------------------------------------------------------------------

@frappe.whitelist(methods=["GET", "POST"])
def cashier_status(user):
    """May this person still use a till? Asked after an offline-checked login, when online."""
    current_till(required=True)
    fields = ["name", "enabled", "role_profile_name"]
    pos_field = frappe.get_meta("User").has_field("custom_shopreme_pos_user")
    if pos_field:
        fields.append("custom_shopreme_pos_user")
    row = frappe.db.get_value("User", user, fields, as_dict=True)
    if not row:
        return {"exists": False, "allowed": False}
    pos_user = cint(row.get("custom_shopreme_pos_user")) if pos_field else True
    admin = "admin" in (row.role_profile_name or "").lower()
    return {"exists": True, "allowed": bool(row.enabled) and bool(pos_user or admin)}


@frappe.whitelist(methods=["GET", "POST"])
def download(kind, after=None, limit=None, with_removed=0):
    """One page of a kind of data the till keeps: see till_contract.py."""
    from shopreme_core import till_contract

    return till_contract.download(kind, after=after, limit=limit, with_removed=with_removed)


@frappe.whitelist(methods=["GET", "POST"])
def item_stock(item):
    """Stock of one item in each warehouse of the till's company, with reorder levels."""
    till = current_till(required=True)
    company = frappe.db.get_value("POS Profile", till.pos_profile, "company") or till.company
    warehouses = set(frappe.get_all("Warehouse", filters={"company": company}, pluck="name", limit_page_length=0))
    stock = {}
    for b in frappe.get_all("Bin", filters={"item_code": item}, fields=["warehouse", "actual_qty"], limit_page_length=0):
        if b.warehouse in warehouses:
            stock[b.warehouse] = {"warehouse": b.warehouse, "on_hand": b.actual_qty, "reorder_level": 0}
    for r in frappe.get_all("Item Reorder", filters={"parenttype": "Item", "parent": item},
                            fields=["warehouse", "warehouse_reorder_level"], limit_page_length=0):
        if r.warehouse in warehouses:
            stock.setdefault(r.warehouse, {"warehouse": r.warehouse, "on_hand": 0})["reorder_level"] = r.warehouse_reorder_level
    return list(stock.values())


@frappe.whitelist(methods=["GET", "POST"])
def day_totals(date):
    """Sales and refunds of the till's POS Profile on one day, as the Backend has them."""
    till = current_till(required=True)
    rows = frappe.get_all(
        "POS Invoice",
        filters={"pos_profile": till.pos_profile, "posting_date": date, "docstatus": 1},
        fields=["is_return", "grand_total"], limit_page_length=0,
    )
    sales = sum(r.grand_total for r in rows if not r.is_return)
    refunds = sum(-r.grand_total for r in rows if r.is_return)
    return {"date": date, "count": len(rows), "sales": sales, "refunds": refunds, "net": sales - refunds}


# ---------------------------------------------------------------------------
# What the till's sync engine needs around send_records (see till_records.py)
# ---------------------------------------------------------------------------

@frappe.whitelist(methods=["GET", "POST"])
def find_sale(offline_id, submitted=0):
    from shopreme_core import till_records

    return till_records.find_sale(offline_id, submitted)


@frappe.whitelist(methods=["GET", "POST"])
def find_shift(cashier, started):
    from shopreme_core import till_records

    return till_records.find_shift(cashier, started)


@frappe.whitelist(methods=["GET", "POST"])
def find_closing(opening):
    from shopreme_core import till_records

    return till_records.find_closing(opening)


@frappe.whitelist(methods=["POST"])
def save_customer(customer=None, cashier=None):
    from shopreme_core import till_records

    return till_records.save_customer(customer, cashier)


@frappe.whitelist(methods=["POST"])
def close_shift(shift=None):
    from shopreme_core import till_records

    return till_records.close_shift(shift)


def _touch(till_name):
    frappe.db.set_value(TILL_DOCTYPE, till_name, "last_contact", now_datetime(), update_modified=False)
