"""
Product bundles for tills (B88).

A bundle (Product Bundle on Desk) is sold as one item, but the Backend takes each item in it off
the stock and refuses the sale when one is short. Tills get each bundle's contents with the item
(till_contract.read_items) and warn the cashier, without stopping the sale. A bundle changed on Desk
marks its item as changed, so tills download its contents again.

Nothing in this module runs when it is loaded.
"""

import frappe
from frappe.utils import now_datetime


def touch_item(doc, method=None):
    """A bundle was saved or deleted: its item counts as changed for the tills' next download."""
    item = doc.get("new_item_code")
    if item and frappe.db.exists("Item", item):
        frappe.db.set_value("Item", item, "modified", now_datetime(), update_modified=False)


def contents(item_names):
    """The items in each bundle among these items: {item: [{item, quantity, unit}]}. Disabled bundles left out."""
    if not item_names:
        return {}
    filters = {"new_item_code": ["in", list(item_names)]}
    if frappe.get_meta("Product Bundle").has_field("disabled"):
        filters["disabled"] = 0
    bundles = frappe.get_all("Product Bundle", filters=filters, fields=["name", "new_item_code"])
    if not bundles:
        return {}
    owner = {b.name: b.new_item_code for b in bundles}
    out = {}
    for row in frappe.get_all(
        "Product Bundle Item", filters={"parenttype": "Product Bundle", "parent": ["in", list(owner)]},
        fields=["parent", "item_code", "qty", "uom"], order_by="idx asc",
    ):
        out.setdefault(owner[row.parent], []).append({"item": row.item_code, "quantity": row.qty, "unit": row.uom})
    return out
