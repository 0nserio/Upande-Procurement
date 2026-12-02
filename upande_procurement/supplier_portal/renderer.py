"""Serve the supplier portal pages on ERPNext's own routes, for portal suppliers only.

ERPNext maps /rfq, /rfq/<name>, /supplier-quotations and /supplier-quotations/<name> to its
standard pages. When the portal is enabled and the visitor is a portal supplier, this
renderer (registered with the `page_renderer` hook) serves the app's pages instead. Anyone
else, or any site with the portal switched off, gets ERPNext's standard pages unchanged.
"""

import frappe
from frappe.website.page_renderers.template_page import TemplatePage

# endpoint (after ERPNext's website_route_rules) -> (doctype in form_dict or None, app page)
PAGES = {
	"Request for Quotation": (None, "supplier_portal/rfqs"),
	"rfq": ("Request for Quotation", "supplier_portal/rfq"),
	"Supplier Quotation": (None, "supplier_portal/quotations"),
	"order": ("Supplier Quotation", "supplier_portal/quotation"),
}


def portal_page_for(path):
	match = PAGES.get(path)
	if not match:
		return None
	doctype, page = match
	if doctype and frappe.form_dict.get("doctype") != doctype:
		return None
	from upande_procurement.supplier_portal.utils import enabled, is_portal_supplier

	try:
		if not (enabled() and is_portal_supplier()):
			return None
	except frappe.DoesNotExistError:
		# During install/migrate the settings doctype may not exist yet.
		return None
	return page


class SupplierPortalPage(TemplatePage):
	def __init__(self, path, http_status_code=None):
		self.portal_page = portal_page_for(path)
		super().__init__(self.portal_page or path, http_status_code)

	def can_render(self):
		return bool(self.portal_page) and super().can_render()

	def render(self):
		frappe.flags.supplier_portal_page = self.portal_page
		return super().render()


def require_portal_route(page):
	"""Portal pages are only reachable through ERPNext's routes, never at their file path."""
	if frappe.flags.get("supplier_portal_page") != page:
		raise frappe.PageDoesNotExistError
