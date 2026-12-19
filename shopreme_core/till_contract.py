"""
Downloads of the Shopreme till contract: what a till keeps on its own disk.

A till asks for one kind of data at a time (`till_api.download`). Each kind
is read here from the platform's records and handed over in Shopreme's own
names, already limited to what this till needs: its company, its POS
Profile, its warehouse and price lists. The till never names a platform
record or field.

Paging is by last change, then by ID, so nothing is skipped or repeated
while records change. A till keeps the cursor of its last page and asks
only for what changed after it, with the IDs that were deleted since.

Nothing in this module runs when it is loaded.
"""

import json

import frappe
from frappe import _
from frappe.utils import cint, cstr, flt

from shopreme_core import till_access

PAGE = 500
MAX_PAGE = 2000


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def download(kind, after=None, limit=None, with_removed=0):
    till = till_access.current_till(required=True)
    spec = KINDS.get(kind)
    if not spec:
        frappe.throw(_("A till cannot download {0}.").format(kind), frappe.PermissionError)
    limit = min(cint(limit) or PAGE, MAX_PAGE)
    cursor = _read_cursor(after)
    ctx = _Context(till)
    frappe.flags.shopreme_page_full = False
    rows, last = spec["read"](ctx, cursor, limit)
    # A kind may leave out some of the records it read (another company, not a POS user):
    # whether more follow depends on what was read, not on what is returned.
    full = frappe.flags.shopreme_page_full
    out = {"rows": rows, "next": _write_cursor(last) if last and full else None}
    if last:
        out["cursor"] = _write_cursor(last)
    elif cursor:
        out["cursor"] = _write_cursor(cursor)
    if cint(with_removed) and cursor and spec.get("doctype"):
        out["removed"] = _removed(spec["doctype"], cursor[0])
    return out


class _Context:
    """What this till may see: its POS Profile, company and warehouse."""

    def __init__(self, till):
        self.till = till
        self._profile = None

    @property
    def profile(self):
        if self._profile is None:
            self._profile = frappe.get_doc("POS Profile", self.till.pos_profile)
        return self._profile

    @property
    def company(self):
        return self.profile.company or self.till.company

    @property
    def warehouse(self):
        return self.profile.warehouse


# ---------------------------------------------------------------------------
# Paging by (last change, ID)
# ---------------------------------------------------------------------------

def _read_cursor(after):
    if not after:
        return None
    try:
        value = json.loads(after) if isinstance(after, str) else after
        if isinstance(value, list) and len(value) == 2:
            return [cstr(value[0]), cstr(value[1])]
    except ValueError:
        pass
    frappe.throw(_("The till sent a cursor it was not given."))


def _write_cursor(pair):
    return json.dumps([cstr(pair[0]), cstr(pair[1])])


def _existing(doctype, fields):
    """Only fields this site has (custom fields may be missing)."""
    meta = frappe.get_meta(doctype)
    standard = {"name", "modified", "creation", "owner", "parent", "idx"}
    return [f for f in fields if f in standard or meta.has_field(f)]


def _page(doctype, fields, filters, cursor, limit):
    """Rows after the cursor, ordered by last change then ID. Ties on the same
    change time are read by ID first, so a page boundary never skips any."""
    fields = list(dict.fromkeys(_existing(doctype, fields) + ["name", "modified"]))
    table = f"`tab{doctype}`"
    rows = []
    if cursor:
        rows = frappe.get_all(
            doctype, fields=fields,
            filters=filters + [[doctype, "modified", "=", cursor[0]], [doctype, "name", ">", cursor[1]]],
            order_by=f"{table}.name asc", limit_page_length=limit,
        )
    if len(rows) < limit:
        more = filters + ([[doctype, "modified", ">", cursor[0]]] if cursor else [])
        rows += frappe.get_all(
            doctype, fields=fields, filters=more,
            order_by=f"{table}.modified asc, {table}.name asc", limit_page_length=limit - len(rows),
        )
    frappe.flags.shopreme_page_full = len(rows) >= limit
    last = [rows[-1].modified, rows[-1].name] if rows else None
    return rows, last


def _removed(doctype, since):
    return frappe.get_all(
        "Deleted Document",
        filters={"deleted_doctype": doctype, "creation": [">", since]},
        pluck="deleted_name",
        limit_page_length=0,
    )


