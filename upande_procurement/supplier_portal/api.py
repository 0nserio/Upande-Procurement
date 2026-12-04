"""Supplier portal endpoints: private drafts, review, and submit (which creates the Supplier Quotation)."""

import hashlib
import json
import re
from decimal import Decimal, InvalidOperation

import frappe
from frappe import _
from frappe.rate_limiter import rate_limit
from frappe.utils import flt, now_datetime, nowdate

from upande_procurement.supplier_portal.attachments import attachment_info, copy_to_quotation
from upande_procurement.supplier_portal.notify import notify_purchasing
from upande_procurement.supplier_portal.utils import RESPONSE_DOCTYPE, as_system, enabled, portal_suppliers

# Keys kept server-side only: never sent to the supplier's browser.
PRIVATE_KEYS = ("buying_price_list",)
# 1,200 / 12,500.50 / 1,000,000 — commas only as thousands separators.
THOUSANDS = re.compile(r"\d{1,3}(,\d{3})+(\.\d+)?")


def _authorize(rfq_name, supplier, lock=False, allow_closed=False):
	if not isinstance(rfq_name, str) or not isinstance(supplier, str):
		frappe.throw(_("Not Permitted"), frappe.PermissionError)
	if not enabled() or frappe.session.user == "Guest" or "Supplier" not in frappe.get_roles():
		frappe.throw(_("Not Permitted"), frappe.PermissionError)
	# Linked to this user and not disabled.
	if supplier not in portal_suppliers():
		frappe.throw(_("Not Permitted"), frappe.PermissionError)
	if lock:
		frappe.db.sql("select name from `tabRequest for Quotation` where name=%s for update", (rfq_name,))
		membership = frappe.db.sql(
			"select name from `tabPortal User` where parenttype='Supplier' and parent=%s and user=%s for update",
			(supplier, frappe.session.user),
		)
		if not membership:
			frappe.throw(_("Not Permitted"), frappe.PermissionError)
	rfq = frappe.get_doc("Request for Quotation", rfq_name, for_update=lock)
	if rfq.docstatus not in (1, 2) or supplier not in {row.supplier for row in rfq.suppliers}:
		frappe.throw(_("Not Permitted"), frappe.PermissionError)
	if not allow_closed:
		from upande_procurement.supplier_portal.status import require_open

		require_open(rfq)
	return rfq


def _name(rfq, supplier):
	return hashlib.sha256((rfq + "\0" + supplier).encode()).hexdigest()[:40]


def _existing(rfq, supplier, lock=False):
	name = _name(rfq, supplier)
	if lock:
		# A locking read sees a just-committed send even under REPEATABLE READ.
		exists = frappe.db.sql(
			"select name from `tabSupplier RFQ Response` where name=%s for update", (name,)
		)
	else:
		exists = frappe.db.exists(RESPONSE_DOCTYPE, name)
	return frappe.get_doc(RESPONSE_DOCTYPE, name, for_update=lock) if exists else None


def _billing_currency(supplier):
	"""The supplier's Billing Currency (Supplier.default_currency) if set and enabled.

	When set, the supplier always quotes in it: the portal shows it and does not let them change it.
	"""
	currency = frappe.db.get_value("Supplier", supplier, "default_currency")
	return currency if currency and frappe.db.get_value("Currency", currency, "enabled") else None


def _currency(rfq, supplier):
	return _billing_currency(supplier) or frappe.get_cached_value("Company", rfq.company, "default_currency")


