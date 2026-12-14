app_name = "upande_procurement"
app_title = "Upande Procurement"
app_publisher = "Upande"
app_description = "Supplier quotation portal for ERPNext: suppliers answer RFQs online and submissions become Supplier Quotations."
app_email = "122831681+0nserio@users.noreply.github.com"
app_license = "mit"

required_apps = ["erpnext"]

# Login landing: portal suppliers get this app as their default, which routes to /portal.
add_to_apps_screen = [
	{
		"name": "upande_procurement",
		"logo": "/assets/upande_procurement/images/supplier-portal.svg",
		"title": "Supplier Portal",
		"route": "/portal",
		"has_permission": "upande_procurement.supplier_portal.access.has_app_permission",
	}
]

# Serves the portal on ERPNext's /rfq and /supplier-quotations routes for portal suppliers.
page_renderer = ["upande_procurement.supplier_portal.renderer.SupplierPortalPage"]

# Portal suppliers must use Save/Submit, not ERPNext's one-click "Make Quotation".
override_whitelisted_methods = {
	"erpnext.buying.doctype.request_for_quotation.request_for_quotation.create_supplier_quotation": "upande_procurement.supplier_portal.quotation.native_create_supplier_quotation",
	# ERPNext's web list API would show portal suppliers internal statuses and payment fields.
	"frappe.www.list.get_list_data": "upande_procurement.supplier_portal.access.get_list_data",
}

# "View > Compare Quotations and Order" on submitted RFQs.
doctype_js = {"Request for Quotation": "public/js/request_for_quotation.js"}

# Takes Purchase Orders / Purchase Invoices out of a portal supplier's menu.
update_website_context = ["upande_procurement.supplier_portal.renderer.hide_internal_menu_items"]

# Closes /printview and download_pdf (any print format), and ERPNext's order and invoice pages,
# to portal suppliers; they only get their quotation PDF from the portal.
has_website_permission = {
	doctype: "upande_procurement.supplier_portal.printing.generic_print_allowed"
	for doctype in ("Purchase Order", "Purchase Invoice", "Supplier Quotation")
}

# The RFQ email carries the new supplier's set-password link (see supplier_portal/onboarding.py).
override_doctype_class = {
	"Request for Quotation": "upande_procurement.supplier_portal.onboarding.RequestforQuotation",
}

doc_events = {
	"Supplier": {
		"on_update": "upande_procurement.supplier_portal.access.sync_supplier",
	},
	"User": {
		"before_insert": "upande_procurement.supplier_portal.onboarding.skip_welcome_email",
	},
	"Supplier Quotation": {
		"on_cancel": "upande_procurement.supplier_portal.quotation.on_quotation_cancel",
		"on_trash": "upande_procurement.supplier_portal.quotation.on_quotation_trash",
	},
}

after_install = "upande_procurement.install.after_install"
after_migrate = "upande_procurement.install.after_migrate"
before_uninstall = "upande_procurement.install.before_uninstall"