def _children(doctype, parenttype, parents, fields):
    if not parents:
        return {}
    by_parent = {}
    for row in frappe.get_all(
        doctype, filters={"parenttype": parenttype, "parent": ["in", parents]},
        fields=["parent"] + fields, order_by="idx asc", limit_page_length=0,
    ):
        by_parent.setdefault(row.parent, []).append(row)
    return by_parent


def _links(parenttype, parents, link_doctype="Customer"):
    if not parents:
        return {}
    by_parent = {}
    for row in frappe.get_all(
        "Dynamic Link",
        filters={"parenttype": parenttype, "parent": ["in", parents], "link_doctype": link_doctype},
        fields=["parent", "link_name"], limit_page_length=0,
    ):
        by_parent.setdefault(row.parent, []).append(row.link_name)
    return by_parent


def _flag(value):
    return bool(cint(value))


def _date(value):
    return cstr(value) or None


# ---------------------------------------------------------------------------
# Kinds
# ---------------------------------------------------------------------------

def _item_groups_in_scope(ctx):
    groups = [row.item_group for row in (ctx.profile.get("item_groups") or []) if row.item_group]
    if not groups:
        return None
    from frappe.utils.nestedset import get_descendants_of
    scope = set(groups)
    for group in groups:
        scope.update(get_descendants_of("Item Group", group))
    return sorted(scope)


def read_items(ctx, cursor, limit):
    filters = []
    groups = _item_groups_in_scope(ctx)
    if groups:
        filters.append(["item_group", "in", groups])
    rows, last = _page("Item", [
        "item_code", "item_name", "item_group", "stock_uom", "standard_rate", "image", "brand",
        "description", "disabled", "is_sales_item", "custom_shopreme_refundable",
        "custom_shopreme_refund_days", "creation", "sales_uom", "is_stock_item",
    ], filters, cursor, limit)
    names = [r.name for r in rows]
    barcodes = _children("Item Barcode", "Item", names, ["barcode", "uom"])
    reorders = _children("Item Reorder", "Item", names, ["warehouse", "warehouse_reorder_level"])
    suppliers = _children("Item Supplier", "Item", names, ["supplier"])
    defaults = _children("Item Default", "Item", names, ["company", "default_supplier"])
    conversions = _children("UOM Conversion Detail", "Item", names, ["uom", "conversion_factor"])
    whole = _whole_units({x.uom for found in conversions.values() for x in found} | {r.get("stock_uom") for r in rows})
    from shopreme_core.bundles import contents as bundle_contents
    bundles = bundle_contents(names)
    out = []
    for r in rows:
        unit = r.get("stock_uom")
        levels = reorders.get(r.name, [])
        here = next((x for x in levels if x.warehouse == ctx.warehouse), levels[0] if levels else None)
        out.append({
            "id": r.item_code or r.name,
            "name": r.get("item_name") or r.name,
            "group": r.get("item_group"),
            "unit": unit,
            "standard_price": flt(r.get("standard_rate")),
            "image": r.get("image") or "",
            "brand": r.get("brand") or "",
            "description": r.get("description") or "",
            "disabled": _flag(r.get("disabled")),
            "sellable": r.get("is_sales_item") is None or _flag(r.get("is_sales_item")),
            # Maintain Stock unticked (a made-to-order drink, a service): always available, no stock to show.
            "keeps_stock": r.get("is_stock_item") is None or _flag(r.get("is_stock_item")),
            "refundable": r.get("custom_shopreme_refundable") is None or _flag(r.get("custom_shopreme_refundable")),
            "refund_days": cint(r.get("custom_shopreme_refund_days")),
            # For tills before units: a box barcode would sell as one piece, so only the item's own unit.
            "barcodes": [b.barcode for b in barcodes.get(r.name, []) if b.barcode and (not b.uom or b.uom == unit)],
            # Every barcode with the unit it sells in: scanning a box's adds a box.
            "unit_barcodes": [{"barcode": b.barcode, "unit": b.uom or unit} for b in barcodes.get(r.name, []) if b.barcode],
            "units": _units(unit, conversions.get(r.name, []), whole),
            "sales_unit": r.get("sales_uom") or unit,
            "reorder_level": flt(here.warehouse_reorder_level) if here else 0,
            "suppliers": _suppliers(defaults.get(r.name, []), suppliers.get(r.name, []), ctx.company),
            # A bundle's items, each with its quantity and unit: the till warns when one is short (B88).
            "bundle": bundles.get(r.name, []),
            "modified": cstr(r.modified),
            "created": cstr(r.get("creation")),
        })
    return out, last