def _quotation_fields(rfq, supplier, data, complete=False):
	reference = data.get("quotation_number")
	if reference is None:
		reference = ""
	if (
		not isinstance(reference, str)
		or len(reference) > 140
		or any(ord(c) < 32 or ord(c) == 127 for c in reference)
	):
		frappe.throw(_("Quotation Number must be a single line of at most 140 characters."))
	# A supplier with a Billing Currency always quotes in it, whatever the browser sends.
	currency = _billing_currency(supplier) or data.get("currency") or _currency(rfq, supplier)
	if not isinstance(currency, str) or not frappe.db.get_value("Currency", currency, "enabled"):
		frappe.throw(_("Choose an enabled quotation currency."))
	company_currency = frappe.get_cached_value("Company", rfq.company, "default_currency")
	value = data.get("conversion_rate")
	if currency == company_currency:
		if value not in (None, "") and (isinstance(value, bool) or str(value) not in ("1", "1.0")):
			# Decimal comparison accepts e.g. 1.000000000 while rejecting invalid text.
			try:
				if isinstance(value, bool) or Decimal(str(value)) != 1:
					raise ValueError
			except InvalidOperation, ValueError, TypeError:
				frappe.throw(_("Exchange rate must be 1 when quotation and company currencies match."))
		rate = 1.0
	else:
		rate = _number(
			value, frappe.get_precision("Supplier Quotation", "conversion_rate"), _("Exchange rate")
		)
		if rate is not None and rate <= 0:
			frappe.throw(_("Exchange rate must be greater than zero."))
		if complete and rate is None:
			frappe.throw(_("Enter the exchange rate before submitting this foreign-currency quotation."))
	return {"quotation_number": reference.strip(), "currency": currency, "conversion_rate": rate}


def _buyer_fingerprint(rfq, supplier):
	fields = (
		"name",
		"item_code",
		"item_name",
		"description",
		"qty",
		"uom",
		"conversion_factor",
		"warehouse",
		"schedule_date",
		"material_request",
		"material_request_item",
	)
	data = {
		"company": rfq.company,
		"terms": rfq.terms,
		"currency": _currency(rfq, supplier),
		"items": [{key: row.get(key) for key in fields} for row in rfq.items],
	}
	return hashlib.sha256(json.dumps(data, sort_keys=True, default=str).encode()).hexdigest()


def _number(value, precision, label):
	if value is None or value == "":
		return None
	try:
		if isinstance(value, bool):
			raise ValueError
		if isinstance(value, str):
			value = value.strip()
			if "," in value:
				if not THOUSANDS.fullmatch(value):
					raise ValueError
				value = value.replace(",", "")
		number = Decimal(str(value))
		if not number.is_finite() or number < 0 or number > Decimal("999999999999"):
			raise ValueError
	except InvalidOperation, ValueError, TypeError:
		frappe.throw(_("{0} must be a valid non-negative number, like 1200 or 1,200.50.").format(label))
	return flt(number, precision)


def _normalize(rfq, supplier, data, complete=False):
	rows = data.get("items")
	if not isinstance(rows, list) or len(rows) != len(rfq.items):
		frappe.throw(_("Keep every requested item in the response."))
	by_name = {}
	for row in rows:
		if not isinstance(row, dict) or not isinstance(row.get("name"), str) or row.get("name") in by_name:
			frappe.throw(_("Duplicate or invalid item row."))
		by_name[row.get("name")] = row
	if set(by_name) != {row.name for row in rfq.items}:
		frappe.throw(_("The response contains an item outside this RFQ."))
	header = _quotation_fields(rfq, supplier, data, complete)
	currency = header["currency"]
	qty_precision = frappe.get_precision("Supplier Quotation Item", "qty", currency)
	rate_precision = frappe.get_precision("Supplier Quotation Item", "rate", currency)
	normalized = []
	for source in rfq.items:
		row = by_name[source.name]
		qty = _number(row.get("qty"), qty_precision, _("Row {0} quantity").format(source.idx))
		rate = _number(row.get("rate"), rate_precision, _("Row {0} price").format(source.idx))
		# A blank or zero quantity means the supplier is not quoting this item;
		# any other quantity (including part of the requested one) needs a price.
		if complete and qty and rate is None:
			frappe.throw(
				_("Row {0}: enter a unit price, or remove this item if you cannot supply it.").format(
					source.idx
				)
			)
		normalized.append({"name": source.name, "idx": source.idx, "qty": qty, "rate": rate})
	if complete and not any(row["qty"] for row in normalized):
		frappe.throw(_("Quote at least one item."))
	return {"name": rfq.name, "supplier": supplier, **header, "items": normalized}


