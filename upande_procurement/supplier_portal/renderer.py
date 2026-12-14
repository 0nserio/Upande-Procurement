"""Serve the supplier portal pages on ERPNext's own routes, for portal suppliers only.

ERPNext maps /rfq and /supplier-quotations (and their /<name> detail routes) to its standard
pages. When the portal is enabled and the visitor is a portal supplier, this renderer
(registered with the `page_renderer` hook) serves the app's pages instead.

Purchase orders and invoices are purchasing's internal business, so for portal suppliers
ERPNext's /purchase-orders and /purchase-invoices routes return "page not found", and those
entries are taken out of the portal menu. Anyone else, or any site with the portal switched
off, gets ERPNext's standard pages unchanged.

While the portal is enabled, the RFQ and quotation routes also handle everyone else who opens
a supplier's link (typically from an RFQ email), instead of ERPNext's bare "Not Permitted":

- signed-out visitors go to the login page and come back to the same page afterwards;
- desk users (purchasing checking a link) go to the same document in the desk;
- a portal supplier refused a page (another company's RFQ, a draft) is told why.
"""

from urllib.parse import urlencode

import frappe
from frappe import _
from frappe.utils import escape_html, get_url_to_form, get_url_to_list
from frappe.website.page_renderers.redirect_page import RedirectPage
from frappe.website.page_renderers.template_page import TemplatePage

CLOSED_PAGE = "supplier_portal/closed"


class PortalRefusal(frappe.PermissionError):
	"""Raised by a portal page to refuse a signed-in supplier with an explanation."""

	def __init__(self, title, message):
		super().__init__(message)
		self.title = title
		self.message = message


# (endpoint after ERPNext's website_route_rules, doctype in form_dict) -> app page.
# List endpoints are the doctype name itself; detail pages share ERPNext's "order" page.
PAGES = {
	("Request for Quotation", None): "supplier_portal/rfqs",
	("rfq", "Request for Quotation"): "supplier_portal/rfq",
	("Supplier Quotation", None): "supplier_portal/quotations",
	("order", "Supplier Quotation"): "supplier_portal/quotation",
	# Not part of the supplier portal: answered with "page not found".
	("Purchase Order", None): CLOSED_PAGE,
	("order", "Purchase Order"): CLOSED_PAGE,
	("Purchase Invoice", None): CLOSED_PAGE,
	("order", "Purchase Invoice"): CLOSED_PAGE,
}
# Portal menu entries hidden from portal suppliers.
HIDDEN_MENU_ROUTES = {"/purchase-orders", "/purchase-invoices", "/purchase-receipts"}
HIDDEN_MENU_DOCTYPES = {"Purchase Order", "Purchase Invoice", "Purchase Receipt"}
ENDPOINTS = {endpoint for endpoint, _doctype in PAGES}


def _page_for(path):
	if path not in ENDPOINTS:
		return None
	return PAGES.get((path, None)) or PAGES.get((path, frappe.form_dict.get("doctype")))


def _portal_enabled():
	from upande_procurement.supplier_portal.utils import enabled

	try:
		return enabled()
	except frappe.DoesNotExistError:
		# During install/migrate the settings doctype may not exist yet.
		return False


def portal_page_for(path):
	page = _page_for(path)
	if not page:
		return None
	from upande_procurement.supplier_portal.utils import is_portal_supplier

	if not (_portal_enabled() and is_portal_supplier()):
		return None
	return page


def login_redirect_for(path):
	"""The login URL for a signed-out visitor to an RFQ or quotation page, or None.

	The page's own URL, query string included (the RFQ email adds ?supplier=), goes in
	redirect-to so the login page sends the visitor straight back to it.
	"""
	if frappe.session.user != "Guest":
		return None
	page = _page_for(path)
	if not page or page == CLOSED_PAGE or not _portal_enabled():
		return None
	request = getattr(frappe.local, "request", None)
	if not request:
		return None
	target = request.path
	if request.query_string:
		target += "?" + request.query_string.decode()
	return "/login?" + urlencode({"redirect-to": target})


def desk_redirect_for(path):
	"""The desk URL of the same RFQ or quotation, for a desk user who opens a supplier link."""
	user = frappe.session.user
	if user == "Guest" or frappe.get_cached_value("User", user, "user_type") != "System User":
		return None
	page = _page_for(path)
	if not page or page == CLOSED_PAGE or not _portal_enabled():
		return None
	# List endpoints are the doctype itself; detail routes carry doctype and name.
	doctype = frappe.form_dict.get("doctype") or path
	if doctype not in ("Request for Quotation", "Supplier Quotation"):
		return None
	name = frappe.form_dict.get("name")
	if name and isinstance(name, str):
		return get_url_to_form(doctype, name)
	return get_url_to_list(doctype)


def render_refusal(refusal):
	"""Frappe's message page with the reason, and a way back to the supplier's own RFQs."""
	from frappe.website.serve import get_response

	frappe.respond_as_web_page(
		refusal.title,
		escape_html(refusal.message),
		http_status_code=403,
		indicator_color="orange",
		primary_action="/rfq",
		primary_label=_("Your requests for quotation"),
	)
	return get_response("message", http_status_code=403)


class SupplierPortalPage(TemplatePage):
	def __init__(self, path, http_status_code=None):
		self.redirect_to = login_redirect_for(path) or desk_redirect_for(path)
		self.portal_page = None if self.redirect_to else portal_page_for(path)
		super().__init__(self.portal_page or path, http_status_code)

	def can_render(self):
		if self.redirect_to:
			return True
		return bool(self.portal_page) and super().can_render()

	def render(self):
		if self.redirect_to:
			frappe.flags.redirect_location = self.redirect_to
			# 302, not Frappe's default 301: browsers cache a 301, and once signed in (or as a
			# supplier) the same URL must show the page.
			return RedirectPage(self.path, 302).render()
		frappe.flags.supplier_portal_page = self.portal_page
		try:
			return super().render()
		except PortalRefusal as refusal:
			return render_refusal(refusal)


def require_portal_route(page):
	"""Portal pages are only reachable through ERPNext's routes, never at their file path."""
	if frappe.flags.get("supplier_portal_page") != page:
		raise frappe.PageDoesNotExistError


def _portal_supplier_session():
	from upande_procurement.supplier_portal.utils import enabled, is_portal_supplier

	if frappe.session.user == "Guest":
		return False
	try:
		return enabled() and is_portal_supplier()
	except frappe.DoesNotExistError:
		return False


def hide_internal_menu_items(context):
	"""`update_website_context` hook: drop order/invoice entries from a portal supplier's menu."""
	items = context.get("sidebar_items")
	if not items or not _portal_supplier_session():
		return None
	kept = [
		item
		for item in items
		if (item.get("route") or "").rstrip("/") not in HIDDEN_MENU_ROUTES
		and item.get("reference_doctype") not in HIDDEN_MENU_DOCTYPES
	]
	return {"sidebar_items": kept} if len(kept) != len(items) else None