def _whole_units(names):
    """The units that can only be sold whole (a box, a piece), and not by weight."""
    names = [n for n in names if n]
    if not names:
        return set()
    return set(frappe.get_all("UOM", filters={"name": ["in", names], "must_be_whole_number": 1}, pluck="name"))


def _units(stock_unit, conversions, whole):
    """The units the item is sold in, each with how many stock units it holds; the stock unit first."""
    out = [{"unit": stock_unit, "factor": 1, "whole": stock_unit in whole}] if stock_unit else []
    for row in conversions:
        if row.uom and row.uom != stock_unit and flt(row.conversion_factor) > 0:
            out.append({"unit": row.uom, "factor": flt(row.conversion_factor), "whole": row.uom in whole})
    return out


def _suppliers(defaults, listed, company):
    """The item's suppliers, each once: the company's default supplier first, then the rest in their order."""
    first = [d.default_supplier for d in defaults if d.company == company and d.default_supplier]
    return list(dict.fromkeys(first + [s.supplier for s in listed if s.supplier]))


def read_item_prices(ctx, cursor, limit):
    rows, last = _page("Item Price", [
        "item_code", "price_list", "price_list_rate", "currency", "uom", "customer",
        "min_qty", "valid_from", "valid_upto",
    ], [["selling", "=", 1]], cursor, limit)
    return [{
        "id": r.name,
        "item": r.item_code,
        "price_list": r.price_list,
        "rate": flt(r.price_list_rate),
        "currency": r.get("currency"),
        "unit": r.get("uom") or None,
        "customer": r.get("customer") or None,
        "min_qty": flt(r.get("min_qty")),
        "valid_from": _date(r.get("valid_from")),
        "valid_to": _date(r.get("valid_upto")),
        "modified": cstr(r.modified),
    } for r in rows], last


def read_stock(ctx, cursor, limit):
    if not ctx.warehouse:
        return [], None
    rows, last = _page("Bin", ["item_code", "actual_qty", "reserved_qty", "ordered_qty", "projected_qty"],
                       [["warehouse", "=", ctx.warehouse]], cursor, limit)
    return [{
        "item": r.item_code,
        "on_hand": flt(r.actual_qty),
        "reserved": flt(r.get("reserved_qty")),
        "ordered": flt(r.get("ordered_qty")),
        "projected": flt(r.get("projected_qty")),
        "modified": cstr(r.modified),
    } for r in rows], last


def read_customers(ctx, cursor, limit):
    rows, last = _page("Customer", [
        "customer_name", "customer_group", "territory", "default_price_list", "gender", "disabled",
        "language", "website", "mobile_no", "email_id", "custom_shopreme_offline_pos_id", "creation",
        "custom_shopreme_date_of_birth", "custom_shopreme_anniversary_date",
    ], [], cursor, limit)
    return [{
        "id": r.name,
        "name": r.get("customer_name") or r.name,
        "group": r.get("customer_group"),
        "territory": r.get("territory") or "",
        "price_list": r.get("default_price_list") or None,
        "gender": r.get("gender") or None,
        "disabled": _flag(r.get("disabled")),
        "language": r.get("language") or None,
        "website": r.get("website") or None,
        "mobile": r.get("mobile_no") or "",
        "email": r.get("email_id") or "",
        "offline_id": r.get("custom_shopreme_offline_pos_id") or None,
        "date_of_birth": cstr(r.get("custom_shopreme_date_of_birth")) or None,
        "anniversary_date": cstr(r.get("custom_shopreme_anniversary_date")) or None,
        "modified": cstr(r.modified),
        "created": cstr(r.get("creation")),
    } for r in rows], last


def _linked_to_customers(doctype, fields, cursor, limit):
    """Contacts or addresses that belong to a customer, a page at a time."""
    rows, last = _page(doctype, fields, [["Dynamic Link", "link_doctype", "=", "Customer"]], cursor, limit)
    # A record with several links is listed once per link: keep it once.
    seen, unique = set(), []
    for r in rows:
        if r.name not in seen:
            seen.add(r.name)
            unique.append(r)
    return unique, last, _links(doctype, [r.name for r in unique])