def _review(rfq, supplier, body, response=None, legacy_sent=False):
	from upande_procurement.supplier_portal import status as supplier_portal_status

	portal_status = supplier_portal_status.metadata(
		rfq, response, supplier_portal_status.get_activity(rfq.name, supplier), legacy_sent
	)
	by_name = {row["name"]: row for row in body["items"]}
	currency = body.get("currency") or _currency(rfq, supplier)
	company_currency = frappe.get_cached_value("Company", rfq.company, "default_currency")
	conversion_rate = body.get("conversion_rate", 1.0 if currency == company_currency else None)
	precision = frappe.get_precision("Supplier Quotation Item", "amount", currency)
	base_precision = frappe.get_precision("Supplier Quotation Item", "base_net_amount", company_currency)
	items = []
	for source in rfq.items:
		row = by_name[source.name]
		quoted = bool(row["qty"])
		amount = None if not quoted or row["rate"] is None else flt(row["qty"] * row["rate"], precision)
		base_amount = (
			None
			if amount is None or conversion_rate is None
			else flt(amount * conversion_rate, base_precision)
		)
		items.append(
			{
				**row,
				"item_code": source.item_code,
				"item_name": source.item_name,
				"uom": source.uom,
				"required_date": str(source.schedule_date or ""),
				"requested_qty": source.qty,
				"quoted": quoted,
				"amount": amount,
				"base_amount": base_amount,
			}
		)
	net_total = flt(sum(row["amount"] or 0 for row in items), precision)
	currency_locked = bool(_billing_currency(supplier))
	if currency_locked:
		currencies = [currency]
	else:
		currencies = frappe.get_all("Currency", filters={"enabled": 1}, pluck="name", order_by="name")
		if currency not in currencies:
			currencies.append(currency)
	return {
		"status": response.status if response else ("Sent" if legacy_sent else "Not Started"),
		"revision": int(response.revision or 0) if response else 0,
		"quotation": response.supplier_quotation if response else None,
		"saved_at": str(response.modified) if response else None,
		"can_edit": not legacy_sent
		and (not response or response.status == "Draft")
		and portal_status["availability"] == "open",
		"rfq_status": portal_status,
		"tracking_enabled": bool(supplier_portal_status.enabled()),
		# Internal keys (review fingerprint, price list) stay on the server.
		"body": {
			key: value for key, value in body.items() if not key.startswith("_") and key not in PRIVATE_KEYS
		},
		"items": items,
		"quoted_count": sum(1 for row in items if row["quoted"]),
		"net_total": net_total,
		"currency": currency,
		"currencies": currencies,
		"currency_locked": currency_locked,
		"company_currency": company_currency,
		"conversion_rate": conversion_rate,
		"quotation_number": body.get("quotation_number") or "",
		"base_net_total": flt(
			sum(row["base_amount"] or 0 for row in items),
			frappe.get_precision("Supplier Quotation", "base_net_total", company_currency),
		)
		if conversion_rate is not None
		else None,
		"base_amount_precision": base_precision,
		"amount_precisions": {
			code: frappe.get_precision("Supplier Quotation Item", "amount", code) for code in currencies
		},
		"buyer_terms": frappe.utils.sanitize_html(rfq.terms or ""),
		"attachment": attachment_info(response.name) if response else None,
	}


