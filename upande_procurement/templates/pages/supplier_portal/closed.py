import frappe

from upande_procurement.supplier_portal.renderer import require_portal_route

sitemap = 0
no_cache = 1


def get_context(context):
	"""Purchase orders and invoices are not part of the supplier portal."""
	require_portal_route("supplier_portal/closed")
	raise frappe.PageDoesNotExistError
