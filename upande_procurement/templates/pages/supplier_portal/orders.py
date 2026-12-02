import frappe
from frappe import _
from frappe.utils import cint

from upande_procurement.supplier_portal.documents import PAGE_LENGTH, ROUTES, list_rows
from upande_procurement.supplier_portal.renderer import require_portal_route
from upande_procurement.supplier_portal.utils import page_start

sitemap = 0
no_cache = 1
DOCTYPE = "Purchase Order"


def get_context(context):
	require_portal_route("supplier_portal/orders")
	context.start = page_start(frappe.form_dict.get("start"))
	context.rows, context.has_more = list_rows(DOCTYPE, context.start)
	context.page_length = PAGE_LENGTH
	context.list_route = "/" + ROUTES[DOCTYPE]
	context.title = _("Your purchase orders")
	context.empty_message = _("You have no purchase orders yet.")
	context.show_sidebar = True
	context.no_cache = 1
