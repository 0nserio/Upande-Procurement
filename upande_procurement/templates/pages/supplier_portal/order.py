import frappe

from upande_procurement.supplier_portal.documents import document_context
from upande_procurement.supplier_portal.renderer import require_portal_route

sitemap = 0
no_cache = 1


def get_context(context):
	require_portal_route("supplier_portal/order")
	document_context(context, "Purchase Order", frappe.form_dict.get("name"))