def read_customer_contacts(ctx, cursor, limit):
    rows, last, links = _linked_to_customers(
        "Contact", ["email_id", "mobile_no", "phone", "is_primary_contact", "company_name", "unsubscribed"], cursor, limit)
    return [{
        "id": r.name,
        "customers": links.get(r.name, []),
        "email": r.get("email_id") or "",
        "mobile": r.get("mobile_no") or r.get("phone") or "",
        "primary": _flag(r.get("is_primary_contact")),
        "company": r.get("company_name") or "",
        "accepts_marketing": not _flag(r.get("unsubscribed")),
        "modified": cstr(r.modified),
    } for r in rows], last


def read_customer_addresses(ctx, cursor, limit):
    rows, last, links = _linked_to_customers(
        "Address", ["address_line1", "address_line2", "city", "state", "pincode", "country", "is_primary_address"], cursor, limit)
    return [{
        "id": r.name,
        "customers": links.get(r.name, []),
        "line1": r.get("address_line1") or "",
        "line2": r.get("address_line2") or "",
        "city": r.get("city") or "",
        "state": r.get("state") or "",
        "zip": r.get("pincode") or "",
        "country": r.get("country") or "",
        "primary": _flag(r.get("is_primary_address")),
        "modified": cstr(r.modified),
    } for r in rows], last


def read_item_groups(ctx, cursor, limit):
    rows, last = _page("Item Group", ["item_group_name", "parent_item_group", "is_group", "image"], [], cursor, limit)
    return [{
        "id": r.name, "name": r.get("item_group_name") or r.name, "parent": r.get("parent_item_group") or "",
        "is_group": _flag(r.get("is_group")), "image": r.get("image") or None, "modified": cstr(r.modified),
    } for r in rows], last


def read_customer_groups(ctx, cursor, limit):
    rows, last = _page("Customer Group", ["parent_customer_group", "is_group", "default_price_list"], [], cursor, limit)
    return [{
        "id": r.name, "parent": r.get("parent_customer_group") or None, "is_group": _flag(r.get("is_group")),
        "price_list": r.get("default_price_list") or None, "modified": cstr(r.modified),
    } for r in rows], last


def read_price_lists(ctx, cursor, limit):
    filters = [["selling", "=", 1]]
    if frappe.get_meta("Price List").has_field("custom_shopreme_retail_pricelist"):
        filters.append(["custom_shopreme_retail_pricelist", "=", 1])
    rows, last = _page("Price List", ["currency", "selling", "buying", "enabled", "creation"], filters, cursor, limit)
    return [{
        "id": r.name, "currency": r.get("currency"), "selling": _flag(r.get("selling")),
        "buying": _flag(r.get("buying")), "enabled": _flag(r.get("enabled")),
        "modified": cstr(r.modified), "created": cstr(r.get("creation")),
    } for r in rows], last


def read_payment_modes(ctx, cursor, limit):
    rows, last = _page("Mode of Payment", ["type", "enabled", "custom_shopreme_ask_reference", "custom_shopreme_is_card"],
                       [["enabled", "=", 1]], cursor, limit)
    return [{
        "id": r.name, "cash": r.get("type") == "Cash",
        # What the till asks when the mode is chosen: a reference number, or the card's details.
        "ask_reference": _flag(r.get("custom_shopreme_ask_reference")),
        "card": _flag(r.get("custom_shopreme_is_card")),
        "modified": cstr(r.modified),
    } for r in rows], last


def read_banks(ctx, cursor, limit):
    filters = []
    if frappe.get_meta("Bank").has_field("custom_shopreme_used_for_stores_cash_collection"):
        filters.append(["custom_shopreme_used_for_stores_cash_collection", "=", 1])
    rows, last = _page("Bank", ["bank_name"], filters, cursor, limit)
    return [{"id": r.name, "name": r.get("bank_name") or r.name, "modified": cstr(r.modified)} for r in rows], last


def read_countries(ctx, cursor, limit):
    rows, last = _page("Country", ["code"], [], cursor, limit)
    return [{"id": r.name, "code": (r.get("code") or "").upper(), "modified": cstr(r.modified)} for r in rows], last


