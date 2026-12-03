"""The supplier's quotations: which ones they may see, and what their quotation PDF shows.

Purchase orders and invoices are deliberately not part of the portal: what happens after a
quotation is purchasing's internal business.
"""

import frappe
from frappe import _
from frappe.utils import flt, fmt_money

from upande_procurement.supplier_portal.utils import RESPONSE_DOCTYPE, portal_suppliers


def portal_quotation_names(names):
	"""Of these Supplier Quotations, the ones created by a portal submission."""
	if not names:
		return set()
	return set(
		frappe.get_all(
			RESPONSE_DOCTYPE, filters={"supplier_quotation": ["in", list(names)]}, pluck="supplier_quotation"
		)
	)


def quotation_visible(name, docstatus):
	"""Submitted and cancelled quotations show; drafts only when the supplier sent them through the portal.

	Purchasing's own draft quotations (typed in for a supplier) are work in progress and stay hidden.
	"""
	return docstatus in (1, 2) or (docstatus == 0 and bool(portal_quotation_names([name])))


def get_visible_quotation(name):
	if not isinstance(name, str) or not frappe.db.exists("Supplier Quotation", name):
		raise frappe.PageDoesNotExistError
	doc = frappe.get_doc("Supplier Quotation", name)
	if doc.supplier not in portal_suppliers() or not quotation_visible(doc.name, doc.docstatus):
		frappe.throw(_("Not Permitted"), frappe.PermissionError)
	return doc


def tax_rows(doc):
	"""Taxes as the supplier sees them: only lines that change the total, deductions negative."""
	rows = []
	for tax in doc.get("taxes") or []:
		if tax.get("category") == "Valuation":
			continue
		amount = flt(tax.get("tax_amount_after_discount_amount") or tax.get("tax_amount"))
		if not amount:
			continue
		if tax.get("add_deduct_tax") == "Deduct":
			amount = -amount
		rows.append((tax.description or _("Tax"), fmt_money(amount, currency=doc.currency), False))
	return rows


def item_rows(doc):
	return [
		frappe._dict(
			number=row.idx,
			name=row.item_name or row.item_code,
			code=row.item_code,
			description=row.description,
			qty=row.get_formatted("qty"),
			uom=row.uom,
			rate=row.get_formatted("rate", doc),
			amount=row.get_formatted("amount", doc),
		)
		for row in doc.items
	]


def total_rows(doc):
	company_currency = frappe.get_cached_value("Company", doc.company, "default_currency")
	totals = [(_("Net total"), doc.get_formatted("net_total"), False)]
	totals += tax_rows(doc)
	if flt(doc.get("discount_amount")):
		totals.append((_("Discount"), "-" + doc.get_formatted("discount_amount"), False))
	totals.append((_("Grand total"), doc.get_formatted("grand_total"), True))
	if doc.currency != company_currency and doc.docstatus == 1:
		totals.append(
			(_("Equivalent ({0})").format(company_currency), doc.get_formatted("base_grand_total"), False)
		)
	return totals


def quotation_context(context, doc):
	"""What the supplier's quotation PDF shows: their own reference, items, and totals."""
	context.doc = doc
	context.kind_label = _("Quotation")
	context.date_label = doc.get_formatted("transaction_date")
	context.supplier_display_name = doc.supplier_name or doc.supplier
	context.fields = [
		(_("Your quotation no."), doc.quotation_number or "—"),
		(_("Date"), doc.get_formatted("transaction_date")),
		(_("Valid until"), doc.get_formatted("valid_till") if doc.valid_till else "—"),
		(_("Currency"), doc.currency),
	]
	context.items = item_rows(doc)
	context.totals = total_rows(doc)
	context.terms = None
