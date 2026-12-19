"""
Shopreme Core - Batch Sync Receiver

Receives batched operations from ShopremePOS terminals and processes them
into ERPNext documents. Creates a Sync Session document for full audit trail.

ERPNext v15 Integration:
- POS Invoice submission uses v15 pipeline with offline_sync flag
- Stock Reservation Entry for soft reservation when terminal goes offline
- Bin table used for real-time availability check at sync time
- Operations received in batches, not individual document state
"""

import frappe
import json
from datetime import datetime
from typing import Any

from shopreme_core import till_access, till_sales


@frappe.whitelist()
def receive_sync_batch(**kwargs):
    """
    Main entry point for receiving batch sync operations from ShopremePOS terminals.
    
    Expected payload structure:
    {
        "batchId": "unique-batch-id",
        "terminalId": "terminal-001",
        "sessionId": "sync-session-uuid",
        "batches": [
            {
                "batchId": "batch-Sales-Invoice-123",
                "docType": "Sales Invoice",
                "operations": [
                    {
                        "queueItemId": "queue-uuid",
                        "localId": "order-uuid",
                        "operation": "CREATE",
                        "payload": { ... },
                        "signature": "hmac-signature",
                        "userEmail": "cashier@example.com",
                        "priority": 1
                    }
                ],
                "createdAt": "2024-01-01T00:00:00Z",
                "terminalId": "terminal-001"
            }
        ],
        "timestamp": "2024-01-01T00:00:00Z",
        "vectorClock": "vc-state-string"
    }
    """
    try:
        # Parse the request body
        raw_data = frappe.request.get_data(as_text=True)
        data = json.loads(raw_data)
        
        batch_id = data.get("batchId")
        terminal_id = data.get("terminalId")
        session_id = data.get("sessionId")
        batches = data.get("batches", [])
        timestamp = data.get("timestamp")
        vector_clock = data.get("vectorClock", "")
        
        till = till_access.current_till()
        if till:
            # A linked till is known by its key, whatever it writes in the batch.
            terminal_id = till.name

        if not batch_id or not terminal_id or not batches:
            frappe.throw("Missing required fields: batchId, terminalId, or batches")
        
        # Create Sync Session for audit trail
        sync_session = create_sync_session(batch_id, terminal_id, session_id, timestamp, vector_clock, data)
        
        results = []
        total_success = 0
        total_conflict = 0
        total_error = 0
        
        for batch_data in batches:
            doc_type = batch_data.get("docType")
            operations = batch_data.get("operations", [])
            
            if not doc_type or not operations:
                continue
            
            # A till sends Shopreme records (sale, refund, shift_opening, customer):
            # they are turned into documents here, from the till's POS Profile.
            doc_type, operations = till_sales.translate(doc_type, operations, till)

            frappe.logger().info(f"[ShopremeSync] Processing batch for {doc_type}: {len(operations)} operations")
            
            # Process the batch based on DocType
            batch_result = process_doc_type_batch(doc_type, operations, sync_session.name, terminal_id)
            results.append(batch_result)
            
            total_success += batch_result.get("successCount", 0)
            total_conflict += batch_result.get("conflictCount", 0)
            total_error += batch_result.get("errorCount", 0)
        
        # Update sync session with final status
        update_sync_session_status(sync_session.name, total_success, total_conflict, total_error)
        
        return {
            "message": {
                "success": total_error == 0,
                "syncSessionId": sync_session.name,
                "message": f"Processed {total_success + total_conflict + total_error} operations: {total_success} synced, {total_conflict} conflicts, {total_error} errors",
                "results": results,
                "timestamp": datetime.utcnow().isoformat()
            }
        }
        
    except Exception as e:
        # Kept before the request fails: a failed request undoes everything, its log entry too (D11).
        frappe.db.rollback()
        till = till_access.current_till()
        frappe.log_error(
            title=f"Till {till.name if till else '?'} batch refused: {str(e)}"[:140], message=frappe.get_traceback(),
            reference_doctype=till_access.TILL_DOCTYPE if till else None, reference_name=till.name if till else None,
        )
        frappe.db.commit()
        frappe.throw(f"Batch sync failed: {str(e)}")


def create_sync_session(batch_id, terminal_id, session_id, timestamp, vector_clock, raw_data):
    """Create a Sync Session document for audit trail."""
    try:
        session = frappe.get_doc({
            "doctype": "Shopreme Sync Session",
            "batch_id": batch_id,
            "terminal_id": terminal_id,
            "client_session_id": session_id or "",
            "received_at": datetime.utcnow(),
            "status": "Processing",
            "vector_clock": vector_clock,
            "raw_payload": json.dumps(raw_data, default=str)[:100000],  # Truncate for safety
            "operation_count": sum(len(b.get("operations", [])) for b in raw_data.get("batches", []))
        })
        session.insert(ignore_permissions=True)
        frappe.db.commit()
        return session
    except Exception:
        # If Sync Session DocType doesn't exist yet, return a dummy object
        frappe.logger().warning("[ShopremeSync] Shopreme Sync Session DocType not found, skipping audit log")
        return frappe._dict(name=f"NO-SESSION-{batch_id}")