def read_sales_persons(ctx, cursor, limit):
    rows, last = _page("Sales Person", ["sales_person_name", "employee", "parent_sales_person", "enabled"],
                       [["enabled", "=", 1], ["is_group", "=", 0]], cursor, limit)
    return [{
        "id": r.name, "name": r.get("sales_person_name") or r.name, "employee": r.get("employee") or None,
        "parent": r.get("parent_sales_person") or None, "modified": cstr(r.modified),
    } for r in rows], last


def read_users(ctx, cursor, limit):
    """People who may log in on a till: POS users. Cashiers have no roles, so they are
    not System Users. Admins (by role profile) are listed too, on the first page, so a
    till does not lock out the person who set it up."""
    pos_field = frappe.get_meta("User").has_field("custom_shopreme_pos_user")
    fields = ["full_name", "email", "username", "enabled", "role_profile_name", "language", "creation"]
    filters = [["enabled", "=", 1], ["name", "not in", ["Administrator", "Guest", till_access.TILL_USER]]]
    if pos_field:
        filters.append(["custom_shopreme_pos_user", "=", 1])
    rows, last = _page("User", fields, filters, cursor, limit)

    def row(r, pos_user):
        return {
            "id": r.name, "email": r.get("email") or r.name, "full_name": r.get("full_name") or r.name,
            "username": r.get("username") or None, "pos_user": pos_user,
            "admin": "admin" in (r.get("role_profile_name") or "").lower(),
            "language": r.get("language") or None, "modified": cstr(r.modified), "created": cstr(r.get("creation")),
        }

    out = [row(r, True) for r in rows]
    if not cursor and pos_field:
        listed = {r.name for r in rows}
        for r in frappe.get_all("User", fields=["name", "modified"] + fields,
                                filters=[["enabled", "=", 1], ["role_profile_name", "like", "%admin%"]],
                                limit_page_length=0):
            if r.name not in listed:
                out.append(row(r, False))
    return out, last


def read_warehouses(ctx, cursor, limit):
    rows, last = _page("Warehouse", ["warehouse_name", "warehouse_type", "is_group", "parent_warehouse", "company",
                                     "disabled", "custom_shopreme_retail_store"],
                       [["company", "=", ctx.company]], cursor, limit)
    titles = [r.get("warehouse_name") or r.name for r in rows]
    addresses = {}
    if titles:
        for a in frappe.get_all("Address", filters={"address_title": ["in", titles]},
                                fields=["address_title", "email_id", "phone", "address_line1", "address_line2", "city", "state"],
                                limit_page_length=0):
            addresses.setdefault(a.address_title, a)
    out = []
    for r in rows:
        title = r.get("warehouse_name") or r.name
        a = addresses.get(title) or {}
        out.append({
            "id": r.name, "name": title, "type": r.get("warehouse_type") or None,
            "retail_store": _flag(r.get("custom_shopreme_retail_store")) or r.get("warehouse_type") == "Retail",
            "is_group": _flag(r.get("is_group")), "parent": r.get("parent_warehouse") or None,
            "company": r.get("company"), "disabled": _flag(r.get("disabled")),
            "email": a.get("email_id") or None, "phone": a.get("phone") or None,
            "line1": a.get("address_line1") or None, "line2": a.get("address_line2") or None,
            "city": a.get("city") or None, "state": a.get("state") or None,
            "modified": cstr(r.modified),
        })
    return out, last


def read_tax_templates(ctx, cursor, limit):
    rows, last = _page("Sales Taxes and Charges Template", ["title", "company", "disabled"],
                       [["company", "=", ctx.company]], cursor, limit)
    taxes = _children("Sales Taxes and Charges", "Sales Taxes and Charges Template", [r.name for r in rows],
                      ["account_head", "rate", "included_in_print_rate", "charge_type", "description"])
    out = []
    for r in rows:
        lines = taxes.get(r.name, [])
        out.append({
            "id": r.name, "title": r.get("title") or r.name, "disabled": _flag(r.get("disabled")),
            "inclusive": bool(lines) and _flag(lines[0].included_in_print_rate),
            "rates": [{"account": t.account_head, "rate": flt(t.rate), "description": t.description or ""} for t in lines],
            "modified": cstr(r.modified),
        })
    return out, last


