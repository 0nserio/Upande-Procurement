import frappe

from upande_procurement.supplier_portal.attachments import supplier_files
from upande_procurement.supplier_portal.documents import get_visible_quotation
from upande_procurement.supplier_portal.links import document_chain
from upande_procurement.supplier_portal.printing import pdf_url
from upande_procurement.supplier_portal.renderer import require_portal_route

sitemap = 0
no_cache = 1


def get_context(context):
	require_portal_route("supplier_portal/quotation")
	doc = get_visible_quotation(frappe.form_dict.get("name"))
	context.doc = doc
	context.supplier_quote_company_currency = frappe.get_cached_value(
		"Company", doc.company, "default_currency"
	)
	context.linked_documents = document_chain("Supplier Quotation", doc.name, doc.supplier)
	context.supplier_documents = supplier_files("Supplier Quotation", doc.name, doc.supplier)
	context.pdf_url = pdf_url("Supplier Quotation", doc.name) if doc.docstatus < 2 else None
	context.title = doc.name
	context.show_sidebar = True
	context.no_cache = 1
