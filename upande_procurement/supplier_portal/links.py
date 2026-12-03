"""Linked documents a supplier sees: the RFQ and their quotation(s) for it.

Starting from the open RFQ or quotation, follow the item links both ways (Supplier Quotation
Item.request_for_quotation) and keep only documents that belong to the same supplier.
Purchase orders and invoices are internal to purchasing and are never shown.
"""

from urllib.parse import quote, urlencode

import frappe
from frappe import _
from frappe.utils import formatdate

RFQ, SQ = "Request for Quotation", "Supplier Quotation"
STAGES = [(RFQ, "RFQ"), (SQ, "Quotation")]
MAX_PER_STAGE = 50


def _rfqs_for(supplier, names):
	"""Submitted RFQs among names that invited this supplier."""
	if not names:
		return set()
	invited = frappe.get_all(
		"Request for Quotation Supplier",
		filters={"parent": ["in", list(names)], "parenttype": RFQ, "supplier": supplier},
		pluck="parent",
	)
	return set(frappe.get_all(RFQ, filters={"name": ["in", invited], "docstatus": 1}, pluck="name"))


def _quotations_for(supplier, names):
	"""The supplier's quotations among names that they may see (no purchasing drafts, no cancelled)."""
	from upande_procurement.supplier_portal.documents import portal_quotation_names

	if not names:
		return set()
	rows = frappe.get_all(
		SQ,
		filters={"name": ["in", list(names)], "supplier": supplier, "docstatus": ["<", 2]},
		fields=["name", "docstatus"],
		limit=MAX_PER_STAGE * 4,
	)
	drafts = {row.name for row in rows if row.docstatus == 0}
	return {row.name for row in rows if row.docstatus == 1} | portal_quotation_names(drafts)


def _collect(doctype, name, supplier):
	found = {RFQ: set(), SQ: set()}
	found[doctype].add(name)
	if doctype == SQ:
		rfqs = frappe.get_all(
			"Supplier Quotation Item",
			filters={"parent": name, "parenttype": SQ},
			pluck="request_for_quotation",
			distinct=True,
		)
		found[RFQ] |= _rfqs_for(supplier, {r for r in rfqs if r})
	quotations = frappe.get_all(
		"Supplier Quotation Item",
		filters={"request_for_quotation": ["in", list(found[RFQ]) or [""]], "parenttype": SQ},
		pluck="parent",
		distinct=True,
	)
	found[SQ] |= _quotations_for(supplier, set(quotations))
	return found


def _rows(doctype, names, supplier, current):
	if not names:
		return []
	rows = frappe.get_all(
		doctype,
		filters={"name": ["in", list(names)]},
		fields=["name", "transaction_date"],
		order_by="transaction_date asc, creation asc",
		limit=MAX_PER_STAGE,
	)
	result = []
	for row in rows:
		if doctype == RFQ:
			url = f"/rfq/{quote(row.name, safe='')}?" + urlencode({"supplier": supplier})
		else:
			url = "/supplier-quotations/" + quote(row.name, safe="")
		result.append(
			frappe._dict(
				name=row.name,
				url=url,
				meta=formatdate(row.transaction_date) if row.transaction_date else "",
				current=row.name == current,
			)
		)
	return result


def document_chain(doctype, name, supplier):
	"""Stages for linked_documents.html, or [] when nothing besides this document is linked."""
	found = _collect(doctype, name, supplier)
	if sum(len(names) for names in found.values()) <= 1:
		return []
	chain = []
	for stage, label in STAGES:
		docs = _rows(stage, found[stage], supplier, name if stage == doctype else None)
		chain.append(
			frappe._dict(doctype=stage, label=_(label), docs=docs, current=stage == doctype, count=len(docs))
		)
	return chain
