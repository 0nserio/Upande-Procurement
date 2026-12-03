"""The supplier's quotation PDF, and closing Frappe's generic print routes to portal suppliers.

Frappe's /printview and download_pdf let a website user pick any print format (including
"Standard", which prints every field), and ERPNext would let a supplier print their purchase
orders and invoices. Portal suppliers get only their quotation PDF, from `download_pdf` below,
in the format chosen in Supplier Portal Settings or the portal's own supplier layout.
"""

from urllib.parse import urlencode

import frappe
from frappe import _
from frappe.rate_limiter import rate_limit

from upande_procurement.supplier_portal.utils import as_system, enabled, is_portal_supplier, settings

PRINT_FIELDS = {"Supplier Quotation": "supplier_quotation_print_format"}
TEMPLATE = "templates/includes/supplier_portal/document_print.html"


def generic_print_allowed(doc=None, ptype=None, user=None, verbose=False):
	"""`has_website_permission` hook: no generic print/web access for portal suppliers while the portal is on.

	Frappe combines these hooks with AND, so returning True leaves ERPNext's own rules in charge
	for everyone else (and for everybody when the portal is off).
	"""
	return not (enabled() and is_portal_supplier(user))


def pdf_url(doctype, name):
	return "/api/method/upande_procurement.supplier_portal.printing.download_pdf?" + urlencode(
		{"doctype": doctype, "name": name}
	)


def _context(doc):
	from frappe.www.printview import get_letter_head

	from upande_procurement.supplier_portal.documents import quotation_context

	context = frappe._dict()
	quotation_context(context, doc)
	letter_head = get_letter_head(doc, 0) or {}
	context.letter_head = letter_head.get("content") or ""
	context.footer = letter_head.get("footer") or ""
	context.company = doc.company
	return context


@frappe.whitelist(methods=["GET"])
@rate_limit(limit=60, seconds=60)
def download_pdf(doctype, name):
	if doctype not in PRINT_FIELDS or not enabled() or not is_portal_supplier():
		frappe.throw(_("Not Permitted"), frappe.PermissionError)
	from upande_procurement.supplier_portal.documents import get_visible_quotation

	doc = get_visible_quotation(name)
	print_format = settings().get(PRINT_FIELDS[doctype])
	if print_format and doc.docstatus == 1:
		# Desk print permission is needed for a print format; the supplier was authorized above.
		with as_system():
			pdf = frappe.get_print(doctype, doc.name, print_format=print_format, as_pdf=True)
	else:
		from frappe.utils.pdf import get_pdf

		# Built as the supplier: the context re-checks that the document is theirs.
		context = _context(doc)
		try:
			pdf = get_pdf(frappe.render_template(TEMPLATE, context), {"title": doc.name})
		except frappe.ValidationError:
			# Usually a letter-head image the PDF engine cannot fetch; a PDF without it beats none.
			frappe.clear_messages()
			context.letter_head = context.footer = ""
			pdf = get_pdf(frappe.render_template(TEMPLATE, context), {"title": doc.name})
	frappe.local.response.filename = f"{doc.name}.pdf"
	frappe.local.response.filecontent = pdf
	frappe.local.response.type = "pdf"
