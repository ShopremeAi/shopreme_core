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
            "fieldname": "custom_shopreme_pos_pin",
            "label": "POS PIN",
            "fieldtype": "Data",
            "insert_after": "custom_shopreme_pos_user",
            "module": MODULE,
        },
    ]
}


def create_pos_user_fields():
    """
    Create the Shopreme POS custom fields on User.

    These used to be declared as a top-level `custom_fields` dict in hooks.py,
    which Frappe v15 does not read, so they were never created. Runs on
    `after_install` and `after_migrate`; create_custom_fields is idempotent.
    """
    create_custom_fields(POS_USER_CUSTOM_FIELDS, update=True)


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
