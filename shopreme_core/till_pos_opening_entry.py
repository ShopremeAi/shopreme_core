import frappe
from frappe import _
from erpnext.accounts.doctype.pos_opening_entry.pos_opening_entry import POSOpeningEntry

from shopreme_core.till_access import from_till


class TillPOSOpeningEntry(POSOpeningEntry):
    """POS Opening Entry that accepts a shift a till already ran.

    The platform refuses a shift when its cashier or POS Profile is disabled.
    For a shift sent by a linked till the goods and money have already moved,
    so it is accepted and marked instead (see till_access.set_owner_and_marks).
    Shifts made any other way are checked exactly as before.
    """

    def validate_pos_profile_and_cashier(self):
        if not from_till():
            return super().validate_pos_profile_and_cashier()

        if not frappe.db.exists("POS Profile", self.pos_profile):
            frappe.throw(_("POS Profile {} does not exist.").format(self.pos_profile))
        if self.company != frappe.db.get_value("POS Profile", self.pos_profile, "company"):
            frappe.throw(
                _("POS Profile {} does not belong to company {}").format(self.pos_profile, self.company)
            )
        self.validate_cashier_of_pos_profile()
