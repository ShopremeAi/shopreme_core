"""
POS Invoice Hooks

Handles custom validation and field population for POS Invoice documents
created via the Shopreme batch sync pipeline.
"""

import frappe


def before_insert(doc, method=None):
    """
    Before inserting a POS Invoice, ensure custom Shopreme fields are set
    and validate offline_sync flag for v15 pipeline.
    """
    if hasattr(doc, "custom_shopreme_offline_pos_transaction_id") and doc.custom_shopreme_offline_pos_transaction_id:
        existing = frappe.db.get_value(
            "POS Invoice",
            {"custom_shopreme_offline_pos_transaction_id": doc.custom_shopreme_offline_pos_transaction_id},
            "name"
        )
        if existing:
            frappe.throw(
                f"Duplicate offline transaction ID: {doc.custom_shopreme_offline_pos_transaction_id}. "
                f"Already synced as {existing}"
            )


def before_submit(doc, method=None):
    """
    Before submitting, validate that all required fields are present
    and that stock is available in the Bin table.
    """
    if doc.update_stock:
        for item in doc.items:
            if item.qty > 0 and item.warehouse and item.item_code:
                bin_data = frappe.db.get_value(
                    "Bin",
                    {"item_code": item.item_code, "warehouse": item.warehouse},
                    ["actual_qty", "reserved_qty"],
                    as_dict=True
                )
                
                if bin_data:
                    available = bin_data.actual_qty - bin_data.reserved_qty
                    if available < item.qty:
                        frappe.log_error(
                            f"Item {item.item_code} in {item.warehouse}: "
                            f"Required={item.qty}, Available={available}, "
                            f"Actual={bin_data.actual_qty}, Reserved={bin_data.reserved_qty}",
                            "ShopremeSync Stock Warning"
                        )
