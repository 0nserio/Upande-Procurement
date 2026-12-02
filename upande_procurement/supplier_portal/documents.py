"""Supplier views of their Purchase Orders and Purchase Invoices, styled like the quotation pages."""

from urllib.parse import quote

import frappe
from frappe import _
from frappe.utils import cint, flt, fmt_money, formatdate

from upande_procurement.supplier_portal.links import document_chain
from upande_procurement.supplier_portal.printing import pdf_url
from upande_procurement.supplier_portal.utils import RESPONSE_DOCTYPE, page_start, portal_suppliers

PAGE_LENGTH = 20

# ERPNext status -> (badge colour key from rfq_status.css, wording a supplier understands).
# A status that is not listed here shows no badge at all, so new or custom states never leak.
STATUS = {
	"Purchase Order": {
		"To Receive and Bill": ("opened", "Awaiting delivery"),
		"To Receive": ("opened", "Awaiting delivery"),
		# Advance payment is the buyer's business; to the supplier the order is simply open.
		"To Pay": ("opened", "Awaiting delivery"),
		"To Bill": ("draft", "Delivered · invoice pending"),
		"Delivered": ("submitted", "Delivered"),
		"Completed": ("submitted", "Completed"),
		"On Hold": ("expired", "On hold"),
		"Closed": ("closed", "Closed"),
		"Cancelled": ("closed", "Cancelled"),
	},
	# Payment state (Paid, Unpaid, Overdue...) is internal to accounts and is not shown.
	"Purchase Invoice": {
		"Return": ("closed", "Return"),
		"Debit Note Issued": ("closed", "Debit note issued"),
		"Cancelled": ("closed", "Cancelled"),
	},
}

ROUTES = {"Purchase Order": "purchase-orders", "Purchase Invoice": "purchase-invoices"}


def badge(doctype, status, docstatus=1):
	if docstatus == 2:
		status = "Cancelled"
	if status not in STATUS[doctype]:
		return None, ""
	state, label = STATUS[doctype][status]
	return state, _(label)


def document_url(doctype, name):
	return f"/{ROUTES[doctype]}/{quote(name, safe='')}"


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


def item_rows(doc, delivered=False):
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
			note=_("Delivered {0}").format(row.get_formatted("received_qty"))
			if delivered and flt(row.get("received_qty"))
			else "",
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


def _previews(doctype, names):
	items = {}
	if names:
		for row in frappe.get_all(
			doctype + " Item",
			filters={"parent": ["in", names], "parenttype": doctype},
			fields=["parent", "item_name"],
			order_by="parent, idx",
			ignore_permissions=True,
		):
			items.setdefault(row.parent, []).append(row.item_name)
	result = {}
	for name in names:
		labels = [label for label in items.get(name, []) if label]
		result[name] = ", ".join(labels[:3]) + (f" +{len(labels) - 3}" if len(labels) > 3 else "")
	return result


def list_rows(doctype, start=0):
	"""Submitted documents for the signed-in supplier, newest first, shaped for document_row.html."""
	suppliers = portal_suppliers()
	if not suppliers:
		return [], False
	start = page_start(start)
	date_field = "transaction_date" if doctype == "Purchase Order" else "posting_date"
	fields = ["name", "supplier", "status", "docstatus", "currency", "grand_total", date_field]
	if doctype == "Purchase Order":
		fields += ["schedule_date", "per_received", "per_billed"]
	else:
		fields += ["due_date", "bill_no"]
	rows = frappe.get_all(
		doctype,
		filters={"supplier": ["in", suppliers], "docstatus": 1},
		fields=fields,
		order_by=f"{date_field} desc, creation desc",
		start=start,
		page_length=PAGE_LENGTH + 1,
		ignore_permissions=True,
	)
	has_more = len(rows) > PAGE_LENGTH
	rows = rows[:PAGE_LENGTH]
	previews = _previews(doctype, [row.name for row in rows])
	result = []
	for row in rows:
		state, label = badge(doctype, row.status, row.docstatus)
		if doctype == "Purchase Order":
			subline = _("Ordered {0}").format(formatdate(row.transaction_date))
			dates = [(_("Deliver by"), formatdate(row.schedule_date) if row.schedule_date else "—")]
			extra = _("Delivered {0}% · Invoiced {1}%").format(
				cint(flt(row.per_received)), cint(flt(row.per_billed))
			)
		else:
			subline = (
				_("Your invoice {0}").format(row.bill_no) if row.bill_no else formatdate(row.posting_date)
			)
			dates = [
				(_("Invoice date"), formatdate(row.posting_date)),
				(_("Due"), formatdate(row.due_date) if row.due_date else "—"),
			]
			extra = ""
		result.append(
			frappe._dict(
				name=row.name,
				url=document_url(doctype, row.name),
				preview=previews.get(row.name, ""),
				subline=subline,
				total=fmt_money(row.grand_total, currency=row.currency),
				dates=dates,
				badge_state=state,
				badge_label=label,
				extra=extra,
			)
		)
	return result, has_more


def get_document(doctype, name):
	"""The supplier's own submitted (or cancelled) document, or Not Permitted."""
	if not isinstance(name, str) or not frappe.db.exists(doctype, name):
		raise frappe.PageDoesNotExistError
	doc = frappe.get_doc(doctype, name)
	if doc.supplier not in portal_suppliers() or doc.docstatus not in (1, 2):
		frappe.throw(_("Not Permitted"), frappe.PermissionError)
	return doc


def document_context(context, doctype, name):
	doc = get_document(doctype, name)
	state, label = badge(doctype, doc.status, doc.docstatus)
	context.doc = doc
	context.badge_state, context.badge_label = state, label
	context.pdf_url = pdf_url(doctype, doc.name)
	context.list_route = "/" + ROUTES[doctype]
	if doctype == "Purchase Order":
		context.kind_label = _("Purchase order")
		context.list_label = _("All orders")
		context.date_label = doc.get_formatted("transaction_date")
		context.fields = [
			(_("Order date"), doc.get_formatted("transaction_date")),
			(_("Deliver by"), doc.get_formatted("schedule_date") if doc.schedule_date else "—"),
			(_("Currency"), doc.currency),
		]
		context.progress = [
			(_("Delivered"), cint(flt(doc.per_received))),
			(_("Invoiced"), cint(flt(doc.per_billed))),
		]
		context.terms = doc.terms
	else:
		context.kind_label = _("Debit note") if doc.is_return else _("Purchase invoice")
		context.list_label = _("All invoices")
		context.date_label = doc.get_formatted("posting_date")
		context.fields = [
			(_("Your invoice no."), doc.bill_no or "—"),
			(
				_("Invoice date"),
				doc.get_formatted("bill_date") if doc.bill_date else doc.get_formatted("posting_date"),
			),
			(_("Due date"), doc.get_formatted("due_date") if doc.due_date else "—"),
		]
		context.progress = []
		context.terms = None
	context.linked_documents = document_chain(doctype, doc.name, doc.supplier)
	context.items = item_rows(doc, delivered=doctype == "Purchase Order")
	context.totals = total_rows(doc)
	context.title = doc.name
	context.show_sidebar = True
	context.no_cache = 1
	context.supplier_display_name = doc.supplier_name or doc.supplier
