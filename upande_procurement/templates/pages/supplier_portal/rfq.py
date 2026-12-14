import frappe
from frappe import _

from upande_procurement.supplier_portal import api
from upande_procurement.supplier_portal.links import document_chain
from upande_procurement.supplier_portal.renderer import PortalRefusal, require_portal_route
from upande_procurement.supplier_portal.utils import portal_suppliers

sitemap = 0
no_cache = 1


def get_context(context):
	from erpnext.templates.pages.rfq import get_link_quotation, update_supplier_details

	require_portal_route("supplier_portal/rfq")
	name = frappe.form_dict.get("name")
	if not isinstance(name, str) or not frappe.db.exists("Request for Quotation", name):
		raise frappe.PageDoesNotExistError
	invited = set(
		frappe.get_all(
			"Request for Quotation Supplier",
			filters={"parent": name, "parenttype": "Request for Quotation"},
			pluck="supplier",
		)
	)
	mine = [supplier for supplier in portal_suppliers() if supplier in invited]
	if not mine:
		raise PortalRefusal(
			_("This request for quotation is for another company"),
			_(
				"{0} was not sent to your company. If you expected to quote, ask the purchasing team "
				"to send it to your email address."
			).format(name),
		)
	# A link made out to another supplier (say, a forwarded email) opens the user's own copy.
	requested = frappe.form_dict.get("supplier")
	supplier = requested if requested in mine else mine[0]
	if frappe.db.get_value("Request for Quotation", name, "docstatus") == 0:
		raise PortalRefusal(
			_("This request for quotation is not open yet"),
			_("{0} has not been sent out yet. You will get an email when it is.").format(name),
		)

	# Checks role, portal-user link, invitation and RFQ status again.
	context.doc = api._authorize(name, supplier, allow_closed=True)
	context.doc.supplier = supplier
	context.doc.rfq_links = get_link_quotation(supplier, name)
	update_supplier_details(context)
	context.supplier_response = api.get_response_context(
		name, supplier, legacy_sent=bool(context.doc.rfq_links)
	)
	context.portal_doc = context.supplier_response["body"]
	context.supplier_display_name = frappe.get_cached_value("Supplier", supplier, "supplier_name") or supplier
	terms = context.supplier_response.get("buyer_terms") or ""
	context.supplier_terms_present = bool(frappe.utils.strip_html(terms).strip() or "<img" in terms.lower())
	context.linked_documents = document_chain("Request for Quotation", name, supplier)
	context.title = name
	context.show_sidebar = True
	context.no_cache = 1
