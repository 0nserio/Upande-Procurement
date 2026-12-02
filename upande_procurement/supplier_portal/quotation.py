"""Create the purchasing Supplier Quotation from a submitted portal response, and keep the two in step."""

import frappe
from frappe import _

from upande_procurement.supplier_portal.utils import RESPONSE_DOCTYPE, as_system, enabled, is_portal_supplier

NATIVE_METHOD = "erpnext.buying.doctype.request_for_quotation.request_for_quotation.create_supplier_quotation"


def create_supplier_quotation(rfq, body):
	"""Build a Draft Supplier Quotation from a normalized, already-authorized response body.

	ERPNext resolves item and account defaults with desk permissions that suppliers do not
	have, so the build runs in a system context. Only RFQ rows are accepted (ERPNext's
	`add_items` takes item, UOM and warehouse from the RFQ, never from the supplier).
	"""
	from erpnext.accounts.party import get_party_account_currency
	from erpnext.buying.doctype.request_for_quotation.request_for_quotation import (
		add_items,
		validate_existing_supplier_quotation,
	)

	supplier = body["supplier"]
	author = frappe.session.user
	validate_existing_supplier_quotation(supplier, rfq.name)
	with as_system():
		quotation = frappe.get_doc(
			{
				"doctype": "Supplier Quotation",
				"supplier": supplier,
				"company": rfq.company,
				"currency": body.get("currency")
				or get_party_account_currency("Supplier", supplier, rfq.company),
				"conversion_rate": body.get("conversion_rate"),
				"quotation_number": body.get("quotation_number") or "",
				"buying_price_list": frappe.db.get_value("Supplier", supplier, "default_price_list")
				or frappe.db.get_single_value("Buying Settings", "buying_price_list"),
				# The supplier's price is final; buying pricing rules must not change it.
				"ignore_pricing_rule": 1,
			}
		)
		add_items(quotation, supplier, rfq, body["items"])
		quotation.run_method("set_missing_values")
		quotation.flags.ignore_permissions = True
		quotation.insert()
	# Record the supplier's user, not the system context, as the author.
	for doctype, filters in (
		("Supplier Quotation", {"name": quotation.name}),
		("Supplier Quotation Item", {"parent": quotation.name, "parenttype": "Supplier Quotation"}),
	):
		frappe.db.set_value(doctype, filters, {"owner": author, "modified_by": author}, update_modified=False)
	return quotation.name


@frappe.whitelist(methods=["POST"])
def native_create_supplier_quotation(doc: str | dict):
	"""Replaces ERPNext's one-click "Make Quotation" for portal suppliers while the portal is on.

	Portal suppliers must use Save and Submit so the deadline, review step and partial
	quotes are enforced. Everyone else gets ERPNext's standard behaviour.
	"""
	if enabled() and is_portal_supplier():
		frappe.throw(_("Reload this RFQ and use Save or Submit."), frappe.PermissionError)
	from erpnext.buying.doctype.request_for_quotation.request_for_quotation import (
		create_supplier_quotation as native,
	)

	return native(doc)


def release_quotation(quotation, reason):
	"""Re-open the supplier's response when purchasing cancels or deletes its quotation."""
	for name in frappe.get_all(RESPONSE_DOCTYPE, filters={"supplier_quotation": quotation}, pluck="name"):
		response = frappe.get_doc(RESPONSE_DOCTYPE, name, for_update=True)
		response.status = "Draft"
		response.supplier_quotation = None
		response.sent_by = None
		response.sent_at = None
		# Bump the revision so any open supplier tab must reload and review again.
		response.revision = int(response.revision or 0) + 1
		response.reviewed_revision = 0
		response.save(ignore_permissions=True)
		response.add_comment(
			"Info",
			_("Reopened for the supplier because Supplier Quotation {0} was {1}.").format(quotation, reason),
		)


def on_quotation_cancel(doc, method=None):
	release_quotation(doc.name, _("cancelled"))


def on_quotation_trash(doc, method=None):
	release_quotation(doc.name, _("deleted"))
