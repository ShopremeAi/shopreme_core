app_name = "shopreme_core"
app_title = "Shopreme Core App"
app_publisher = "Shopeme, Inc."
app_description = "Holds all customizations required in frappe for Shopreme apps, including server scripts, fixtures ...etc."
app_email = "hello@shopreme.ai"
app_license = "agpl-3.0"

# Apps
# ------------------

required_apps = ["erpnext"]

# Each item in the list will be shown as an app in the apps page
# add_to_apps_screen = [
# 	{
# 		"name": "shopreme_core",
# 		"logo": "/assets/shopreme_core/logo.png",
# 		"title": "Shopreme Core App",
# 		"route": "/shopreme_core",
# 		"has_permission": "shopreme_core.api.permission.has_app_permission"
# 	}
# ]

# Includes in <head>
# ------------------

# include js, css files in header of desk.html
# app_include_css = "/assets/shopreme_core/css/shopreme_core.css"
# app_include_js = "/assets/shopreme_core/js/shopreme_core.js"

# include js, css files in header of web template
# web_include_css = "/assets/shopreme_core/css/shopreme_core.css"
# web_include_js = "/assets/shopreme_core/js/shopreme_core.js"

# include custom scss in every website theme (without file extension ".scss")
# website_theme_scss = "shopreme_core/public/scss/website"

# include js, css files in header of web form
# webform_include_js = {"doctype": "public/js/doctype.js"}
# webform_include_css = {"doctype": "public/css/doctype.css"}

# include js in page
# page_js = {"page" : "public/js/file.js"}

# include js in doctype views
# doctype_js = {"doctype" : "public/js/doctype.js"}
# Release Till on POS Profile.
doctype_js = {"POS Profile": "public/js/pos_profile.js"}
# doctype_list_js = {"doctype" : "public/js/doctype_list.js"}
# doctype_tree_js = {"doctype" : "public/js/doctype_tree.js"}
# doctype_calendar_js = {"doctype" : "public/js/doctype_calendar.js"}

# Svg Icons
# ------------------
# include app icons in desk
# app_include_icons = "shopreme_core/public/icons.svg"

# Home Pages
# ----------

# application home page (will override Website Settings)
# home_page = "login"

# website user home page (by Role)
# role_home_page = {
# 	"Role": "home_page"
# }

# Generators
# ----------

# automatically create page for each record of this doctype
# website_generators = ["Web Page"]

# Jinja
# ----------

# add methods and filters to jinja environment
# jinja = {
# 	"methods": "shopreme_core.utils.jinja_methods",
# 	"filters": "shopreme_core.utils.jinja_filters"
# }

# Installation
# ------------

# before_install = "shopreme_core.install.before_install"
# after_install = "shopreme_core.install.after_install"

# Uninstallation
# ------------

# before_uninstall = "shopreme_core.uninstall.before_uninstall"
# after_uninstall = "shopreme_core.uninstall.after_uninstall"

# Integration Setup
# ------------------
# To set up dependencies/integrations with other apps
# Name of the app being installed is passed as an argument

# before_app_install = "shopreme_core.utils.before_app_install"
# after_app_install = "shopreme_core.utils.after_app_install"

# Integration Cleanup
# -------------------
# To clean up dependencies/integrations with other apps
# Name of the app being uninstalled is passed as an argument

# before_app_uninstall = "shopreme_core.utils.before_app_uninstall"
# after_app_uninstall = "shopreme_core.utils.after_app_uninstall"

# Desk Notifications
# ------------------
# See frappe.core.notifications.get_notification_config

# notification_config = "shopreme_core.notifications.get_notification_config"

# Permissions
# -----------
# Permissions evaluated in scripted ways

# permission_query_conditions = {
# 	"Event": "frappe.desk.doctype.event.event.get_permission_query_conditions",
# }
#
# has_permission = {
# 	"Event": "frappe.desk.doctype.event.event.has_permission",
# }

# DocType Class
# ---------------
# Override standard doctype classes

# override_doctype_class = {
# 	"ToDo": "custom_app.overrides.CustomToDo"
# }

# Document Events
# ---------------
# Hook on document methods and events

# doc_events = {
# 	"*": {
# 		"on_update": "method",
# 		"on_cancel": "method",
# 		"on_trash": "method"
# 	}
# }

override_doctype_class = {
    "POS Invoice": "shopreme_core.till_pos_invoice.TillPOSInvoice",
    "POS Opening Entry": "shopreme_core.till_pos_opening_entry.TillPOSOpeningEntry",
}

# Till access: a till key may only call shopreme_core.till_api (see till_access.py).
auth_hooks = [
    "shopreme_core.till_access.guard_till_session",
]