def get_response_context(rfq_name, supplier, legacy_sent=False):
	rfq = _authorize(rfq_name, supplier, allow_closed=True)
	response = _existing(rfq.name, supplier)
	body = (
		json.loads(response.response_json)
		if response
		else {
			"name": rfq.name,
			"supplier": supplier,
			"currency": _currency(rfq, supplier),
			"items": [{"name": r.name, "idx": r.idx, "qty": r.qty, "rate": None} for r in rfq.items],
		}
	)
	# Existing sent responses are displayed without changing their stored data.
	if response and response.supplier_quotation:
		stored = frappe.db.get_value(
			"Supplier Quotation",
			{"name": response.supplier_quotation, "supplier": supplier},
			["quotation_number", "currency", "conversion_rate"],
			as_dict=True,
		)
		if stored:
			for field in ("quotation_number", "currency", "conversion_rate"):
				body.setdefault(field, stored.get(field))
	# An unsent draft follows the supplier's Billing Currency, even if it was saved in another one.
	billing = _billing_currency(supplier)
	if billing and body.get("currency") != billing and not (response and response.supplier_quotation):
		if not response or response.status == "Draft":
			body["currency"] = billing
			body.pop("conversion_rate", None)
	body.setdefault("quotation_number", "")
	body.setdefault(
		"conversion_rate",
		1.0
		if body["currency"] == frappe.get_cached_value("Company", rfq.company, "default_currency")
		else None,
	)
	return _review(rfq, supplier, body, response, legacy_sent)


def _revision(response, expected):
	try:
		if isinstance(expected, bool) or str(int(expected)) != str(expected):
			raise ValueError
	except ValueError, TypeError, OverflowError:
		frappe.throw(_("Reload the response before saving."))
	if int(expected) != (int(response.revision or 0) if response else 0):
		frappe.throw(
			_("This response changed in another tab. Reload it before continuing."),
			frappe.TimestampMismatchError,
		)


def _save(doc, revision, complete=False):
	data = frappe.parse_json(doc)
	if not isinstance(data, dict):
		frappe.throw(_("Invalid response."))
	supplier = data.get("supplier")
	rfq = _authorize(data.get("name"), supplier, lock=True)
	response = _existing(rfq.name, supplier, lock=True)
	if response and response.status == "Sent":
		frappe.throw(_("This response has already been sent and is locked."))
	from erpnext.buying.doctype.request_for_quotation.request_for_quotation import (
		validate_existing_supplier_quotation,
	)

	validate_existing_supplier_quotation(supplier, rfq.name)
	_revision(response, revision)
	body = _normalize(rfq, supplier, data, complete)
	if complete:
		body["_reviewed_buyer_fingerprint"] = _buyer_fingerprint(rfq, supplier)
	new_response = not response
	if new_response:
		response = frappe.get_doc(
			{
				"doctype": RESPONSE_DOCTYPE,
				"name": _name(rfq.name, supplier),
				"rfq": rfq.name,
				"supplier": supplier,
				"status": "Draft",
				"revision": 0,
			}
		)
	response.response_json = json.dumps(body)
	response.revision = int(response.revision or 0) + 1
	response.reviewed_revision = response.revision if complete else 0
	if new_response:
		response.insert(ignore_permissions=True, set_name=_name(rfq.name, supplier))
	else:
		response.save(ignore_permissions=True)
	return _review(rfq, supplier, body, response)


@frappe.whitelist(methods=["POST"])
def save_draft(doc, revision):
	return _save(doc, revision)


@frappe.whitelist(methods=["POST"])
def review_response(doc, revision):
	return _save(doc, revision, complete=True)


