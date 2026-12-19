import frappe
from frappe.model.document import Document


class ShopremeSyncSession(Document):
    """One request of a till sending its records (D10): which till, when, how many records and the result. Kept 90 days. Written by sync_batch_receiver; read only on Desk."""

    pass
