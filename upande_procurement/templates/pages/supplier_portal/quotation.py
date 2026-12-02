import frappe
from frappe import _

from upande_procurement.supplier_portal.renderer import require_portal_route
from upande_procurement.supplier_portal.utils import portal_suppliers

sitemap = 0
no_cache = 1


def get_context(context):
	require_portal_route("supplier_portal/quotation")
	name = frappe.form_dict.get("name")
	if not isinstance(name, str) or not frappe.db.exists("Supplier Quotation", name):
		raise frappe.PageDoesNotExistError
	doc = frappe.get_doc("Supplier Quotation", name)
	if doc.supplier not in portal_suppliers():
		frappe.throw(_("Not Permitted"), frappe.PermissionError)
	context.doc = doc
	context.supplier_quote_company_currency = frappe.get_cached_value(
		"Company", doc.company, "default_currency"
	)
	context.supplier_quote_rfqs = sorted(
		{row.request_for_quotation for row in doc.items if row.request_for_quotation}
	)
	context.title = doc.name
	context.show_sidebar = True
	context.no_cache = 1
