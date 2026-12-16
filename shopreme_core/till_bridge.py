"""
The bridge: the till's existing Backend requests, carried by the till key.

Until each request has its own call in the Shopreme contract (till_api), the
till sends its old requests (`/api/resource/...`, `frappe.client.get_value`)
through `till_api.bridge`. Only what is listed here is allowed:

- reading the master data a till downloads, with fixed fields for users;
- reading sales and shifts of the till's own POS Profile only;
- creating and changing customers, their contacts and addresses, and the
  closing of a shift, always on behalf of a cashier, who becomes the owner.

Anything else is refused. To be replaced call by call; see
docs/till-access-design.md in the POS project ("Bridge").
"""

import json
from urllib.parse import parse_qs, unquote, urlsplit

import frappe
from frappe import _
from frappe.utils import cint

from shopreme_core import till_access

# Master data a till downloads.
READ = {
    "Address", "Bank", "Bin", "Company", "Contact", "Country", "Customer", "Customer Group",
    "Global Defaults", "Item", "Item Group", "Item Price", "Mode of Payment", "POS Profile",
    "Price List", "Pricing Rule", "Sales Person", "Sales Taxes and Charges Template",
    "Selling Settings", "Warehouse", "User",
}
# The till's own documents: only those of its POS Profile.
OWN = {"POS Invoice", "POS Opening Entry", "POS Closing Entry", "Sales Invoice"}
# What a till may create or change, always for a cashier.
WRITE = {"Customer", "Contact", "Address", "POS Closing Entry"}
# Users: never more than this.
USER_FIELDS = ["name", "full_name", "email", "enabled", "username", "creation", "modified",
               "custom_shopreme_pos_user", "role_profile_name", "first_name", "last_name", "language"]


def handle(method, path, body=None, cashier=None):
    till = till_access.current_till(required=True)
    method = (method or "GET").upper()
    parts = urlsplit(path or "")
    query = {k: v[-1] for k, v in parse_qs(parts.query, keep_blank_values=True).items()}
    segments = [unquote(s) for s in parts.path.split("/") if s]

    if segments[:2] == ["api", "method"] and len(segments) == 3 and segments[2] == "frappe.client.get_value":
        args = _json(body) or query
        return {"message": _get_value(till, args)}

    if segments[:2] != ["api", "resource"] or len(segments) not in (3, 4):
        frappe.throw(_("A till cannot call {0}.").format(parts.path), frappe.PermissionError)
    doctype = segments[2]
    name = segments[3] if len(segments) == 4 else None

    if method == "GET":
        _check_read(doctype)
        if name:
            return {"data": _get(till, doctype, name)}
        return {"data": _list(till, doctype, query)}
    if method in ("POST", "PUT"):
        if doctype not in WRITE:
            frappe.throw(_("A till cannot change {0}.").format(doctype), frappe.PermissionError)
        return {"data": _save(till, doctype, name if method == "PUT" else None, _json(body) or {}, cashier)}
    frappe.throw(_("A till cannot do {0}.").format(method), frappe.PermissionError)


def _check_read(doctype):
    if doctype not in READ and doctype not in OWN:
        frappe.throw(_("A till cannot read {0}.").format(doctype), frappe.PermissionError)


def _json(value):
    if not value:
        return None
    if isinstance(value, (dict, list)):
        return value
    try:
        return json.loads(value)
    except ValueError:
        frappe.throw(_("The till sent data that is not JSON."))


def _scope(till, doctype, filters):
    """Sales and shifts: only those of this till's POS Profile."""
    if doctype in OWN:
        filters = list(filters.items()) if isinstance(filters, dict) else list(filters or [])
        filters = [[f[0], "=", f[1]] if len(f) == 2 else f for f in filters]
        filters.append(["pos_profile", "=", till.pos_profile])
    return filters


def _fields(doctype, fields):
    if doctype == "User":
        wanted = [f for f in (fields or USER_FIELDS) if f in USER_FIELDS]
        return wanted or ["name"]
    return fields or ["name"]


def _list(till, doctype, query):
    if frappe.get_meta(doctype).issingle:
        return [_single(doctype)]
    fields = _fields(doctype, _json(query.get("fields")))
    filters = _scope(till, doctype, _json(query.get("filters")) or [])
    or_filters = _json(query.get("or_filters")) or None
    if doctype == "User" and or_filters:
        or_filters = [f for f in or_filters if (f[0] if isinstance(f, list) else f) in USER_FIELDS] or None
    limit = query.get("limit_page_length", query.get("limit"))
    limit = 20 if limit is None else cint(limit)
    return frappe.get_all(
        doctype,
        fields=fields,
        filters=filters,
        or_filters=or_filters,
        order_by=query.get("order_by") or None,
        limit_start=cint(query.get("limit_start")),
        limit_page_length=limit,
    )


def _single(doctype):
    return frappe.get_single(doctype).as_dict()


def _get(till, doctype, name):
    if frappe.get_meta(doctype).issingle:
        return _single(doctype)
    if doctype == "User":
        row = frappe.db.get_value("User", name, USER_FIELDS, as_dict=True)
        if not row:
            raise frappe.DoesNotExistError(_("User {0} not found").format(name))
        return row
    doc = frappe.get_doc(doctype, name)
    if doctype in OWN and doc.get("pos_profile") != till.pos_profile:
        raise frappe.DoesNotExistError(_("{0} {1} not found").format(doctype, name))
    return doc.as_dict()


def _get_value(till, args):
    doctype = args.get("doctype")
    _check_read(doctype)
    fieldname = _json(args.get("fieldname")) if isinstance(args.get("fieldname"), str) and args.get("fieldname", "").startswith("[") else args.get("fieldname")
    filters = _json(args.get("filters")) if isinstance(args.get("filters"), str) and args.get("filters", "").startswith(("[", "{")) else args.get("filters")
    if doctype == "User":
        names = fieldname if isinstance(fieldname, list) else [fieldname]
        if any(f not in USER_FIELDS for f in names):
            frappe.throw(_("A till cannot read these user fields."), frappe.PermissionError)
    if doctype in OWN:
        filters = _scope(till, doctype, filters if isinstance(filters, (list, dict)) else [["name", "=", filters]])
    return frappe.db.get_value(doctype, filters, fieldname, as_dict=True)


def _save(till, doctype, name, values, cashier):
    till_access.begin_record(cashier, values if doctype == "POS Closing Entry" else {})
    try:
        values = {k: v for k, v in values.items() if k not in ("owner", "modified_by", "creation", "modified", "docstatus") or (k == "docstatus" and doctype == "POS Closing Entry")}
        if doctype == "POS Closing Entry":
            values["user"] = till_access.current_owner()
            values["pos_profile"] = till.pos_profile
        if name:
            doc = frappe.get_doc(doctype, name)
            doc.update(values)
            doc.save(ignore_permissions=True)
        else:
            doc = frappe.get_doc({**values, "doctype": doctype})
            doc.insert(ignore_permissions=True)
            if doctype == "POS Closing Entry" and cint(values.get("docstatus")) == 1 and doc.docstatus == 0:
                doc.submit()
        return doc.as_dict()
    finally:
        till_access.end_record()