def update_sync_session_status(session_name, success, conflict, error):
    """Update the sync session with final counts and status."""
    try:
        session = frappe.get_doc("Shopreme Sync Session", session_name)
        session.status = "Completed" if error == 0 else "Partially Failed"
        session.success_count = success
        session.conflict_count = conflict
        session.error_count = error
        session.completed_at = datetime.utcnow()
        session.save(ignore_permissions=True)
        frappe.db.commit()
    except Exception:
        pass  # Non-critical if session logging fails


def process_doc_type_batch(doc_type, operations, sync_session_id, terminal_id):
    """
    Process a batch of operations for a specific DocType.
    Returns a batch result with per-operation outcomes.
    """
    processor = get_batch_processor(doc_type)
    
    operation_results = []
    success_count = 0
    conflict_count = 0
    error_count = 0
    
    for op in operations:
        try:
            result = processor.process_operation(op, sync_session_id, terminal_id)
            operation_results.append(result)
            
            if result.get("success"):
                success_count += 1
            elif result.get("conflictType"):
                conflict_count += 1
            else:
                error_count += 1
                
        except Exception as e:
            error_count += 1
            operation_results.append({
                "queueItemId": op.get("queueItemId"),
                "localId": op.get("localId"),
                "success": False,
                "error": str(e)
            })
            frappe.db.rollback()
            keep_refusal(processor, op, e)
    
    # Create Sync Batch record for audit
    create_sync_batch_record(doc_type, operations, operation_results, sync_session_id, terminal_id)
    
    return {
        "docType": doc_type,
        "totalCount": len(operations),
        "successCount": success_count,
        "conflictCount": conflict_count,
        "errorCount": error_count,
        "operations": operation_results
    }


def get_batch_processor(doc_type):
    """Get the appropriate processor for the DocType."""
    processors = {
        "Sales Invoice": POSInvoiceBatchProcessor(),
        "Sales Invoice Return": POSInvoiceReturnBatchProcessor(),
        "Stock Reservation Entry": StockReservationBatchProcessor(),
        "Journal Entry": JournalEntryBatchProcessor(),
        "POS Opening Entry": POSOpeningEntryBatchProcessor(),
        "POS Closing Entry": POSClosingEntryBatchProcessor(),
        "Customer": CustomerBatchProcessor(),
    }
    
    processor = processors.get(doc_type)
    if not processor:
        raise ValueError(f"Unsupported DocType for batch processing: {doc_type}")
    
    return processor


# What each processor saves, in the words a manager knows, for the Error Log.
RECORD_KINDS = {
    "POSInvoiceBatchProcessor": "sale",
    "POSInvoiceReturnBatchProcessor": "refund",
    "StockReservationBatchProcessor": "stock reservation",
    "JournalEntryBatchProcessor": "journal entry",
    "POSOpeningEntryBatchProcessor": "session opening",
    "POSClosingEntryBatchProcessor": "session closing",
    "CustomerBatchProcessor": "customer",
}


def keep_refusal(processor, operation, error):
    """Keep why a till's record was refused, in Desk's Error Log (D11).

    Called after the failed save was undone, and saved at once: an entry written before the undo,
    or left unsaved until a later record of the same batch fails, used to vanish. The entry names
    the till (and links to it), the kind of record and its number on the till.
    """
    try:
        till = till_access.current_till()
        kind = RECORD_KINDS.get(type(processor).__name__, type(processor).__name__) if processor else "record"
        reason = str(error) or type(error).__name__
        title = f"Till {till.name if till else '?'} refused {kind} {operation.get('localId') or ''}: {reason}"
        frappe.log_error(
            title=title[:140],
            message=f"{title}\n\nCashier: {operation.get('userEmail') or '-'}\n\n{frappe.get_traceback()}",
            reference_doctype=till_access.TILL_DOCTYPE if till else None,
            reference_name=till.name if till else None,
        )
        frappe.db.commit()
    except Exception:
        frappe.logger().warning(f"[ShopremeSync] Could not keep the refusal of {operation.get('localId')}")


