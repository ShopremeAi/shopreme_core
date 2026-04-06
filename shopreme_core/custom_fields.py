"""
Shopreme Core - Custom Fields Setup

Installs custom fields on standard ERPNext DocTypes to support ShopremePOS integration.
Run via: bench execute shopreme_core.shopreme_core.custom_fields.setup_custom_fields
"""

import frappe


CUSTOM_FIELDS = {
    "POS Invoice": [
        {
            "fieldname": "custom_shopreme_offline_pos_session_id",
            "fieldtype": "Data",
            "label": "Shopreme Offline POS Session ID",
            "insert_after": "naming_series",
            "read_only": 1,
            "translatable": 1,
        },
        {
            "fieldname": "custom_shopreme_offline_pos_transaction_id",
            "fieldtype": "Data",
            "label": "Shopreme Offline POS Transaction ID",
            "insert_after": "custom_shopreme_offline_pos_session_id",
            "read_only": 1,
            "unique": 1,
            "translatable": 1,
        },
        {
            "fieldname": "custom_shopreme_external_pos_source",
            "fieldtype": "Data",
            "label": "Shopreme External POS Source",
            "insert_after": "custom_shopreme_offline_pos_transaction_id",
            "read_only": 1,
            "translatable": 1,
        },
        {
            "fieldname": "custom_shopreme_cashier",
            "fieldtype": "Data",
            "label": "Shopreme Cashier",
            "insert_after": "custom_shopreme_external_pos_source",
            "read_only": 1,
            "translatable": 1,
        },
        {
            "fieldname": "custom_shopreme_operation_log_id",
            "fieldtype": "Data",
            "label": "Shopreme Operation Log ID",
            "insert_after": "custom_shopreme_cashier",
            "read_only": 1,
            "translatable": 1,
        },
    ],
    "Stock Reservation Entry": [
        {
            "fieldname": "custom_shopreme_terminal_id",
            "fieldtype": "Data",
            "label": "Shopreme Terminal ID",
            "insert_after": "company",
            "read_only": 1,
            "translatable": 1,
        },
        {
            "fieldname": "custom_shopreme_sync_session",
            "fieldtype": "Link",
            "label": "Shopreme Sync Session",
            "insert_after": "custom_shopreme_terminal_id",
            "options": "Shopreme Sync Session",
            "read_only": 1,
        },
    ],
    "Journal Entry": [
        {
            "fieldname": "custom_shopreme_sync_session",
            "fieldtype": "Link",
            "label": "Shopreme Sync Session",
            "insert_after": "company",
            "options": "Shopreme Sync Session",
            "read_only": 1,
        },
        {
            "fieldname": "custom_shopreme_terminal_id",
            "fieldtype": "Data",
            "label": "Shopreme Terminal ID",
            "insert_after": "custom_shopreme_sync_session",
            "read_only": 1,
            "translatable": 1,
        },
    ],
    "POS Opening Entry": [
        {
            "fieldname": "custom_shopreme_offline_session_id",
            "fieldtype": "Data",
            "label": "Shopreme Offline Session ID",
            "insert_after": "pos_profile",
            "read_only": 1,
            "translatable": 1,
        },
        {
            "fieldname": "custom_shopreme_terminal_id",
            "fieldtype": "Data",
            "label": "Shopreme Terminal ID",
            "insert_after": "custom_shopreme_offline_session_id",
            "read_only": 1,
            "translatable": 1,
        },
        {
            "fieldname": "custom_shopreme_sync_session",
            "fieldtype": "Link",
            "label": "Shopreme Sync Session",
            "insert_after": "custom_shopreme_terminal_id",
            "options": "Shopreme Sync Session",
            "read_only": 1,
        },
    ],
    "POS Closing Entry": [
        {
            "fieldname": "custom_shopreme_offline_session_id",
            "fieldtype": "Data",
            "label": "Shopreme Offline Session ID",
            "insert_after": "pos_opening_entry",
            "read_only": 1,
            "translatable": 1,
        },
        {
            "fieldname": "custom_shopreme_terminal_id",
            "fieldtype": "Data",
            "label": "Shopreme Terminal ID",
            "insert_after": "custom_shopreme_offline_session_id",
            "read_only": 1,
            "translatable": 1,
        },
        {
            "fieldname": "custom_shopreme_sync_session",
            "fieldtype": "Link",
            "label": "Shopreme Sync Session",
            "insert_after": "custom_shopreme_terminal_id",
            "options": "Shopreme Sync Session",
            "read_only": 1,
        },
    ],
    "Customer": [
        {
            "fieldname": "custom_shopreme_offline_pos_id",
            "fieldtype": "Data",
            "label": "Shopreme Offline POS ID",
            "insert_after": "naming_series",
            "read_only": 1,
            "unique": 1,
            "translatable": 1,
        },
    ],
}


def setup_custom_fields():
    """Create all custom fields for Shopreme integration."""
    for doctype, fields in CUSTOM_FIELDS.items():
        for field in fields:
            if not frappe.db.exists("Custom Field", f"{doctype}-{field['fieldname']}"):
                custom_field = frappe.get_doc({
                    "doctype": "Custom Field",
                    "dt": doctype,
                    **field,
                })
                custom_field.insert()
                frappe.logger().info(f"[ShopremeSync] Created Custom Field: {doctype} - {field['fieldname']}")
            else:
                frappe.logger().info(f"[ShopremeSync] Custom Field already exists: {doctype} - {field['fieldname']}")
    
    frappe.db.commit()
    frappe.logger().info("[ShopremeSync] All custom fields setup complete")


def after_install():
    """Run after app installation."""
    setup_custom_fields()
