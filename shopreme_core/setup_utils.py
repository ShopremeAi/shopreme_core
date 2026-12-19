import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

MODULE = "shopreme_core_app"  # Module Def created from modules.txt

POS_PAGE = "point-of-sale"
POS_PAGE_ALLOWED_ROLES = ("Administrator",)

POS_USER_CUSTOM_FIELDS = {
    "User": [
        {
            "fieldname": "custom_shopreme_pos_user",
            "label": "POS User",
            "fieldtype": "Check",
            "insert_after": "email",
            "module": MODULE,
        },
        {
            # Used by Shopreme's manager app to decide who may log in there.
            "fieldname": "custom_shopreme_mgr_app_user",
            "label": "Is Manager APP User",
            "fieldtype": "Check",
            "insert_after": "custom_shopreme_pos_user",
            "module": MODULE,
        },
    ]
}

# A cashier's PIN is kept only on the till where they set it (B27), never on the Backend.
# This field held PINs in plain text: it is emptied and removed on migrate.
OLD_PIN_FIELD = "custom_shopreme_pos_pin"


# What a till says about each sale and refund (D10): who sold it, the till's own log entry and
# its signature. Read only; kept with the invoice.
SALE_AUDIT_FIELDS = [
    {
        "fieldname": "custom_shopreme_cashier",
        "label": "Cashier Name (Till)",
        "fieldtype": "Data",
        "read_only": 1,
        "no_copy": 1,
        "insert_after": "custom_shopreme_till",
        "module": MODULE,
    },
    {
        "fieldname": "custom_shopreme_operation_log_id",
        "label": "Till Log ID",
        "fieldtype": "Data",
        "read_only": 1,
        "no_copy": 1,
        "insert_after": "custom_shopreme_cashier",
        "module": MODULE,
    },
    {
        "fieldname": "custom_shopreme_till_signature",
        "label": "Till Signature",
        "fieldtype": "Data",
        "read_only": 1,
        "no_copy": 1,
        "insert_after": "custom_shopreme_operation_log_id",
        "module": MODULE,
    },
]


TILL_MARK_FIELDS = [
    {
        "fieldname": "custom_shopreme_till",
        "label": "Shopreme Till",
        "fieldtype": "Link",
        "options": "Shopreme Till",
        "read_only": 1,
        "no_copy": 1,
        "insert_after": "pos_profile",
        "module": MODULE,
    },
    {
        "fieldname": "custom_shopreme_cashier_disabled",
        "label": "Cashier Was Disabled",
        "description": "Sent by a till after this cashier was disabled. Accepted, because the goods and money had already moved.",
        "fieldtype": "Check",
        "read_only": 1,
        "no_copy": 1,
        "in_standard_filter": 1,
        "insert_after": "custom_shopreme_till",
        "module": MODULE,
    },
    {
        "fieldname": "custom_shopreme_profile_disabled",
        "label": "POS Profile Was Disabled",
        "description": "Sent by a till after its POS Profile was disabled. Accepted, because the goods and money had already moved.",
        "fieldtype": "Check",
        "read_only": 1,
        "no_copy": 1,
        "in_standard_filter": 1,
        "insert_after": "custom_shopreme_cashier_disabled",
        "module": MODULE,
    },
]


SALE_MARK_FIELDS = [
    {
        "fieldname": "custom_shopreme_customer_disabled",
        "label": "Customer Was Disabled",
        "description": "Sold by a till to a customer who was disabled before the sale reached the Backend. Accepted, because the goods and money had already moved.",
        "fieldtype": "Check",
        "read_only": 1,
        "no_copy": 1,
        "in_standard_filter": 1,
        "insert_after": "custom_shopreme_profile_disabled",
        "module": MODULE,
    },
    {
        "fieldname": "custom_shopreme_item_disabled",
        "label": "Item Was Disabled",
        "description": "Has an item that was disabled before the sale reached the Backend. Accepted, because the goods and money had already moved.",
        "fieldtype": "Check",
        "read_only": 1,
        "no_copy": 1,
        "in_standard_filter": 1,
        "insert_after": "custom_shopreme_customer_disabled",
        "module": MODULE,
    },
]


# A customer's dates typed on a till. The platform has no field for either.
CUSTOMER_FIELDS = [
    {
        "fieldname": "custom_shopreme_date_of_birth",
        "label": "Date of Birth",
        "fieldtype": "Date",
        "insert_after": "gender",
        "module": MODULE,
    },
    {
        "fieldname": "custom_shopreme_anniversary_date",
        "label": "Anniversary",
        "fieldtype": "Date",
        "insert_after": "custom_shopreme_date_of_birth",
        "module": MODULE,
    },
]


# What a till asks when this payment mode is chosen: a reference number, or the
# card's details. One or the other (payment_modes.validate).
PAYMENT_MODE_FIELDS = [
    {
        "fieldname": "custom_shopreme_ask_reference",
        "label": "Add Reference to This Type?",
        "fieldtype": "Check",
        "insert_after": "type",
        "description": "The till asks for a reference number (a cheque or transfer number) when this mode is used.",
        "module": MODULE,
    },
    {
        "fieldname": "custom_shopreme_is_card",
        "label": "Is Card?",
        "fieldtype": "Check",
        "insert_after": "custom_shopreme_ask_reference",
        "description": "The till asks for the card's last 4 digits, the slip number and the amount on the slip.",
        "module": MODULE,
    },
]

