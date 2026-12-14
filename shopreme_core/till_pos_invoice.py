from erpnext.accounts.doctype.pos_invoice.pos_invoice import POSInvoice


class TillPOSInvoice(POSInvoice):
    """POS Invoice that keeps the exact amount a customer paid at a Shopreme till."""

    def is_rounded_total_disabled(self):
        # POS Invoice has no setting of its own and ignores the one on the POS
        # Profile. A rounded-up total would be refused as a partial payment.
        if self.get("custom_shopreme_offline_pos_transaction_id"):
            return True
        return super().is_rounded_total_disabled()