def _offer_not_supported(rule):
    """Why the till cannot apply this promotion itself, or None."""
    if rule.get("price_or_product_discount") == "Product":
        return "it gives free products"
    if rule.get("coupon_code_based"):
        return "it needs a coupon"
    if rule.get("mixed_conditions"):
        return "it counts several items together"
    if rule.get("is_cumulative"):
        return "it counts earlier sales"
    if rule.get("apply_rule_on_other"):
        return "it changes the price of other items"
    if rule.get("apply_multiple_pricing_rules"):
        return "it is combined with other offers"
    if rule.get("condition"):
        return "it has a custom condition"
    if rule.get("territory") or rule.get("sales_partner") or rule.get("campaign"):
        return "it is limited to a {0}".format((rule.get("applicable_for") or "group").lower())
    if rule.get("validate_applied_rule"):
        return "it only checks discounts given by hand"
    if not rule.get("rate_or_discount"):
        return "it has no discount"
    return None


APPLIES_TO = {"Item Code": "item", "Item Group": "group", "Brand": "brand", "Transaction": "sale"}
DISCOUNT_KIND = {"Rate": "price", "Discount Percentage": "percent", "Discount Amount": "amount"}


def read_offers(ctx, cursor, limit):
    """Promotions (pricing rules) of this company, or of none."""
    rows, last = _page("Pricing Rule", ["modified"], [["disable", "=", 0], ["selling", "=", 1]], cursor, limit)
    out = []
    for r in rows:
        rule = frappe.get_doc("Pricing Rule", r.name)
        if rule.company and rule.company != ctx.company:
            continue
        targets = {
            "Item Code": lambda: [{"item": x.item_code, "unit": x.uom or None} for x in rule.items],
            "Item Group": lambda: [{"group": x.item_group, "unit": x.uom or None} for x in rule.item_groups],
            "Brand": lambda: [{"brand": x.brand, "unit": x.uom or None} for x in rule.brands],
            "Transaction": lambda: [{}],
        }.get(rule.apply_on, lambda: [])()
        out.append({
            "id": rule.name, "title": rule.title or rule.name,
            "not_supported": _offer_not_supported(rule),
            "applies_to": APPLIES_TO.get(rule.apply_on), "targets": targets,
            "customer": rule.customer or None, "customer_group": rule.customer_group or None,
            "warehouse": rule.warehouse or None, "price_list": rule.for_price_list or None,
            "min_qty": flt(rule.min_qty), "max_qty": flt(rule.max_qty),
            "min_amount": flt(rule.min_amt), "max_amount": flt(rule.max_amt),
            "valid_from": _date(rule.valid_from), "valid_to": _date(rule.valid_upto),
            "discount_kind": DISCOUNT_KIND.get(rule.rate_or_discount),
            "price": flt(rule.rate), "percent": flt(rule.discount_percentage), "amount": flt(rule.discount_amount),
            "discount_on": "net_total" if rule.apply_discount_on == "Net Total" else "grand_total",
            "priority": cint(rule.priority),
            "modified": cstr(rule.modified),
        })
    return out, last


CURRENCY_SYMBOLS = {"USD": "$", "EUR": "€", "GBP": "£", "EGP": "ج.م", "SAR": "ر.س", "AED": "د.إ"}


def read_pos_profile(ctx, cursor, limit):
    """This till's own POS Profile, always whole."""
    p = ctx.profile
    return [{
        "id": p.name, "company": p.company, "warehouse": p.warehouse, "price_list": p.selling_price_list,
        "customer": p.customer or None, "currency": p.currency or None,
        "currency_symbol": CURRENCY_SYMBOLS.get(p.currency or "", p.currency or None),
        "tax_template": p.taxes_and_charges or None, "tax_category": p.get("tax_category") or None,
        "cost_center": p.cost_center or None, "print_format": p.get("print_format") or None,
        "letter_head": p.get("letter_head") or None, "terms": p.get("tc_name") or None,
        "disabled": _flag(p.disabled), "apply_discount_on": p.get("apply_discount_on") or None,
        "income_account": p.get("income_account") or None, "expense_account": p.get("expense_account") or None,
        "write_off_account": p.get("write_off_account") or None,
        "item_groups": [x.item_group for x in (p.get("item_groups") or []) if x.item_group],
        "customer_groups": [x.customer_group for x in (p.get("customer_groups") or []) if x.customer_group],
        "payments": [{"mode": x.mode_of_payment, "default": _flag(x.default)} for x in (p.get("payments") or [])],
        "bound_device": p.get("custom_shopreme_bound_device_id") or None,
        "modified": cstr(p.modified),
    }], None


