"""
POS Overrides

Overrides for ERPNext POS page methods to support Shopreme integration.
"""

import frappe


@frappe.whitelist()
def search_items(search_term, price_list=None, warehouse=None, limit=20, page=0):
    """
    Override the standard POS item search to include real-time Bin stock
    availability from the Bin table instead of cached stock.
    """
    from erpnext.selling.page.point_of_sale.point_of_sale import search_items as original_search
    
    results = original_search(search_term, price_list, warehouse, limit, page)
    
    if warehouse and isinstance(results, list):
        for item in results:
            item_code = item.get("item_code")
            if item_code:
                bin_data = frappe.db.get_value(
                    "Bin",
                    {"item_code": item_code, "warehouse": warehouse},
                    ["actual_qty", "reserved_qty", "projected_qty"],
                    as_dict=True
                )
                
                if bin_data:
                    item["actual_qty"] = bin_data.actual_qty or 0
                    item["reserved_qty"] = bin_data.reserved_qty or 0
                    item["projected_qty"] = bin_data.projected_qty or 0
                    item["available_qty"] = (bin_data.actual_qty or 0) - (bin_data.reserved_qty or 0)
                else:
                    item["actual_qty"] = 0
                    item["reserved_qty"] = 0
                    item["projected_qty"] = 0
                    item["available_qty"] = 0
    
    return results