def create_sync_batch_record(doc_type, operations, results, sync_session_id, terminal_id):
    """Create a Sync Batch record for audit trail."""
    try:
        batch = frappe.get_doc({
            "doctype": "Shopreme Sync Batch",
            "sync_session": sync_session_id,
            "terminal_id": terminal_id,
            "doc_type": doc_type,
            "operation_count": len(operations),
            "success_count": sum(1 for r in results if r.get("success")),
            "conflict_count": sum(1 for r in results if r.get("conflictType")),
            "error_count": sum(1 for r in results if not r.get("success") and not r.get("conflictType")),
            "processed_at": datetime.utcnow(),
            "details": json.dumps({
                "operations": [{"localId": op.get("localId"), "result": r} for op, r in zip(operations, results)],
            }, default=str)[:100000]
        })
        batch.insert(ignore_permissions=True)
        frappe.db.commit()
    except Exception:
        frappe.logger().warning(f"[ShopremeSync] Failed to create Sync Batch record for {doc_type}")


class BaseBatchProcessor:
    """Base class for batch processors."""
    
    def process_operation(self, operation, sync_session_id, terminal_id):
        """Process a single operation. Override in subclasses."""
        raise NotImplementedError
    
    def get_user_email(self, operation):
        """Extract user email from operation for authentication context."""
        return operation.get("userEmail")
    
    def set_user_context(self, user_email, payload=None):
        """Set the user context for document creation."""
        self.caller = frappe.session.user
        if till_access.current_till():
            # A till's records are created by the till account and owned by the cashier.
            till_access.begin_record(user_email, payload)
            return
        user = frappe.db.get_value("User", user_email, "name") if user_email else None
        if user and user != self.caller:
            # Only a System Manager may sync records made by someone else
            if "System Manager" not in frappe.get_roles(self.caller):
                frappe.throw(f"{self.caller} may not sync records of another user", frappe.PermissionError)
            frappe.set_user(user)
    
    def reset_user_context(self):
        """Go back to the user who made the request."""
        till_access.end_record()
        if frappe.session.user != self.caller:
            frappe.set_user(self.caller)
    
    def _tax_rows(self, taxes, company):
        """Tax rows of an invoice. The amounts are worked out by the invoice itself."""
        cost_center = frappe.get_cached_value("Company", company, "cost_center") if company else None
        return [
            {
                "charge_type": tax.get("charge_type") or "On Net Total",
                "account_head": tax.get("account_head"),
                "description": tax.get("description") or tax.get("account_head"),
                "rate": tax.get("rate"),
                "included_in_print_rate": tax.get("included_in_print_rate") or 0,
                "cost_center": cost_center,
            }
            for tax in taxes or []
        ]

    def check_bin_availability(self, item_code, warehouse, required_qty):
        """
        Check Bin table for real-time stock availability.
        Returns (available, actual_qty, reserved_qty, projected_qty)
        """
        bin_name = frappe.db.get_value("Bin", {"item_code": item_code, "warehouse": warehouse})
        
        if not bin_name:
            return False, 0, 0, 0
        
        bin_doc = frappe.get_doc("Bin", bin_name)
        available_qty = bin_doc.actual_qty - bin_doc.reserved_qty
        
        return (
            available_qty >= required_qty,
            bin_doc.actual_qty,
            bin_doc.reserved_qty,
            bin_doc.projected_qty
        )


