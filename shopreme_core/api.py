# apps/shopreme_core/shopreme_core/api.py
import frappe
from frappe.core.doctype.user.user import generate_keys

@frappe.whitelist()
def generate_pos_keys(user):
    # Only a System Manager, or the user for themselves. Without this check any
    # logged-in user could make new keys for anyone, the Administrator included.
    if frappe.session.user != user and "System Manager" not in frappe.get_roles():
        frappe.throw("Not permitted", frappe.PermissionError)
         
    # Call the core function
    return generate_keys(user)


@frappe.whitelist()
def receive_sync_batch(**kwargs):
    """
    Main batch sync endpoint — receives batched operations from ShopremePOS terminals.

    Called at: POST /api/method/shopreme_core.api.receive_sync_batch

    This wrapper is required because Frappe resolves @whitelist decorators
    by the exact module path in the URL. The implementation lives in
    sync_batch_receiver.py to keep this file clean.
    """
    from shopreme_core.sync_batch_receiver import receive_sync_batch as _recv
    return _recv(**kwargs)

@frappe.whitelist()
def get_tail_log():
    frappe.only_for("System Manager")
    try:
        import os
        log_path = os.path.join(frappe.utils.get_bench_path(), 'logs', 'frappe.log')
        with open(log_path, 'r') as f:
            lines = f.readlines()
            return "\n".join(lines[-200:])
    except Exception as e:
        return str(e)

