"""Tell purchasing when a supplier submits a quotation through the portal."""

import re

import frappe
from frappe import _
from frappe.utils import cint, fmt_money, get_url_to_form, validate_email_address

from upande_procurement.supplier_portal.utils import settings


def recipients(rfq):
	config = settings()
	found = []
	# Never saved (sites set up before this setting existed) counts as on, the field's default.
	notify_owner = config.get("notify_rfq_owner")
	if (notify_owner in (None, "") or cint(notify_owner)) and rfq.owner not in ("Administrator", "Guest"):
		email = frappe.db.get_value("User", {"name": rfq.owner, "enabled": 1}, "email")
		if email:
			found.append(email)
	for address in re.split(r"[\s,;]+", config.notification_recipients or ""):
		if address and validate_email_address(address):
			found.append(address)
	return list(dict.fromkeys(found))


def notify_purchasing(rfq, supplier, quotation, body, attachments=()):
	"""Queue the email; a failure is logged and never blocks the supplier's submission."""
	try:
		to = recipients(rfq)
		if not to:
			return
		sq = frappe.get_doc("Supplier Quotation", quotation)
		quoted = {row["name"] for row in body["items"] if row["qty"]}
		skipped = [row.item_name or row.item_code for row in rfq.items if row.name not in quoted]
		supplier_name = frappe.db.get_value("Supplier", supplier, "supplier_name") or supplier
		context = {
			"supplier_name": supplier_name,
			"rfq": rfq.name,
			"quotation": sq.name,
			"quotation_url": get_url_to_form("Supplier Quotation", sq.name),
			"quotation_number": sq.quotation_number,
			"quoted": len(quoted),
			"requested": len(rfq.items),
			"skipped": skipped,
			"total": fmt_money(sq.grand_total, currency=sq.currency),
			"foreign": sq.currency != frappe.get_cached_value("Company", sq.company, "default_currency"),
			"conversion_rate": sq.conversion_rate,
			"currency": sq.currency,
			"has_document": bool(attachments),
			"submitted_by": frappe.session.user,
		}
		frappe.sendmail(
			recipients=to,
			subject=_("Quotation received: {0} for {1}").format(supplier_name, rfq.name),
			message=frappe.render_template("templates/emails/supplier_quotation_received.html", context),
			reference_doctype="Supplier Quotation",
			reference_name=sq.name,
			attachments=[{"fid": name} for name in attachments],
		)
	except Exception:
		frappe.log_error(
			"Supplier portal: purchasing notification failed",
			reference_doctype="Supplier Quotation",
			reference_name=quotation,
		)