@frappe.whitelist(methods=["POST"])
def send_response(rfq_name, supplier, revision):
	rfq = _authorize(rfq_name, supplier, lock=True, allow_closed=True)
	response = _existing(rfq.name, supplier, lock=True)
	if not response:
		frappe.throw(_("Click Submit to review and confirm your response."))
	if response.status == "Sent":
		if not frappe.db.sql(
			"select name from `tabSupplier Quotation` where name=%s for update",
			(response.supplier_quotation,),
		):
			frappe.throw(_("Contact purchasing about this sent response."))
		return {"quotation": response.supplier_quotation, "already_sent": True}
	from upande_procurement.supplier_portal.status import require_open

	require_open(rfq)
	_revision(response, revision)
	if int(response.reviewed_revision or 0) != int(response.revision):
		frappe.throw(_("Click Submit to review and confirm this saved response."))
	stored_body = json.loads(response.response_json)
	if stored_body.get("_reviewed_buyer_fingerprint") != _buyer_fingerprint(rfq, supplier):
		frappe.throw(
			_("The buyer's RFQ terms or item details changed. Reload and review the response again.")
		)
	body = _normalize(rfq, supplier, stored_body, complete=True)
	from upande_procurement.supplier_portal.quotation import create_supplier_quotation

	quotation_body = dict(body)
	# Only quoted rows become Supplier Quotation items. The portal never writes the
	# quotation's Terms; purchasing keeps that field for their own terms.
	quotation_body["items"] = [row for row in body["items"] if row["qty"]]
	quotation = create_supplier_quotation(rfq, quotation_body)
	note = _exchange_note(rfq, body)
	if note:
		frappe.get_doc("Supplier Quotation", quotation).add_comment("Info", note)
	require_open(rfq)
	files = copy_to_quotation(response.name, quotation)
	response.status = "Sent"
	response.supplier_quotation = quotation
	response.sent_by = frappe.session.user
	response.sent_at = now_datetime()
	response.save(ignore_permissions=True)
	notify_purchasing(rfq, supplier, quotation, body, files)
	return {"quotation": quotation, "already_sent": False}


def _daily_rate(currency, company_currency):
	"""ERPNext's daily buying rate (Currency Exchange records, then the configured provider)."""
	if currency == company_currency:
		return 1.0
	from erpnext.setup.utils import get_exchange_rate

	# ERPNext only lets system users call the external rate provider; callers have
	# already authorized the supplier.
	try:
		with as_system():
			rate = get_exchange_rate(currency, company_currency, nowdate(), "for_buying")
	except Exception:
		rate = None
	if not rate:
		frappe.clear_messages()
		frappe.log_error("Supplier portal exchange rate lookup failed", f"{currency} -> {company_currency}")
	return flt(rate, frappe.get_precision("Supplier Quotation", "conversion_rate")) or None


@frappe.whitelist(methods=["POST"])
@rate_limit(limit=30, seconds=60)
def exchange_rate(rfq_name, supplier, currency):
	"""Suggest ERPNext's daily buying rate; the supplier can still overwrite it."""
	rfq = _authorize(rfq_name, supplier)
	if not isinstance(currency, str) or not frappe.db.get_value("Currency", currency, "enabled"):
		frappe.throw(_("Choose an enabled quotation currency."))
	company_currency = frappe.get_cached_value("Company", rfq.company, "default_currency")
	return {
		"rate": _daily_rate(currency, company_currency),
		"date": frappe.utils.formatdate(nowdate()),
		"company_currency": company_currency,
	}


def _exchange_note(rfq, body):
	"""Tell purchasing when the supplier's exchange rate differs from ERPNext's daily rate."""
	company_currency = frappe.get_cached_value("Company", rfq.company, "default_currency")
	currency, rate = body["currency"], flt(body.get("conversion_rate"))
	if currency == company_currency:
		return ""
	daily = _daily_rate(currency, company_currency)
	if not daily:
		detail = _("Supplier entered 1 {0} = {1} {2}; ERPNext daily rate was unavailable.").format(
			currency, rate, company_currency
		)
	elif abs(rate - daily) / daily < 0.0005:
		return ""
	else:
		detail = _("Supplier entered 1 {0} = {1} {2}; ERPNext daily rate {3} was {4} ({5:+.2f}%).").format(
			currency,
			rate,
			company_currency,
			frappe.utils.formatdate(nowdate()),
			daily,
			(rate - daily) / daily * 100,
		)
	return _("Exchange rate") + ": " + detail
