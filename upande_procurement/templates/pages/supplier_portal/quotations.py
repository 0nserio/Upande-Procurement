import frappe
from frappe import _
from frappe.utils import cint, fmt_money, formatdate

from upande_procurement.supplier_portal.renderer import require_portal_route
from upande_procurement.supplier_portal.utils import RESPONSE_DOCTYPE, page_start, portal_suppliers

sitemap = 0
no_cache = 1
PAGE_LENGTH = 20


def get_context(context):
	require_portal_route("supplier_portal/quotations")
	start = page_start(frappe.form_dict.get("start"))
	suppliers = portal_suppliers()
	rows = []
	if suppliers:
		portal_drafts = frappe.get_all(
			RESPONSE_DOCTYPE,
			filters={"supplier": ["in", suppliers], "supplier_quotation": ["is", "set"]},
			pluck="supplier_quotation",
		)
		rows = frappe.get_all(
			"Supplier Quotation",
			filters={"supplier": ["in", suppliers], "docstatus": ["<", 2]},
			# Drafts only when they came from a portal submission, not purchasing's own drafts.
			or_filters=[["docstatus", "=", 1], ["name", "in", portal_drafts or [""]]],
			fields=["name", "transaction_date", "grand_total", "currency"],
			order_by="creation desc, name desc",
			start=start,
			page_length=PAGE_LENGTH + 1,
			ignore_permissions=True,
		)
	context.has_more = len(rows) > PAGE_LENGTH
	rows = rows[:PAGE_LENGTH]
	items = {}
	if rows:
		for item in frappe.get_all(
			"Supplier Quotation Item",
			filters={"parent": ["in", [row.name for row in rows]], "parenttype": "Supplier Quotation"},
			fields=["parent", "item_name"],
			order_by="parent, idx",
			ignore_permissions=True,
		):
			items.setdefault(item.parent, []).append(item.item_name)
	for row in rows:
		names = [name for name in items.get(row.name, []) if name]
		row.items_preview = ", ".join(names[:3]) + (f" +{len(names) - 3}" if len(names) > 3 else "")
		row.date_label = formatdate(row.transaction_date)
		row.total_label = fmt_money(row.grand_total, currency=row.currency)
	context.rows = rows
	context.start = start
	context.page_length = PAGE_LENGTH
	context.title = _("Your quotations")
	context.show_sidebar = True
	context.no_cache = 1
