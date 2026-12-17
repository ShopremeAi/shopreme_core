"""Keeps the till technical account (tills@shopreme.invalid) working.

Every till syncs as this one account, so disabling or changing it stops every
store at once. These checks run on the server for every save of the User, by
anyone, Administrator included, from Desk, an import or the API.

What they cannot stop: someone with database or console access. To stop all
tills on purpose, untick Enabled on each Shopreme Till instead.
"""

import frappe
from frappe import _

from shopreme_core.till_access import TILL_USER, TILL_USER_ROLES

def _refuse(what):
    # Nothing here runs on import: translations need a request or job context.
    frappe.throw(_("This account is used by every till to sync.") + " " + what, title=_("Till account"))


def keep_till_account(doc, method=None):
    """User before_validate. Runs before User.validate clears new_password."""
    if doc.name != TILL_USER or doc.is_new() or doc.flags.get("shopreme_till_setup"):
        return
    old = frappe.get_doc("User", doc.name)

    if not doc.enabled:
        _refuse(_("It cannot be disabled. To stop a till, untick Enabled on its Shopreme Till."))
    if doc.get("new_password"):
        _refuse(_("It cannot have a password: nobody logs in with it."))
    if (doc.user_type or "") != (old.user_type or ""):
        _refuse(_("Its user type cannot be changed."))
    if (doc.get("api_key") or "") != (old.get("api_key") or ""):
        _refuse(_("It cannot have its own keys: each till has its key on its Shopreme Till."))

    had = {r.role for r in old.roles}
    has = {r.role for r in doc.roles}
    removed = sorted(r for r in had - has if r in TILL_USER_ROLES)
    if removed:
        _refuse(_("Its roles cannot be removed: {0}.").format(", ".join(removed)))
    added = sorted(r for r in has - had if r not in TILL_USER_ROLES)
    if added:
        _refuse(_("It cannot be given other roles: {0}.").format(", ".join(added)))


def refuse_delete(doc, method=None):
    """User on_trash."""
    if doc.name == TILL_USER:
        _refuse(_("It cannot be deleted. To stop a till, untick Enabled on its Shopreme Till."))


def refuse_rename(doc, method=None, old_name=None, new_name=None, merge=False):
    """User before_rename."""
    if doc.name == TILL_USER or old_name == TILL_USER:
        _refuse(_("It cannot be renamed."))