# A card payment's last 4 digits, next to its reference (the slip number), on each payment row.
PAYMENT_ROW_FIELDS = [
    {
        "fieldname": "custom_shopreme_card_last4",
        "label": "Card Last 4",
        "fieldtype": "Data",
        "length": 4,
        "insert_after": "reference_no",
        "read_only": 1,
        "module": MODULE,
    },
]


def create_till_access():
    """Role, technical account, permissions and fields for till access.

    Runs on after_install and after_migrate, so it must be idempotent.
    See shopreme_core/till_access.py.
    """
    from frappe.permissions import add_permission, update_permission_property
    from shopreme_core.till_access import TILL_DOCTYPE, TILL_MANAGER_ROLE, TILL_USER, TILL_USER_ROLES

    if not frappe.db.exists("Role", TILL_MANAGER_ROLE):
        frappe.get_doc({"doctype": "Role", "role_name": TILL_MANAGER_ROLE, "desk_access": 1}).insert(ignore_permissions=True)

    # Managers see and block tills on Desk. Tills are only created by linking.
    if not frappe.db.exists("Custom DocPerm", {"parent": TILL_DOCTYPE, "role": TILL_MANAGER_ROLE}):
        add_permission(TILL_DOCTYPE, TILL_MANAGER_ROLE, 0)
        for prop in ("write", "report", "export", "print"):
            update_permission_property(TILL_DOCTYPE, TILL_MANAGER_ROLE, 0, prop, 1)

    # The one account every till request runs as. It has no password, so nobody
    # can log in with it; its requests can only reach till functions (till_access.guard_till_session).
    if not frappe.db.exists("User", TILL_USER):
        user = frappe.get_doc({
            "doctype": "User",
            "email": TILL_USER,
            "first_name": "Shopreme",
            "last_name": "Tills",
            "user_type": "System User",
            "send_welcome_email": 0,
            "enabled": 1,
        })
        user.flags.no_welcome_mail = True
        user.insert(ignore_permissions=True)
    # till_account_guard refuses disabling or changing this account on Desk, imports and the API.
    user = frappe.get_doc("User", TILL_USER)
    user.flags.shopreme_till_setup = True  # our own setup may add the roles below
    have = {r.role for r in user.roles}
    missing = [role for role in TILL_USER_ROLES if role not in have and frappe.db.exists("Role", role)]
    if missing:
        user.add_roles(*missing)

    create_custom_fields({
        "POS Invoice": TILL_MARK_FIELDS + SALE_MARK_FIELDS + SALE_AUDIT_FIELDS,
        "POS Opening Entry": TILL_MARK_FIELDS,
        "POS Closing Entry": TILL_MARK_FIELDS,
        "Customer": CUSTOMER_FIELDS,
        "Mode of Payment": PAYMENT_MODE_FIELDS,
        "Sales Invoice Payment": PAYMENT_ROW_FIELDS,
    }, update=True)


def create_pos_user_fields():
    """
    Create the Shopreme POS custom fields on User.

    These used to be declared as a top-level `custom_fields` dict in hooks.py,
    which Frappe v15 does not read, so they were never created. Runs on
    `after_install` and `after_migrate`; create_custom_fields is idempotent.
    """
    create_custom_fields(POS_USER_CUSTOM_FIELDS, update=True)
    remove_old_pin_field()


def remove_old_pin_field():
    """Empty the readable POS PIN on every User, then remove the field (B27). Safe to run again."""
    name = f"User-{OLD_PIN_FIELD}"
    if frappe.db.has_column("User", OLD_PIN_FIELD):
        frappe.db.sql(f"UPDATE `tabUser` SET `{OLD_PIN_FIELD}` = NULL")
    if frappe.db.exists("Custom Field", name):
        frappe.delete_doc("Custom Field", name, ignore_permissions=True, force=True)


def disable_standard_pos():
    """
    Restrict the standard ERPNext 'Point Of Sale' page to Administrator so it is
    hidden from the Awesomebar and desk UI, while keeping the Page and the POS
    DocTypes intact for API use by Shopreme POS terminals.

    Runs on `after_install` and `after_migrate`, so it must be idempotent.

    Note: the Custom Role DocType links to a Page through its `page` field
    (fields: page, report, ref_doctype, roles). There is no `doc_name` field.
    """
    if not frappe.db.exists("Page", POS_PAGE):
        # ERPNext (which ships the POS page) is not installed on this site.
        return

    name = frappe.db.get_value("Custom Role", {"page": POS_PAGE}, "name")
    if name:
        custom_role = frappe.get_doc("Custom Role", name)
        if sorted(r.role for r in custom_role.roles) == sorted(POS_PAGE_ALLOWED_ROLES):
            return
        custom_role.set("roles", [])
    else:
        custom_role = frappe.new_doc("Custom Role")
        custom_role.page = POS_PAGE

    for role in POS_PAGE_ALLOWED_ROLES:
        custom_role.append("roles", {"role": role})

    custom_role.save(ignore_permissions=True)
    frappe.clear_cache()
