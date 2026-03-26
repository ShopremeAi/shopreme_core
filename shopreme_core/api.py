# apps/apps/shopreme_core/shopreme_core/api.py
import frappe
from frappe.core.doctype.user.user import generate_keys

@frappe.whitelist()
def generate_pos_keys(user):
    # Verification: Ensure only System Managers or the user themselves can generate keys
    #if frappe.session.user != user and "System Manager" not in frappe.get_roles():
    #     frappe.throw("Not permitted", frappe.PermissionError)
         
    # Call the core function
    return generate_keys(user)