class POSInvoiceBatchProcessor(BaseBatchProcessor):
    """Process POS Invoice batch operations."""
    
    def process_operation(self, operation, sync_session_id, terminal_id):
        user_email = self.get_user_email(operation)
        self.set_user_context(user_email, operation.get("payload"))
        
        try:
            payload = operation.get("payload", {})
            local_id = operation.get("localId")
            
            # Map payload to POS Invoice format
            invoice_data = self._map_to_pos_invoice(payload)
            
            # Check stock availability via Bin table before submission
            self._validate_stock_via_bin(invoice_data)
            
            # Create and submit POS Invoice
            invoice = frappe.get_doc(invoice_data)
            invoice.insert(ignore_permissions=True)
            invoice.submit()
            
            frappe.db.commit()
            
            return {
                "queueItemId": operation.get("queueItemId"),
                "localId": local_id,
                "success": True,
                "erpNextId": invoice.name
            }
            
        except frappe.ValidationError as e:
            frappe.db.rollback()
            keep_refusal(self, operation, e)
            return self._classify_validation_error(operation, e)
        except Exception as e:
            frappe.db.rollback()
            keep_refusal(self, operation, e)
            return {
                "queueItemId": operation.get("queueItemId"),
                "localId": operation.get("localId"),
                "success": False,
                "error": str(e)
            }
        finally:
            self.reset_user_context()
    
    def _map_to_pos_invoice(self, payload):
        """Map the incoming payload to ERPNext POS Invoice format."""
        items = payload.get("items", [])
        payments = payload.get("payments", [])
        
        invoice = {
            "doctype": "POS Invoice",
            "is_pos": 1,
            "update_stock": 1,
            "offline_sync": 1,  # ERPNext v15 built-in flag for offline POS submissions
            "ignore_pricing_rule": 1,  # The till has already applied promotions
            "set_posting_time": 1,  # Keep the time of the sale, not of the sync
            "posting_date": payload.get("posting_date") or datetime.utcnow().strftime("%Y-%m-%d"),
            "posting_time": payload.get("posting_time") or datetime.utcnow().strftime("%H:%M:%S"),
            "due_date": payload.get("due_date") or datetime.utcnow().strftime("%Y-%m-%d"),
            "company": payload.get("company"),
            "customer": payload.get("customer"),
            "user": payload.get("user"),
            "currency": payload.get("currency"),
            "selling_price_list": payload.get("selling_price_list"),
            "set_warehouse": payload.get("set_warehouse"),
            "pos_profile": payload.get("pos_profile"),
            "pos_opening_entry": payload.get("pos_opening_entry"),
            "custom_shopreme_offline_pos_session_id": payload.get("custom_shopreme_offline_pos_session_id"),
            "custom_shopreme_offline_pos_transaction_id": payload.get("custom_shopreme_offline_pos_transaction_id"),
            "custom_shopreme_external_pos_source": payload.get("custom_shopreme_external_pos_source"),
            "custom_shopreme_cashier": payload.get("custom_shopreme_cashier"),
            "custom_shopreme_operation_log_id": payload.get("custom_shopreme_operation_log_id"),
            "custom_shopreme_till_signature": payload.get("custom_shopreme_till_signature"),
            # What was discounted at the till and why, the coupon and the cashier's note.
            "remarks": payload.get("remarks"),
            "items": [
                {
                    "item_code": item.get("item_code"),
                    "item_name": item.get("item_name"),
                    "qty": item.get("qty"),
                    # The price before discounts and what was taken off it, shown next to
                    # the rate. The rate is what the customer paid and sets the totals.
                    "price_list_rate": item.get("price_list_rate"),
                    "discount_amount": item.get("discount_amount"),
                    "rate": item.get("rate"),
                    "amount": item.get("amount"),
                    "warehouse": item.get("warehouse"),
                    "income_account": item.get("income_account"),
                    "cost_center": item.get("cost_center"),
                    "uom": item.get("uom"),
                    "conversion_factor": item.get("conversion_factor", 1.0),
                    "stock_uom": item.get("stock_uom"),
                }
                for item in items
            ],
            "payments": [
                {
                    "mode_of_payment": p.get("mode_of_payment"),
                    "amount": p.get("amount"),
                    "account": p.get("account"),
                    # What the cashier typed for it: a reference (or a card's slip number) and a card's last 4 digits.
                    "reference_no": p.get("reference_no"),
                    "custom_shopreme_card_last4": p.get("custom_shopreme_card_last4"),
                }
                for p in payments
            ] if payments else [],
            "taxes_and_charges": payload.get("taxes_and_charges"),
            "taxes": self._tax_rows(payload.get("taxes"), payload.get("company")),
        }
        
        # Add sales team if present
        if payload.get("sales_team"):
            invoice["sales_team"] = payload["sales_team"]
        
        # Add totals
        invoice.update({
            "total": payload.get("total"),
            "net_total": payload.get("net_total"),
            "grand_total": payload.get("grand_total"),
            "base_grand_total": payload.get("base_grand_total"),
            "paid_amount": payload.get("paid_amount"),
            "outstanding_amount": payload.get("outstanding_amount", 0),
        })
        
        return invoice
    
    def _validate_stock_via_bin(self, invoice_data):
        """Check Bin table for stock availability before creating invoice."""
        for item in invoice_data.get("items", []):
            if item.get("qty", 0) > 0 and item.get("warehouse") and item.get("item_code"):
                available, actual, reserved, projected = self.check_bin_availability(
                    item["item_code"],
                    item["warehouse"],
                    abs(item["qty"])
                )
                
                if not available:
                    frappe.logger().warning(
                        f"[ShopremeSync] Stock check: {item['item_code']}@{item['warehouse']} - "
                        f"Required: {abs(item['qty'])}, Actual: {actual}, Reserved: {reserved}"
                    )
                    # Don't block - let ERPNext handle the validation and return proper error
    
    def _classify_validation_error(self, operation, error):
        """Classify validation errors for conflict resolution."""
        error_str = str(error).lower()
        
        if "not enough stock" in error_str or "insufficient stock" in error_str:
            return {
                "queueItemId": operation.get("queueItemId"),
                "localId": operation.get("localId"),
                "success": False,
                "conflictType": "AUTO_RESOLVE",
                "conflictReason": "STOCK_OUT",
                "error": str(error),
                "suggestedData": {"use_conflict_warehouse": True}
            }
        
        if "price" in error_str and ("drift" in error_str or "difference" in error_str):
            return {
                "queueItemId": operation.get("queueItemId"),
                "localId": operation.get("localId"),
                "success": False,
                "conflictType": "COMPENSATE",
                "conflictReason": "PRICE_DRIFT",
                "error": str(error)
            }
        
        return {
            "queueItemId": operation.get("queueItemId"),
            "localId": operation.get("localId"),
            "success": False,
            "error": str(error)
        }


