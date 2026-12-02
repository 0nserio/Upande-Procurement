"""The chain of documents a supplier sees: RFQ → Quotation → Purchase order → Invoice.

Starting from the open document, follow the item-level links up and down (RFQ ↔ Supplier Quotation ↔
Purchase Order ↔ Purchase Receipt / Purchase Invoice) and keep only documents that belong to the same
supplier. Purchase Receipts are followed so an invoice made from a receipt still links to its order,
but they are never shown: suppliers only see RFQs, quotations, orders and invoices.
"""

from urllib.parse import quote, urlencode

import frappe
from frappe import _
from frappe.utils import formatdate

RFQ, SQ, PO, PR, PI = (
	"Request for Quotation",
	"Supplier Quotation",
	"Purchase Order",
	"Purchase Receipt",
	"Purchase Invoice",
)
FOLLOWED = [RFQ, SQ, PO, PR, PI]
STAGES = [(RFQ, "RFQ"), (SQ, "Quotation"), (PO, "Purchase order"), (PI, "Invoice")]

# (doctype holding the item table, item table, link field on the item, doctype it points to)
LINKS = [
	(SQ, "Supplier Quotation Item", "request_for_quotation", RFQ),
	(PO, "Purchase Order Item", "supplier_quotation", SQ),
	(PR, "Purchase Receipt Item", "purchase_order", PO),
	(PI, "Purchase Invoice Item", "purchase_order", PO),
	(PI, "Purchase Invoice Item", "purchase_receipt", PR),
]

# Draft quotations are the supplier's own portal replies; everything else must be submitted.
DOCSTATUS = {RFQ: [1], SQ: [0, 1], PO: [1], PR: [1], PI: [1]}
DATE_FIELD = {RFQ: "transaction_date", SQ: "transaction_date", PO: "transaction_date"}
MAX_PER_STAGE = 50
MAX_ROUNDS = 6


def _mine(doctype, names, supplier):
	"""The subset of names that belong to supplier and may be shown."""
	if not names:
		return set()
	if doctype == RFQ:
		invited = frappe.get_all(
			"Request for Quotation Supplier",
			filters={"parent": ["in", list(names)], "parenttype": RFQ, "supplier": supplier},
			pluck="parent",
		)
		filters = {"name": ["in", invited]}
	else:
		filters = {"name": ["in", list(names)], "supplier": supplier}
	filters["docstatus"] = ["in", DOCSTATUS[doctype]]
	if doctype != SQ:
		return set(frappe.get_all(doctype, filters=filters, pluck="name", limit=MAX_PER_STAGE * 4))
	from upande_procurement.supplier_portal.documents import portal_quotation_names

	rows = frappe.get_all(doctype, filters=filters, fields=["name", "docstatus"], limit=MAX_PER_STAGE * 4)
	drafts = {row.name for row in rows if row.docstatus == 0}
	# Purchasing's own draft quotations stay hidden; portal submissions show.
	return {row.name for row in rows if row.docstatus == 1} | portal_quotation_names(drafts)


def _collect(doctype, name, supplier):
	found = {stage: set() for stage in FOLLOWED}
	found[doctype].add(name)
	frontier = {doctype: {name}}
	for _round in range(MAX_ROUNDS):
		new = {stage: set() for stage in FOLLOWED}
		for parent_type, item_table, field, target in LINKS:
			# down: documents whose items point at something we already have
			if frontier.get(target):
				new[parent_type] |= set(
					frappe.get_all(
						item_table,
						filters={field: ["in", list(frontier[target])], "parenttype": parent_type},
						pluck="parent",
						distinct=True,
					)
				)
			# up: what the items of documents we already have point at
			if frontier.get(parent_type):
				new[target] |= {
					value
					for value in frappe.get_all(
						item_table,
						filters={"parent": ["in", list(frontier[parent_type])], "parenttype": parent_type},
						pluck=field,
						distinct=True,
					)
					if value
				}
		frontier = {}
		for stage, names in new.items():
			names = _mine(stage, names - found[stage], supplier)
			if names:
				found[stage] |= names
				frontier[stage] = names
		if not frontier:
			break
	return found


def _rows(doctype, names, supplier, current):
	from upande_procurement.supplier_portal.documents import badge, document_url

	if not names:
		return []
	date_field = DATE_FIELD.get(doctype, "posting_date")
	fields = ["name", date_field]
	if doctype == PO:
		fields += ["status", "docstatus"]
	elif doctype == PI:
		fields += ["bill_no"]
	rows = frappe.get_all(
		doctype,
		filters={"name": ["in", list(names)]},
		fields=fields,
		order_by=f"{date_field} asc, creation asc",
		limit=MAX_PER_STAGE,
	)
	result = []
	for row in rows:
		meta = [formatdate(row.get(date_field))] if row.get(date_field) else []
		url = None
		if doctype == RFQ:
			url = f"/rfq/{quote(row.name, safe='')}?" + urlencode({"supplier": supplier})
		elif doctype == SQ:
			url = "/supplier-quotations/" + quote(row.name, safe="")
		elif doctype == PO:
			url = document_url(PO, row.name)
			label = badge(PO, row.status, row.docstatus)[1]
			if label:
				meta.insert(0, label)
		elif doctype == PI:
			url = document_url(PI, row.name)
			if row.bill_no:
				meta.insert(0, _("Your invoice {0}").format(row.bill_no))
		result.append(
			frappe._dict(name=row.name, url=url, meta=" · ".join(meta), current=row.name == current)
		)
	return result


def document_chain(doctype, name, supplier):
	"""Stages for linked_documents.html, or [] when nothing besides this document is linked."""
	found = _collect(doctype, name, supplier)
	if sum(len(found[stage]) for stage, _label in STAGES) <= 1:
		return []
	chain = []
	for stage, label in STAGES:
		docs = _rows(stage, found[stage], supplier, name if stage == doctype else None)
		chain.append(
			frappe._dict(doctype=stage, label=_(label), docs=docs, current=stage == doctype, count=len(docs))
		)
	return chain
