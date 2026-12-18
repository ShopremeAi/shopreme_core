"""Two options on a Mode of Payment, for the tills: ask for a reference number,
or ask for the card's details. A mode is one or the other, never both."""

import frappe
from frappe import _

ASK_REFERENCE = "custom_shopreme_ask_reference"
IS_CARD = "custom_shopreme_is_card"


def validate(doc, method=None):
    """Mode of Payment, validate: both options cannot be ticked."""
    if doc.get(ASK_REFERENCE) and doc.get(IS_CARD):
        frappe.throw(
            _("A payment mode either asks for a reference number or is a card, not both. Untick one of '{0}' and '{1}'.").format(
                _("Add Reference to This Type?"), _("Is Card?")),
            title=_("Choose one"),
        )
