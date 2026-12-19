"""
Lookups and saves the till's sync engine needs, in the Shopreme contract.

The engine sends sales with `send_records`. Around that it needs to find a
sale or shift it may already have sent (a reply can be lost), save a
customer with their contact and address, and close a shift. Each of these
is one call here, limited to the till's own POS Profile, and anything
saved belongs to the cashier the till names.

Nothing in this module runs when it is loaded.
"""

import json

import frappe
from frappe import _
from frappe.utils import add_to_date, cint, cstr, flt, getdate, now_datetime

from shopreme_core import till_access


def _arg(value):
    if isinstance(value, str):
        try:
            return json.loads(value)
        except ValueError:
            frappe.throw(_("The till sent data that is not JSON."))
    return value or {}


# ---------------------------------------------------------------------------
# Finding what may already be there
# ---------------------------------------------------------------------------

def find_sale(offline_id, submitted=0):
    """The sale or refund with this offline ID, on this till's POS Profile."""
    till = till_access.current_till(required=True)
    filters = {"custom_shopreme_offline_pos_transaction_id": offline_id, "pos_profile": till.pos_profile}
    if cint(submitted):
        filters["docstatus"] = 1
    fields = ["name", "docstatus", "grand_total", "customer"]
    if frappe.get_meta("POS Invoice").has_field("custom_shopreme_offline_pos_session_id"):
        fields.append("custom_shopreme_offline_pos_session_id")
    row = frappe.db.get_value("POS Invoice", filters, fields, as_dict=True)
    if not row:
        return None
    return {
        "name": row.name, "submitted": row.docstatus == 1, "shift": row.get("custom_shopreme_offline_pos_session_id"),
        "total": flt(row.grand_total), "customer": row.customer,
    }


def find_shift(cashier, started):
    """The shift opening of this cashier on this till's POS Profile that started then."""
    till = till_access.current_till(required=True)
    return frappe.db.get_value("POS Opening Entry", {
        "user": cashier, "pos_profile": till.pos_profile, "docstatus": 1, "period_start_date": started,
    }, "name")


def find_closing(opening):
    till = till_access.current_till(required=True)
    return frappe.db.get_value("POS Closing Entry", {
        "pos_opening_entry": opening, "pos_profile": till.pos_profile, "docstatus": 1,
    }, "name")


# ---------------------------------------------------------------------------
# Customers
# ---------------------------------------------------------------------------

def save_customer(customer, cashier):
    """Create or update a customer, with their contact and address. Returns
    {"name"}, or {"gone": name} when the customer was deleted on the Backend."""
    till = till_access.current_till(required=True)
    c = _arg(customer)
    till_access.begin_record(cashier, {})
    try:
        name = c.get("backend_id")
        offline_id = c.get("offline_id")
        if name and not frappe.db.exists("Customer", name):
            return {"gone": name}
        if not name and offline_id:
            # An earlier reply may have been lost: the same person is updated,
            # someone else with this offline ID gets a new one.
            found = frappe.db.get_value("Customer", {"custom_shopreme_offline_pos_id": offline_id},
                                        ["name", "customer_name"], as_dict=True)
            if found and found.customer_name == c.get("name"):
                name = found.name
            elif found:
                offline_id = f"{offline_id}-{now_datetime().strftime('%Y%m%d%H%M%S%f')}"

        values = {
            "customer_name": c.get("name"),
            "customer_group": c.get("group"),
            "mobile_no": c.get("mobile"),
            "email_id": c.get("email"),
            "default_price_list": c.get("price_list"),
            "gender": c.get("gender"),
            "website": c.get("website"),
            "language": c.get("language"),
            "custom_shopreme_date_of_birth": _date(c.get("date_of_birth")),
            "custom_shopreme_anniversary_date": _date(c.get("anniversary_date")),
            "disabled": 1 if c.get("disabled") else 0,
        }
        values = {k: v for k, v in values.items() if v not in (None, "")}
        if name:
            doc = frappe.get_doc("Customer", name)
            doc.update(values)
            doc.save(ignore_permissions=True)
        else:
            doc = frappe.get_doc({
                "doctype": "Customer", "customer_type": "Individual", "territory": "All Territories",
                "custom_shopreme_offline_pos_id": offline_id, **values,
            })
            if not doc.customer_group:
                doc.customer_group = _default_customer_group(till)
            doc.insert(ignore_permissions=True)

        # Contact and address are extras: a problem there does not hold up the customer.
        frappe.db.savepoint("shopreme_customer_extras")
        try:
            _save_contact_and_address(doc, c, till)
        except Exception:
            frappe.db.rollback(save_point="shopreme_customer_extras")
            frappe.log_error(frappe.get_traceback(), f"Shopreme till: contact or address of {doc.name}")
        return {"name": doc.name}
    finally:
        till_access.end_record()


