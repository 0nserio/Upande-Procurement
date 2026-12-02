import frappe
from frappe import _
from frappe.utils import cint

from upande_procurement.supplier_portal.renderer import require_portal_route
from upande_procurement.supplier_portal.status import closing_time, get_rfq_rows
from upande_procurement.supplier_portal.utils import page_start

sitemap = 0
no_cache = 1
PAGE_LENGTH = 20


def get_context(context):
	require_portal_route("supplier_portal/rfqs")
	start = page_start(frappe.form_dict.get("start"))
	search = (frappe.form_dict.get("q") or "").strip()[:200]
	context.rows, context.has_more = get_rfq_rows(search, start, PAGE_LENGTH)
	context.search = search
	context.start = start
	context.page_length = PAGE_LENGTH
	context.title = _("Your RFQs")
	context.show_sidebar = True
	context.no_cache = 1
	close = closing_time()
	context.closing_label = "23:59" if close.hour == 23 and close.minute == 59 else close.strftime("%H:%M")