class POSInvoiceReturnBatchProcessor(BaseBatchProcessor):
    """Process POS Invoice Return (refund) batch operations."""
    
    def process_operation(self, operation, sync_session_id, terminal_id):
        user_email = self.get_user_email(operation)
        self.set_user_context(user_email, operation.get("payload"))
        
        try:
            payload = operation.get("payload", {})
            local_id = operation.get("localId")
            
            # Resolve return_against if it's a local ID
            return_against = payload.get("return_against") or payload.get("originalTransactionId")
            if return_against and return_against.startswith(("ORD-", "order-")):
                # Look up by custom transaction ID
                found = frappe.db.get_value(
                    "POS Invoice",
                    {"custom_shopreme_offline_pos_transaction_id": return_against},
                    "name"
                )
                if found:
                    return_against = found
            
            invoice_data = self._map_to_pos_invoice_return(payload, return_against)
            
            invoice = frappe.get_doc(invoice_data)
            invoice.insert(ignore_permissions=True)
            invoice.submit()
            
            frappe.db.commit()
            
            return {
                "queueItemId": operation.get("queueItemId"),
                "localId": local_id,
                "success": True,
                "erpNextId": invoice.name
            }
            
        except Exception as e:
            frappe.db.rollback()
            keep_refusal(self, operation, e)
            return {
                "queueItemId": operation.get("queueItemId"),
                "localId": operation.get("localId"),
                "success": False,
                "error": str(e)
            }
        finally:
            self.reset_user_context()
    
    def _map_to_pos_invoice_return(self, payload, return_against):
        """Map payload to POS Invoice Return format."""
        items = payload.get("items", [])
        payments = payload.get("payments", [])
        
        # Negate quantities and amounts for returns
        negated_items = []
        for item in items:
            negated_items.append({
                "item_code": item.get("item_code"),
                "item_name": item.get("item_name"),
                "qty": -abs(item.get("qty", 0)),
                "rate": item.get("rate"),
                "amount": -abs(item.get("amount", 0)),
                "warehouse": item.get("warehouse"),
                "income_account": item.get("income_account"),
                "cost_center": item.get("cost_center"),
            })
        
        negated_payments = []
        for p in payments:
            negated_payments.append({
                "mode_of_payment": p.get("mode_of_payment"),
                "amount": -abs(p.get("amount", 0)),
                "account": p.get("account"),
                "reference_no": p.get("reference_no"),
                "custom_shopreme_card_last4": p.get("custom_shopreme_card_last4"),
            })
        
        return {
            "doctype": "POS Invoice",
            "is_pos": 1,
            "update_stock": 1,
            "is_return": 1,
            "return_against": return_against,
            "offline_sync": 1,  # ERPNext v15 built-in flag for offline POS submissions
            "ignore_pricing_rule": 1,  # The till has already applied promotions
            "set_posting_time": 1,  # Keep the time of the refund, not of the sync
            "posting_date": payload.get("posting_date") or datetime.utcnow().strftime("%Y-%m-%d"),
            "posting_time": payload.get("posting_time") or datetime.utcnow().strftime("%H:%M:%S"),
            "company": payload.get("company"),
            "customer": payload.get("customer"),
            "currency": payload.get("currency"),
            "set_warehouse": payload.get("set_warehouse"),
            "pos_profile": payload.get("pos_profile"),
            "custom_shopreme_offline_pos_session_id": payload.get("custom_shopreme_offline_pos_session_id"),
            "custom_shopreme_offline_pos_transaction_id": payload.get("custom_shopreme_offline_pos_transaction_id"),
            "custom_shopreme_cashier": payload.get("custom_shopreme_cashier"),
            "custom_shopreme_operation_log_id": payload.get("custom_shopreme_operation_log_id"),
            "custom_shopreme_till_signature": payload.get("custom_shopreme_till_signature"),
            "items": negated_items,
            "payments": negated_payments,
            # The tax of the original sale, which may differ from today's
            "taxes": self._tax_rows(
                frappe.get_all(
                    "Sales Taxes and Charges",
                    filters={"parent": return_against, "parenttype": "POS Invoice"},
                    fields=["charge_type", "account_head", "description", "rate", "included_in_print_rate"],
                    order_by="idx",
                ) if return_against else [],
                payload.get("company"),
            ),
        }


