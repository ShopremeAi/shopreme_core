"""
Sync Cleanup

Scheduled task to clean up old sync records.
"""

import frappe
from datetime import datetime, timedelta


def cleanup_old_sync_records():
    """
    Daily cleanup: Remove Sync Session and Sync Batch records older than 90 days.

    Field note:
    - Shopreme Sync Batch uses `processed_at` (set when the batch runs)
    - Shopreme Sync Session uses `completed_at` (set when the session finishes)
    """
    cutoff = datetime.utcnow() - timedelta(days=90)
    cutoff_str = cutoff.strftime("%Y-%m-%d %H:%M:%S")

    try:
        # Shopreme Sync Batch — uses `processed_at`
        batches = frappe.get_all(
            "Shopreme Sync Batch",
            filters={"processed_at": ["<", cutoff_str]},
            pluck="name"
        )

        for batch_name in batches:
            frappe.delete_doc("Shopreme Sync Batch", batch_name, ignore_permissions=True)

        # Shopreme Sync Session — uses `completed_at`
        sessions = frappe.get_all(
            "Shopreme Sync Session",
            filters={"completed_at": ["<", cutoff_str]},
            pluck="name"
        )

        for session_name in sessions:
            frappe.delete_doc("Shopreme Sync Session", session_name, ignore_permissions=True)

        frappe.db.commit()
        frappe.logger().info(
            f"[ShopremeSync] Cleaned up {len(batches)} batches and {len(sessions)} sessions older than 90 days"
        )

    except Exception as e:
        frappe.log_error(frappe.get_traceback(), f"ShopremeSync Cleanup Error: {str(e)}")

