import frappe
from frappe.model.document import Document


class ShopremeTill(Document):
    """A Shopreme POS till. Its key is created by till_api.link_till, never typed by hand."""

    def validate(self):
        if self.is_new() and not self.api_key:
            frappe.throw("Tills are linked from the till's setup screen, not created on Desk.")

    def on_update(self):
        # A blocked till frees its POS Profile, so another till can be linked to it.
        if not self.enabled and self.pos_profile:
            bound = frappe.db.get_value("POS Profile", self.pos_profile, "custom_shopreme_bound_device_id")
            if bound == self.device_id:
                frappe.db.set_value("POS Profile", self.pos_profile, "custom_shopreme_bound_device_id", None)

    def on_trash(self):
        if self.enabled:
            frappe.throw("Untick Enabled before deleting a till.")
