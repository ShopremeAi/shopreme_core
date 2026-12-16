import frappe
from frappe.model.document import Document


class ShopremeTill(Document):
    """A Shopreme POS till. Its key is created by till_api.link_till, never typed by hand."""

    def validate(self):
        if self.is_new() and not self.api_key:
            frappe.throw("Tills are linked from the till's setup screen, not created on Desk.")

    def on_trash(self):
        if self.enabled:
            frappe.throw("Untick Enabled before deleting a till.")