def _date(value):
    """The day, or None for one that cannot be read: it does not hold up the customer."""
    try:
        return cstr(getdate(value)) if value else None
    except Exception:
        return None


def _default_customer_group(till):
    company = frappe.db.get_value("POS Profile", till.pos_profile, "company") or till.company
    # Not every platform version has a default customer group on the company.
    group = frappe.db.get_value("Company", company, "default_customer_group") \
        if frappe.get_meta("Company").has_field("default_customer_group") else None
    return group or frappe.db.get_single_value("Selling Settings", "customer_group") or "Individual"


def _save_contact_and_address(doc, c, till):
    doc.reload()
    phone, email = c.get("mobile"), c.get("email")
    contact = doc.get("customer_primary_contact")
    if contact and (phone or email):
        cd = frappe.get_doc("Contact", contact)
        if c.get("name"):
            cd.first_name = c["name"]
        if phone:
            cd.set("phone_nos", [{"phone": phone, "is_primary_mobile_no": 1}])
        if email:
            cd.set("email_ids", [{"email_id": email, "is_primary": 1}])
        if c.get("company"):
            cd.company_name = c["company"]
        if c.get("accepts_marketing") is not None:
            # The platform asks it the other way round, on the contact.
            cd.unsubscribed = 0 if cint(c["accepts_marketing"]) else 1
        cd.save(ignore_permissions=True)

    if c.get("street1") and c.get("city"):
        company = frappe.db.get_value("POS Profile", till.pos_profile, "company") or till.company
        values = {
            "address_title": c.get("name") or doc.customer_name,
            "address_type": "Billing",
            "address_line1": c["street1"],
            "address_line2": c.get("street2"),
            "city": c["city"],
            "state": c.get("state"),
            "pincode": c.get("zip"),
            "country": c.get("country") or frappe.db.get_value("Company", company, "country"),
            "is_primary_address": 1,
        }
        values = {k: v for k, v in values.items() if v not in (None, "")}
        existing = doc.get("customer_primary_address") or frappe.db.get_value(
            "Address", [["Dynamic Link", "link_doctype", "=", "Customer"], ["Dynamic Link", "link_name", "=", doc.name]], "name")
        if existing:
            address = frappe.get_doc("Address", existing)
            address.update(values)
            address.save(ignore_permissions=True)
        else:
            frappe.get_doc({"doctype": "Address", **values,
                            "links": [{"link_doctype": "Customer", "link_name": doc.name}]}).insert(ignore_permissions=True)


# ---------------------------------------------------------------------------
# Closing a shift
# ---------------------------------------------------------------------------

# Words a till recognises: it waits and tries again, with nothing to fix.
STILL_FILING = "The Backend is still filing the sales of the previous closing. Try again shortly."
# Filing takes seconds. A closing still unfiled after this long is a real problem,
# so the platform's own refusal reaches the till and a person looks at it.
FILING_MINUTES = 15


