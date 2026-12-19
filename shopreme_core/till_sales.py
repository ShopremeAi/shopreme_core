"""
Sales, refunds and shift openings as a till sends them, in Shopreme's own
names, turned into the platform's documents for the receiver.

A till says what happened at its counter: the lines, payments, tax, totals,
cashier and shift. Which company, price list, warehouse and accounts that
belongs to is read here, from the till's POS Profile, so the till never needs
the platform's document or field names.

The receiver (sync_batch_receiver) then does what it always did with these
documents: checks, marks, stock, lost-reply lookups and submitting.
"""

import frappe
from frappe import _
from frappe.utils import flt

SALE = "sale"
REFUND = "refund"
SHIFT_OPENING = "shift_opening"
CUSTOMER = "customer"

# The receiver's processor for each Shopreme kind.
RECEIVER_KIND = {
    SALE: "Sales Invoice",
    REFUND: "Sales Invoice Return",
    SHIFT_OPENING: "POS Opening Entry",
    CUSTOMER: "Customer",
}


def translate(kind, operations, till):
    """The receiver's kind and operations for a batch a till sent.

    Shopreme kinds are turned into documents; anything else is passed on as it
    came, for tills of an earlier version.
    """
    if kind not in RECEIVER_KIND:
        return kind, operations
    if kind == CUSTOMER:
        return RECEIVER_KIND[kind], operations
    if not till:
        frappe.throw(_("Only a linked till can send {0} records.").format(kind), frappe.PermissionError)
    profile = _profile(till)
    translated = []
    for operation in operations:
        operation = dict(operation)
        record = operation.get("payload") or {}
        operation["payload"] = _opening(record, profile) if kind == SHIFT_OPENING else _invoice(record, profile)
        if kind != SHIFT_OPENING:
            # Kept with the invoice (D10): the till's own log entry and its signature.
            operation["payload"]["custom_shopreme_operation_log_id"] = operation.get("operationLogId")
            operation["payload"]["custom_shopreme_till_signature"] = operation.get("signature")
        translated.append(operation)
    if kind == SALE and any(op["payload"].get("return_against") for op in translated):
        # A refund sent as a sale still goes in as a return.
        kind = REFUND
    return RECEIVER_KIND[kind], translated


def _profile(till):
    profile = frappe.db.get_value(
        "POS Profile", till.pos_profile,
        ["name", "company", "currency", "selling_price_list", "warehouse", "cost_center", "income_account"],
        as_dict=True,
    )
    if not profile:
        frappe.throw(_("This till's POS Profile {0} no longer exists.").format(till.pos_profile))
    return profile


def _invoice(sale, profile):
    """A POS Invoice, or its return, as the receiver expects it."""
    date, _sep, time = (sale.get("time") or "").partition(" ")
    tax = sale.get("tax") or {}
    totals = sale.get("totals") or {}
    # The till names a warehouse only when it moves a sale to the overflow one.
    warehouse = sale.get("warehouse") or profile.warehouse
    invoice = {
        "posting_date": date or None,
        "posting_time": time or None,
        "due_date": date or None,
        "company": profile.company,
        "currency": profile.currency,
        "selling_price_list": profile.selling_price_list,
        "pos_profile": profile.name,
        "set_warehouse": warehouse,
        "customer": sale.get("customer"),
        "user": sale.get("cashier"),
        "pos_opening_entry": sale.get("shift"),
        "return_against": sale.get("refund_of"),
        "custom_shopreme_offline_pos_session_id": sale.get("till_shift"),
        "custom_shopreme_offline_pos_transaction_id": sale.get("number"),
        "custom_shopreme_external_pos_source": "HeadlessPOS",
        "custom_shopreme_cashier": sale.get("cashier_name"),
        "remarks": sale.get("note"),
        "items": [
            {
                "item_code": line.get("item"),
                "item_name": line.get("name"),
                "qty": line.get("quantity"),
                "price_list_rate": line.get("list_price"),
                "discount_amount": line.get("discount"),
                "rate": line.get("price"),
                "amount": line.get("amount"),
                "uom": line.get("unit"),
                # A line sold in another unit than the stock unit says how many stock units one holds.
                "stock_uom": frappe.get_cached_value("Item", line.get("item"), "stock_uom") or line.get("unit"),
                "conversion_factor": flt(line.get("factor")) or 1,
                "warehouse": warehouse,
                "cost_center": profile.cost_center,
                "income_account": profile.income_account,
            }
            for line in sale.get("lines") or []
        ],
        "payments": [
            {
                "mode_of_payment": payment.get("mode"),
                "amount": payment.get("amount"),
                # The reference typed at the till: a cheque or transfer number, or a card's slip number.
                "reference_no": payment.get("reference"),
                "custom_shopreme_card_last4": payment.get("card_last4"),
            }
            for payment in sale.get("payments") or []
        ],
        "taxes_and_charges": tax.get("template"),
        "taxes": [
            {
                "charge_type": "On Net Total",
                "account_head": rate.get("account"),
                "description": rate.get("account"),
                "rate": rate.get("rate"),
                "included_in_print_rate": 1 if tax.get("included") else 0,
            }
            for rate in tax.get("rates") or []
        ],
        "total": totals.get("goods"),
        "net_total": totals.get("net"),
        "total_taxes_and_charges": totals.get("tax"),
        "grand_total": totals.get("grand"),
        "base_grand_total": totals.get("grand"),
        "paid_amount": totals.get("paid"),
        "outstanding_amount": 0,
    }
    if sale.get("sales_team"):
        invoice["sales_team"] = [
            {"sales_person": person.get("person"), "allocated_percentage": person.get("share")}
            for person in sale["sales_team"]
        ]
    return invoice


def _opening(shift, profile):
    """A POS Opening Entry, as the receiver expects it."""
    cashier = shift.get("cashier")
    return {
        "period_start_date": shift.get("started"),
        "company": profile.company,
        "pos_profile": profile.name,
        "user": cashier,
        "owner": cashier,
        "custom_shopreme_offline_session_id": shift.get("till_shift"),
        "balance_details": [
            {"mode_of_payment": cash.get("mode"), "opening_amount": cash.get("amount")}
            for cash in shift.get("float") or []
        ],
    }
