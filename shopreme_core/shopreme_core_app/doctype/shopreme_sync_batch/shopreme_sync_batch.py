import frappe
from frappe.model.document import Document


class ShopremeSyncBatch(Document):
    """The records of one kind in a till request (D10), with the result of each. Kept 90 days. Written by sync_batch_receiver; read only on Desk."""

    pass