doc_events = {
    "*": {
        # Records a till sends belong to the cashier who made them, and carry the till.
        "before_insert": "shopreme_core.till_access.set_owner_and_marks",
        # ...and every later change to them, also at closing, shows the cashier.
        "before_validate": "shopreme_core.till_access.show_cashier_as_editor",
        "before_change": "shopreme_core.till_access.show_cashier_as_editor",
        # Saving a submitted record (as the closing does) skips before_validate.
        "before_update_after_submit": "shopreme_core.till_access.show_cashier_as_editor",
        "before_cancel": "shopreme_core.till_access.show_cashier_as_editor",
    },
    "Sales Invoice": {
        # Invoices made when a till's shift closes, also in a background job.
        "before_validate": "shopreme_core.till_access.consolidated_invoice_from_tills",
        "on_submit": "shopreme_core.till_access.consolidated_invoice_done",
    },
    "User": {
        # The till technical account cannot be disabled, deleted, renamed or widened.
        "before_validate": "shopreme_core.till_account_guard.keep_till_account",
        "on_trash": "shopreme_core.till_account_guard.refuse_delete",
        "before_rename": "shopreme_core.till_account_guard.refuse_rename",
    },
    "Mode of Payment": {
        # A mode asks for a reference or is a card, never both.
        "validate": "shopreme_core.payment_modes.validate",
    },
    "POS Invoice": {
        "before_insert": "shopreme_core.pos_invoice_hooks.before_insert",
        "before_submit": "shopreme_core.pos_invoice_hooks.before_submit",
    },
    "Product Bundle": {
        # Tills download a bundle's items with its item: a change marks the item changed (B88).
        "on_update": "shopreme_core.bundles.touch_item",
        "on_trash": "shopreme_core.bundles.touch_item",
    },
}

# Scheduled Tasks
# ---------------

# scheduler_events = {
# 	"all": [
# 		"shopreme_core.tasks.all"
# 	],
# 	"daily": [
# 		"shopreme_core.tasks.daily"
# 	],
# 	"hourly": [
# 		"shopreme_core.tasks.hourly"
# 	],
# 	"weekly": [
# 		"shopreme_core.tasks.weekly"
# 	],
# 	"monthly": [
# 		"shopreme_core.tasks.monthly"
# 	],
# }

scheduler_events = {
    "daily": [
        "shopreme_core.sync_cleanup.cleanup_old_sync_records"
    ]
}

# Testing
# -------

# before_tests = "shopreme_core.install.before_tests"

# Overriding Methods
# ------------------------------
#
# override_whitelisted_methods = {
# 	"frappe.desk.doctype.event.event.get_events": "shopreme_core.event.get_events"
# }

override_whitelisted_methods = {
    "erpnext.selling.page.point_of_sale.point_of_sale.search_items": 
        "shopreme_core.pos_overrides.search_items",
}
#
# each overriding function accepts a `data` argument;
# generated from the base implementation of the doctype dashboard,
# along with any modifications made in other Frappe apps
# override_doctype_dashboards = {
# 	"Task": "shopreme_core.task.get_dashboard_data"
# }

# exempt linked doctypes from being automatically cancelled
#
# auto_cancel_exempted_doctypes = ["Auto Repeat"]

# Ignore links to specified DocTypes when deleting documents
# -----------------------------------------------------------

# ignore_links_on_delete = ["Communication", "ToDo"]

# Request Events
# ----------------
# before_request = ["shopreme_core.utils.before_request"]
# after_request = ["shopreme_core.utils.after_request"]

# Job Events
# ----------
# before_job = ["shopreme_core.utils.before_job"]
# after_job = ["shopreme_core.utils.after_job"]

# User Data Protection
# --------------------

# user_data_fields = [
# 	{
# 		"doctype": "{doctype_1}",
# 		"filter_by": "{filter_by}",
# 		"redact_fields": ["{field_1}", "{field_2}"],
# 		"partial": 1,
# 	},
# 	{
# 		"doctype": "{doctype_2}",
# 		"filter_by": "{filter_by}",
# 		"partial": 1,
# 	},
# 	{
# 		"doctype": "{doctype_3}",
# 		"strict": False,
# 	},
# 	{
# 		"doctype": "{doctype_4}"
# 	}
# ]

# Authentication and authorization
# --------------------------------

# auth_hooks = [
# 	"shopreme_core.auth.validate"
# ]

# Automatically update python controller files with type annotations for this app.
# export_python_type_annotations = True

# default_log_clearing_doctypes = {
# 	"Logging DocType Name": 30  # days to retain logs
# }

#fixtures = [
#    {
#        "dt": "Custom Field",
#        "filters": [
#            ["fieldname", "like", "custom_shopreme%"]
#       ]
#    }
#]

# NOTE: Frappe v15 has no `custom_fields` hook, so a top-level `custom_fields`
# dict here is silently ignored. The User POS fields are created by
# shopreme_core.setup_utils.create_pos_user_fields (see after_install / after_migrate).

fixtures = [
    {
        "dt": "Custom HTML Block",
        "filters": [
            [
                "name", "in", [
                    "GetStartPageBlock",
                    "CustomizePageBlock",
                    "IntegrationsPageBlock",
                    "SettingsPageBlock"
                ]
            ]
        ]
    },
    # Batch sync custom fields — auto-applied on bench migrate
    {
        "dt": "Custom Field",
        "filters": [
            ["fieldname", "like", "custom_shopreme%"]
        ]
    },
]


# Runs once when the app is installed
after_install = [
    "shopreme_core.setup_utils.create_pos_user_fields",
    "shopreme_core.setup_utils.disable_standard_pos",
    "shopreme_core.setup_utils.create_till_access",
]

# Runs every time 'bench migrate' is executed (Highly Recommended)
after_migrate = [
    "shopreme_core.setup_utils.create_pos_user_fields",
    "shopreme_core.setup_utils.disable_standard_pos",
    "shopreme_core.setup_utils.create_till_access",
]