class StockReservationBatchProcessor(BaseBatchProcessor):
    """Process Stock Reservation Entry batch operations."""
    
    def process_operation(self, operation, sync_session_id, terminal_id):
        user_email = self.get_user_email(operation)
        self.set_user_context(user_email, operation.get("payload"))
        
        try:
            payload = operation.get("payload", {})
            local_id = operation.get("localId")
            
            # Check Bin for actual availability
            available, actual, reserved, projected = self.check_bin_availability(
                payload.get("item_code"),
                payload.get("warehouse"),
                payload.get("reserved_qty", 0)
            )
            
            if not available:
                frappe.logger().warning(
                    f"[ShopremeSync] SRE stock unavailable: {payload.get('item_code')}@{payload.get('warehouse')}"
                )
            
            sre = frappe.get_doc({
                "doctype": "Stock Reservation Entry",
                "item_code": payload.get("item_code"),
                "warehouse": payload.get("warehouse"),
                "reserved_qty": payload.get("reserved_qty"),
                "voucher_type": payload.get("voucher_type", "Sales Invoice"),
                "voucher_no": payload.get("voucher_no"),
                "company": payload.get("company"),
                "custom_shopreme_terminal_id": terminal_id,
                "custom_shopreme_sync_session": sync_session_id,
            })
            
            sre.insert(ignore_permissions=True)
            sre.submit()
            
            frappe.db.commit()
            
            return {
                "queueItemId": operation.get("queueItemId"),
                "localId": local_id,
                "success": True,
                "erpNextId": sre.name
            }
            
        except Exception as e:
            frappe.db.rollback()
            keep_refusal(self, operation, e)
            return {
                "queueItemId": operation.get("queueItemId"),
                "localId": operation.get("localId"),
                "success": False,
                "error": str(e)
            }
        finally:
            self.reset_user_context()


class JournalEntryBatchProcessor(BaseBatchProcessor):
    """Process Journal Entry batch operations."""
    
    def process_operation(self, operation, sync_session_id, terminal_id):
        user_email = self.get_user_email(operation)
        self.set_user_context(user_email, operation.get("payload"))
        
        try:
            payload = operation.get("payload", {})
            local_id = operation.get("localId")
            
            je = frappe.get_doc({
                "doctype": "Journal Entry",
                "voucher_type": payload.get("voucher_type", "Journal Entry"),
                "posting_date": payload.get("posting_date") or datetime.utcnow().strftime("%Y-%m-%d"),
                "company": payload.get("company"),
                "user_remark": payload.get("user_remark"),
                "accounts": payload.get("accounts", []),
                "custom_shopreme_sync_session": sync_session_id,
                "custom_shopreme_terminal_id": terminal_id,
            })
            
            je.insert(ignore_permissions=True)
            je.submit()
            
            frappe.db.commit()
            
            return {
                "queueItemId": operation.get("queueItemId"),
                "localId": local_id,
                "success": True,
                "erpNextId": je.name
            }
            
        except Exception as e:
            frappe.db.rollback()
            keep_refusal(self, operation, e)
            return {
                "queueItemId": operation.get("queueItemId"),
                "localId": operation.get("localId"),
                "success": False,
                "error": str(e)
            }
        finally:
            self.reset_user_context()


class POSOpeningEntryBatchProcessor(BaseBatchProcessor):
    """Process POS Opening Entry batch operations."""
    
    def process_operation(self, operation, sync_session_id, terminal_id):
        user_email = self.get_user_email(operation)
        self.set_user_context(user_email, operation.get("payload"))
        
        try:
            payload = operation.get("payload", {})
            local_id = operation.get("localId")
            
            opening = frappe.get_doc({
                "doctype": "POS Opening Entry",
                "period_start_date": payload.get("period_start_date").replace("T", " ")[:19] if payload.get("period_start_date") and "T" in payload.get("period_start_date") else payload.get("period_start_date"),
                "period_end_date": payload.get("period_end_date").replace("T", " ")[:19] if payload.get("period_end_date") and "T" in payload.get("period_end_date") else payload.get("period_end_date"),
                "status": "Open",
                "company": payload.get("company"),
                "pos_profile": payload.get("pos_profile"),
                "pos_closing_entry": payload.get("pos_closing_entry"),
                "user": payload.get("user") or user_email or frappe.session.user,
                "owner": payload.get("owner") or user_email or frappe.session.user,
                "custom_shopreme_offline_session_id": payload.get("custom_shopreme_offline_session_id"),
                "custom_shopreme_terminal_id": terminal_id,
                "custom_shopreme_sync_session": sync_session_id,
                "balance_details": payload.get("balance_details", []),
            })
            
            opening.insert(ignore_permissions=True)
            opening.submit()
            
            frappe.db.commit()
            
            return {
                "queueItemId": operation.get("queueItemId"),
                "localId": local_id,
                "success": True,
                "erpNextId": opening.name
            }
            
        except Exception as e:
            frappe.db.rollback()
            keep_refusal(self, operation, e)
            return {
                "queueItemId": operation.get("queueItemId"),
                "localId": operation.get("localId"),
                "success": False,
                "error": str(e)
            }
        finally:
            self.reset_user_context()


