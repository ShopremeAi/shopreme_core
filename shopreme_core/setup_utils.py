import frappe

def disable_standard_pos():
    """
    Removes standard roles from the 'Point Of Sale' page to hide it from Awesomebar 
    and UI, while keeping the Page and Doctypes intact for API use.
    """
    page_name = "point-of-sale"
    
    # We look for Custom Roles assigned to this page
    # If they don't exist, we create a restrictive entry.
    # If they do exist, we overwrite them.
    
    # Remove all existing role assignments for this page
    frappe.db.delete("Custom Role", {"ref_doctype": "Page", "doc_name": page_name})
    
    # Add only 'Administrator' or 'System Manager' to the page
    # This hides it from Sales Users/Accounts Users globally.
    new_role = frappe.get_doc({
        "doctype": "Custom Role",
        "ref_doctype": "Page",
        "doc_name": page_name,
        "roles": [
            {"role": "Administrator"}
        ]
    })
    new_role.insert(ignore_permissions=True)
    
    frappe.db.commit()
    frappe.clear_cache()