def read_company(ctx, cursor, limit):
    """The company of this till, always whole."""
    c = frappe.get_doc("Company", ctx.company)
    group = c.get("default_customer_group") or frappe.db.get_single_value("Selling Settings", "customer_group")
    return [{
        "id": c.name, "name": c.company_name or c.name, "currency": c.default_currency, "country": c.country,
        "tax_id": c.get("tax_id") or None, "cash_account": c.get("default_cash_account") or None,
        "bank_account": c.get("default_bank_account") or None, "customer_group": group or None,
        # The logo's fingerprint: the till downloads the picture (company_logo) only when it changes.
        "logo": _logo_version(_logo_file(c.get("company_logo"))),
        # The site's time zone (System Settings): the till warns when its own clock is in another one.
        "time_zone": frappe.db.get_single_value("System Settings", "time_zone") or None,
        "modified": cstr(c.modified),
    }], None


# The receipt logo: a picture a printer can take, small enough to keep on every till.
LOGO_TYPES = {"png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg", "gif": "image/gif", "webp": "image/webp"}
LOGO_MAX_BYTES = 512 * 1024


def _logo_file(file_url):
    """The File of the Company's logo, if it is a picture the till can print; else None."""
    if not file_url:
        return None
    kind = file_url.rsplit(".", 1)[-1].lower() if "." in file_url else ""
    if kind not in LOGO_TYPES:
        return None
    files = frappe.get_all("File", filters={"file_url": file_url},
                           fields=["name", "content_hash", "file_size", "modified"], order_by="modified desc", limit=1)
    if not files or cint(files[0].file_size) > LOGO_MAX_BYTES:
        return None
    files[0]["type"] = LOGO_TYPES[kind]
    return files[0]


def _logo_version(f):
    return (f.content_hash or f"{f.name}-{cstr(f.modified)}") if f else None


def read_company_logo(ctx, cursor, limit):
    """The Company's logo as a picture for the receipt: none when it has no logo, or one a till cannot print."""
    import base64

    f = _logo_file(frappe.db.get_value("Company", ctx.company, "company_logo"))
    if not f:
        return [], None
    content = frappe.get_doc("File", f.name).get_content()
    if isinstance(content, str):
        content = content.encode()
    return [{"id": ctx.company, "version": _logo_version(f), "type": f.type,
             "data": base64.b64encode(content).decode()}], None


KINDS = {
    "items": {"read": read_items, "doctype": "Item"},
    "item_prices": {"read": read_item_prices, "doctype": "Item Price"},
    "stock": {"read": read_stock, "doctype": "Bin"},
    "customers": {"read": read_customers, "doctype": "Customer"},
    "customer_contacts": {"read": read_customer_contacts, "doctype": "Contact"},
    "customer_addresses": {"read": read_customer_addresses, "doctype": "Address"},
    "item_groups": {"read": read_item_groups, "doctype": "Item Group"},
    "customer_groups": {"read": read_customer_groups, "doctype": "Customer Group"},
    "price_lists": {"read": read_price_lists, "doctype": "Price List"},
    "payment_modes": {"read": read_payment_modes, "doctype": "Mode of Payment"},
    "banks": {"read": read_banks, "doctype": "Bank"},
    "countries": {"read": read_countries, "doctype": "Country"},
    "sales_persons": {"read": read_sales_persons, "doctype": "Sales Person"},
    "users": {"read": read_users, "doctype": "User"},
    "warehouses": {"read": read_warehouses, "doctype": "Warehouse"},
    "tax_templates": {"read": read_tax_templates, "doctype": "Sales Taxes and Charges Template"},
    "offers": {"read": read_offers, "doctype": "Pricing Rule"},
    "pos_profile": {"read": read_pos_profile},
    "company": {"read": read_company},
    "company_logo": {"read": read_company_logo},
}