def _still_filing(pos_profile):
    """Whether a closing already submitted for this POS Profile still has sales
    not filed into its invoices. The platform files them in the background when
    a closing has many, and refuses to close another shift of the same day until
    it has. A closing whose filing failed, or that is older than FILING_MINUTES,
    does not count: it needs a person."""
    return bool(frappe.db.sql(
        """SELECT 1 FROM `tabPOS Invoice Reference` r
           JOIN `tabPOS Closing Entry` c ON c.name = r.parent AND r.parenttype = 'POS Closing Entry'
           JOIN `tabPOS Invoice` i ON i.name = r.pos_invoice
           WHERE c.docstatus = 1 AND c.pos_profile = %s AND IFNULL(c.status, '') != 'Failed' AND c.creation >= %s
             AND i.docstatus = 1 AND IFNULL(i.consolidated_invoice, '') = ''
           LIMIT 1""",
        (pos_profile, add_to_date(now_datetime(), minutes=-FILING_MINUTES)),
    ))


def close_shift(shift):
    """Close a shift with the sales the till names. Returns {"name"}, or
    {"missing": sale} when one of them is not on the Backend."""
    till = till_access.current_till(required=True)
    s = _arg(shift)
    # A till sends {id, cashier, started, ended, sales, payments}; tills of an
    # earlier version sent opening, period_start and period_end.
    opening_name = s.get("id") or s.get("opening")
    ended = s.get("ended") or s.get("period_end")
    end_date, _sep, end_time = (ended or "").partition(" ")
    opening = frappe.db.get_value("POS Opening Entry", opening_name,
                                  ["name", "pos_profile", "user", "company", "period_start_date"], as_dict=True)
    if not opening or opening.pos_profile != till.pos_profile:
        frappe.throw(_("Shift {0} is not one of this till's.").format(opening_name), frappe.PermissionError)
    done = find_closing(opening_name)
    if done:
        return {"name": done}

    names = [n for n in (s.get("sales") or []) if n]
    found = {}
    if names:
        for row in frappe.get_all(
            "POS Invoice", filters={"name": ["in", names], "pos_profile": till.pos_profile},
            fields=["name", "customer", "posting_date", "grand_total", "net_total", "is_return", "return_against", "owner"],
            limit_page_length=0,
        ):
            found[row.name] = row
    for name in names:
        if name not in found:
            return {"missing": name}
    sales = [found[n] for n in names]
    if _still_filing(till.pos_profile):
        frappe.throw(_(STILL_FILING))
    # The platform insists that the cashier who closes is the one who sold.
    closer = sales[0].owner if sales else (s.get("cashier") or opening.user)

    till_access.begin_record(closer, {"pos_profile": till.pos_profile, "pos_opening_entry": opening_name})
    try:
        doc = frappe.get_doc({
            "doctype": "POS Closing Entry",
            "pos_opening_entry": opening_name,
            "pos_profile": till.pos_profile,
            "company": opening.company,
            "user": closer,
            "period_start_date": s.get("started") or s.get("period_start") or opening.period_start_date,
            "period_end_date": ended,
            "posting_date": s.get("posting_date") or end_date or None,
            "posting_time": s.get("posting_time") or end_time or None,
            "pos_transactions": [{
                "pos_invoice": x.name, "posting_date": x.posting_date, "grand_total": x.grand_total,
                "customer": x.customer, "is_return": x.is_return, "return_against": x.return_against,
            } for x in sales],
            "payment_reconciliation": [{
                "mode_of_payment": p.get("mode"),
                "opening_amount": flt(p.get("opening")),
                "expected_amount": flt(p.get("expected")),
                "closing_amount": flt(p.get("counted")),
                "difference": flt(flt(p.get("counted")) - flt(p.get("expected")), 6),
            } for p in (s.get("payments") or []) if p.get("mode")],
            "grand_total": sum(flt(x.grand_total) for x in sales),
            "net_total": sum(flt(x.net_total) for x in sales),
            "total_quantity": len(sales),
        })
        doc.insert(ignore_permissions=True)
        doc.submit()
        return {"name": doc.name}
    finally:
        till_access.end_record()