class POSClosingEntryBatchProcessor(BaseBatchProcessor):
    """
    Process POS Closing Entry batch operations.

    The terminal sends the full payload including:
    - pos_opening_entry: the linked opening entry name
    - period_end_date: closing date/time
    - payment_reconciliation: list of payment mode totals from the terminal
    - pos_invoices: optional list of invoice names for reconciliation
    """

    def process_operation(self, operation, sync_session_id, terminal_id):
        user_email = self.get_user_email(operation)
        self.set_user_context(user_email, operation.get("payload"))

        try:
            payload = operation.get("payload", {})
            local_id = operation.get("localId")

            opening_entry = payload.get("pos_opening_entry")
            if not opening_entry:
                return {
                    "queueItemId": operation.get("queueItemId"),
                    "localId": local_id,
                    "success": False,
                    "error": "Missing pos_opening_entry in POS Closing Entry payload"
                }

            # Validate the opening entry exists and is open
            opening_status = frappe.db.get_value("POS Opening Entry", opening_entry, "status")
            if not opening_status:
                return {
                    "queueItemId": operation.get("queueItemId"),
                    "localId": local_id,
                    "success": False,
                    "error": f"POS Opening Entry not found: {opening_entry}"
                }

            # Idempotency: check if a closing entry already exists for this opening
            existing_closing = frappe.db.get_value(
                "POS Closing Entry",
                {"pos_opening_entry": opening_entry, "docstatus": 1},
                "name"
            )
            if existing_closing:
                frappe.logger().info(
                    f"[ShopremeSync] POS Closing Entry already exists for {opening_entry}: {existing_closing}"
                )
                return {
                    "queueItemId": operation.get("queueItemId"),
                    "localId": local_id,
                    "success": True,
                    "erpNextId": existing_closing
                }

            # Build the closing entry document
            closing_doc = {
                "doctype": "POS Closing Entry",
                "pos_opening_entry": opening_entry,
                "period_end_date": payload.get("period_end_date").replace("T", " ")[:19] if payload.get("period_end_date") and "T" in payload.get("period_end_date") else (payload.get("period_end_date") or datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S")),
                "pos_profile": payload.get("pos_profile"),
                "company": payload.get("company"),
                "user": user_email or frappe.session.user,
                "custom_shopreme_offline_session_id": payload.get("custom_shopreme_offline_session_id"),
                "custom_shopreme_terminal_id": terminal_id,
                "custom_shopreme_sync_session": sync_session_id,
            }

            # Payment reconciliation — totals per mode of payment as reported by the terminal
            payment_reconciliation = payload.get("payment_reconciliation", [])
            if payment_reconciliation:
                closing_doc["payment_reconciliation"] = [
                    {
                        "mode_of_payment": pr.get("mode_of_payment"),
                        "opening_amount": pr.get("opening_amount", 0),
                        "expected_amount": pr.get("expected_amount", 0),
                        "closing_amount": pr.get("closing_amount", 0),
                        "difference": pr.get("difference", 0),
                    }
                    for pr in payment_reconciliation
                ]

            # Attach known POS invoices if provided by the terminal
            pos_invoices = payload.get("pos_invoices", [])
            if pos_invoices:
                closing_doc["pos_transactions"] = [
                    {"pos_invoice": inv} for inv in pos_invoices if isinstance(inv, str)
                ]

            if till_access.current_till() and not closing_doc.get("pos_transactions"):
                # A till cannot list invoices on the Backend: the shift's own sales are found here.
                closing_doc["pos_transactions"] = [
                    {"pos_invoice": name}
                    for name in till_access.shift_invoices(opening_entry, closing_doc["user"], closing_doc["period_end_date"])
                ]

            closing = frappe.get_doc(closing_doc)
            closing.insert(ignore_permissions=True)
            closing.submit()

            frappe.db.commit()

            frappe.logger().info(
                f"[ShopremeSync] POS Closing Entry created: {closing.name} for opening {opening_entry}"
            )

            return {
                "queueItemId": operation.get("queueItemId"),
                "localId": local_id,
                "success": True,
                "erpNextId": closing.name
            }

        except Exception as e:
            frappe.db.rollback()
            keep_refusal(self, operation, e)
            return {
                "queueItemId": operation.get("queueItemId"),
                "localId": operation.get("localId"),
                "success": False,
                "error": str(e)
            }
        finally:
            self.reset_user_context()


class CustomerBatchProcessor(BaseBatchProcessor):
    """Process Customer batch operations."""
    
    def process_operation(self, operation, sync_session_id, terminal_id):
        user_email = self.get_user_email(operation)
        self.set_user_context(user_email, operation.get("payload"))
        
        try:
            payload = operation.get("payload", {})
            local_id = operation.get("localId")
            op_type = operation.get("operation", "CREATE")
            
            # Check for existing customer by offline ID (idempotent create)
            offline_id = payload.get("custom_shopreme_offline_pos_id") or local_id
            existing = None
            
            if offline_id and op_type == "CREATE":
                existing = frappe.db.get_value(
                    "Customer",
                    {"custom_shopreme_offline_pos_id": offline_id},
                    "name"
                )
            
            if existing:
                # Update existing customer
                customer = frappe.get_doc("Customer", existing)
                self._update_customer_fields(customer, payload)
                customer.save(ignore_permissions=True)
                erpnext_id = existing
            else:
                # Create new customer
                customer = frappe.get_doc(self._map_to_customer(payload, local_id, sync_session_id))
                customer.insert(ignore_permissions=True)
                erpnext_id = customer.name
            
            # Sync Contact if email/phone provided
            if payload.get("email") or payload.get("phone"):
                self._sync_contact(customer.name, payload, op_type)
            
            # Sync Address if address data provided
            if payload.get("street1") and payload.get("city"):
                self._sync_address(customer.name, payload)
            
            frappe.db.commit()
            
            return {
                "queueItemId": operation.get("queueItemId"),
                "localId": local_id,
                "success": True,
                "erpNextId": erpnext_id
            }
            
        except Exception as e:
            frappe.db.rollback()
            keep_refusal(self, operation, e)
            return {
                "queueItemId": operation.get("queueItemId"),
                "localId": operation.get("localId"),
                "success": False,
                "error": str(e)
            }
        finally:
            self.reset_user_context()
    
    def _map_to_customer(self, payload, local_id, sync_session_id):
        """Map payload to Customer document."""
        return {
            "doctype": "Customer",
            "customer_name": payload.get("name") or payload.get("customer_name") or "Walk-In Customer",
            "customer_type": payload.get("customer_type") or "Individual",
            "customer_group": payload.get("customer_group") or "All Customer Groups",
            "territory": payload.get("territory") or "All Territories",
            "default_currency": payload.get("currency"),
            "language": payload.get("language"),
            "gender": payload.get("gender"),
            "custom_shopreme_offline_pos_id": local_id,
            "custom_shopreme_sync_session": sync_session_id,
        }
    
    def _update_customer_fields(self, customer, payload):
        """Update customer fields from payload."""
        if payload.get("name"):
            customer.customer_name = payload["name"]
        if payload.get("customer_group"):
            customer.customer_group = payload["customer_group"]
        if payload.get("territory"):
            customer.territory = payload["territory"]
        if payload.get("language"):
            customer.language = payload["language"]
        if payload.get("gender"):
            customer.gender = payload["gender"]
    
    def _sync_contact(self, customer_name, payload, op_type):
        """Sync Contact document for the customer."""
        contact_data = {
            "doctype": "Contact",
            "first_name": payload.get("name", "").split()[0] if payload.get("name") else "Contact",
            "email_id": payload.get("email"),
            "mobile_no": payload.get("phone"),
            "company_name": payload.get("companyName"),
            "gender": payload.get("gender"),
            "is_primary_contact": 1,
            "links": [{
                "link_doctype": "Customer",
                "link_name": customer_name
            }]
        }
        
        existing_contact = frappe.db.get_value(
            "Contact",
            {"email_id": payload.get("email")} if payload.get("email") else None
        )
        
        if existing_contact and op_type == "UPDATE":
            contact = frappe.get_doc("Contact", existing_contact)
            contact.update(contact_data)
            contact.save(ignore_permissions=True)
        else:
            contact = frappe.get_doc(contact_data)
            contact.insert(ignore_permissions=True)
    
    def _sync_address(self, customer_name, payload):
        """Sync Address document for the customer."""
        country = payload.get("country")
        if not country:
            default_company = frappe.db.get_single_value("Global Defaults", "default_company")
            if default_company:
                country = frappe.db.get_value("Company", default_company, "country")
        
        address = frappe.get_doc({
            "doctype": "Address",
            "address_title": payload.get("name") or "Default Address",
            "address_type": "Billing",
            "address_line1": payload.get("street1"),
            "address_line2": payload.get("street2"),
            "city": payload.get("city"),
            "state": payload.get("state"),
            "pincode": payload.get("postal_code"),
            "country": country,
            "is_primary_address": 1,
            "links": [{
                "link_doctype": "Customer",
                "link_name": customer_name
            }]
        })
        address.insert(ignore_permissions=True)
