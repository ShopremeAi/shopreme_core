"""
Sync Cleanup

Scheduled task to clean up old sync records (D10): the logs of what tills sent are kept 90 days.
"""

import frappe
from datetime import datetime, timedelta


def cleanup_old_sync_records():
    """Daily: remove Shopreme Sync Batch and Shopreme Sync Session records older than 90 days,
    by when they were received or processed, so a log that never finished goes too."""
    cutoff = (datetime.utcnow() - timedelta(days=90)).strftime("%Y-%m-%d %H:%M:%S")
    try:
        frappe.db.delete("Shopreme Sync Batch", {"processed_at": ["<", cutoff]})
        frappe.db.delete("Shopreme Sync Session", {"received_at": ["<", cutoff]})
        frappe.db.commit()
    except Exception as e:
        frappe.log_error(frappe.get_traceback(), f"ShopremeSync Cleanup Error: {str(e)}")
