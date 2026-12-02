"""Supplier-specific RFQ visibility, response status and response availability."""

import math
from collections import defaultdict
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

import frappe
from frappe import _
from frappe.rate_limiter import rate_limit
from frappe.utils import cint, get_datetime, get_system_timezone, get_time, getdate, now_datetime

from upande_procurement.supplier_portal.utils import (
	ACTIVITY_DOCTYPE,
	CLOSED_FIELD,
	RESPONSE_DOCTYPE,
	enabled,
	page_start,
	portal_suppliers,
	settings,
)

PALETTE = {
	"unopened": "Unopened",
	"opened": "Opened",
	"draft": "Draft saved",
	"submitted": "Submitted",
	"closed": "Closed",
	"expired": "Expired",
	"not-tracked": "Not tracked",
}


def required_date(rfq):
	if rfq.get("schedule_date"):
		return getdate(rfq.get("schedule_date"))
	dates = [getdate(row.get("schedule_date")) for row in rfq.get("items", []) if row.get("schedule_date")]
	return min(dates) if dates else None


def closing_time():
	return get_time(settings().closing_time or "23:59:59")


def deadline(rfq):
	"""Quotes close at the configured time on the RFQ's Required Date (system time zone)."""
	date = required_date(rfq)
	if not date:
		return None
	close = closing_time()
	if close >= time(23, 59):
		# "End of day": open until midnight, shown as 23:59.
		return datetime.combine(date + timedelta(days=1), time.min)
	return datetime.combine(date, close)


def timezone_label(value):
	zone = ZoneInfo(get_system_timezone())
	return value.replace(tzinfo=zone).strftime("%Z")


def remaining_label(value, now=None):
	if not value:
		return _("No reply deadline")
	seconds = (value - (now or now_datetime())).total_seconds()
	if seconds <= 0:
		return _("Expired")
	minutes = math.ceil(seconds / 60)
	days, remainder = divmod(minutes, 1440)
	hours, minutes = divmod(remainder, 60)
	if days:
		return _("{0}d {1}h left").format(days, hours)
	if hours:
		return _("{0}h {1}m left").format(hours, minutes)
	return _("{0}m left").format(minutes)


def availability(rfq):
	if rfq.docstatus == 2 or cint(rfq.get(CLOSED_FIELD)):
		return "closed"
	value = deadline(rfq)
	return "expired" if value and now_datetime() >= value else "open"


def require_open(rfq):
	state = availability(rfq)
	if state != "open":
		frappe.throw(_("This RFQ is {0}. Supplier responses are closed.").format(_(PALETTE[state])))


def _response_state(rfq, response=None, activity=None, legacy_quotation=False):
	if legacy_quotation or (response and response.get("status") == "Sent"):
		return "submitted"
	if response and response.get("status") == "Draft":
		return "draft"
	if activity:
		return "opened"
	started = settings().track_opened_from
	return (
		"unopened"
		if started and rfq.get("creation") and get_datetime(rfq.creation) >= get_datetime(started)
		else "not-tracked"
	)


def metadata(rfq, response=None, activity=None, legacy_quotation=False):
	response_state = _response_state(rfq, response, activity, legacy_quotation)
	state = availability(rfq)
	key = state if state != "open" else response_state
	date = required_date(rfq)
	value = deadline(rfq)
	if value:
		shown = closing_time() if value.time() != time.min else time(23, 59)
		deadline_label = "{} {} {}".format(
			date.strftime("%d %b %Y"), shown.strftime("%H:%M"), timezone_label(value)
		)
	else:
		deadline_label = _("Not set")
	return {
		"key": key,
		"label": _(PALETTE[key]),
		"availability": state,
		"response_key": response_state,
		"response_label": _(PALETTE[response_state]),
		"required_by": date.strftime("%d %b %Y") if date else _("Not set"),
		"reply_by": deadline_label,
		"deadline_iso": value.replace(tzinfo=ZoneInfo(get_system_timezone())).isoformat() if value else "",
		"remaining": _("Closed") if state == "closed" else remaining_label(value),
		"tracking_note": _("Historical opening was not tracked.") if response_state == "not-tracked" else "",
	}


def get_activity(rfq_name, supplier):
	if not enabled():
		return None
	return frappe.db.get_value(
		ACTIVITY_DOCTYPE,
		{"rfq": rfq_name, "supplier": supplier},
		["first_opened_at", "last_opened_at"],
		as_dict=True,
	)


@frappe.whitelist(methods=["POST"])
@rate_limit(limit=60, seconds=60)
def mark_opened(rfq_name, supplier):
	from upande_procurement.supplier_portal import api as responses

	if not enabled():
		frappe.throw(_("Opening tracking is unavailable."))
	rfq = responses._authorize(rfq_name, supplier, lock=True, allow_closed=True)
	name = responses._name(rfq_name, supplier)
	existing = frappe.db.sql("select name from `tabSupplier RFQ Activity` where name=%s for update", (name,))
	stamp = now_datetime()
	if existing:
		doc = frappe.get_doc(ACTIVITY_DOCTYPE, name, for_update=True)
	else:
		doc = frappe.get_doc(
			{
				"doctype": ACTIVITY_DOCTYPE,
				"rfq": rfq_name,
				"supplier": supplier,
				"first_opened_at": stamp,
				"first_opened_by": frappe.session.user,
			}
		)
	doc.last_opened_at = stamp
	doc.last_opened_by = frappe.session.user
	if existing:
		doc.save(ignore_permissions=True)
	else:
		doc.insert(ignore_permissions=True, set_name=name)
	response = responses._existing(rfq_name, supplier, lock=True)
	legacy = frappe.db.sql(
		"select sq.name from `tabSupplier Quotation` sq join `tabSupplier Quotation Item` i on i.parent=sq.name where i.request_for_quotation=%s and sq.supplier=%s and sq.docstatus<2 limit 1",
		(rfq_name, supplier),
	)
	return metadata(rfq, response, doc, bool(legacy))


def get_rfq_rows(txt=None, start=0, page_length=20):
	"""RFQs the signed-in portal supplier is invited to, newest first, with portal status.

	Returns one row per RFQ and supplier (a user may act for several suppliers), plus
	whether more rows exist after this page.
	"""
	suppliers = portal_suppliers()
	if not suppliers:
		return [], False
	start = page_start(start)
	limit = min(50, max(1, cint(page_length)))
	search = "%" + str(txt or "")[:200] + "%"
	rows = frappe.db.sql(
		"""select rfq.name, rfq.creation, rfq.transaction_date, rfq.company, rfq.docstatus,
			rfq.schedule_date, invite.supplier
		from `tabRequest for Quotation` rfq
		join `tabRequest for Quotation Supplier` invite on invite.parent = rfq.name
		where rfq.docstatus in (1, 2)
			and invite.supplier in %(suppliers)s
			and (rfq.name like %(search)s or rfq.company like %(search)s or exists (
				select 1 from `tabRequest for Quotation Item` item
				where item.parent = rfq.name and item.item_name like %(search)s))
		order by rfq.creation desc, rfq.name desc, invite.supplier
		limit %(limit)s offset %(start)s""",
		{"suppliers": tuple(suppliers), "search": search, "limit": limit + 1, "start": start},
		as_dict=True,
	)
	has_more = len(rows) > limit
	rows = rows[:limit]
	if not rows:
		return [], False
	names = list({row.name for row in rows})
	closed = dict(
		frappe.get_all(
			"Request for Quotation",
			filters={"name": ["in", names]},
			fields=["name", CLOSED_FIELD],
			as_list=True,
		)
	)
	items = defaultdict(list)
	for row in frappe.get_all(
		"Request for Quotation Item",
		filters={"parent": ["in", names]},
		fields=["parent", "item_name", "schedule_date"],
		order_by="parent, idx",
	):
		items[row.parent].append(row)
	key_filters = {"rfq": ["in", names], "supplier": ["in", suppliers]}
	responses = {
		(row.rfq, row.supplier): row
		for row in frappe.get_all(
			RESPONSE_DOCTYPE, filters=key_filters, fields=["rfq", "supplier", "status", "supplier_quotation"]
		)
	}
	activities = {
		(row.rfq, row.supplier): row
		for row in frappe.get_all(
			ACTIVITY_DOCTYPE, filters=key_filters, fields=["rfq", "supplier", "first_opened_at"]
		)
	}
	# Live quotations per RFQ/supplier, newest first, so a row can open the quotation directly.
	quotes = defaultdict(list)
	for row in frappe.db.sql(
		"""select distinct item.request_for_quotation as rfq, sq.supplier, sq.name, sq.creation
		from `tabSupplier Quotation` sq
		join `tabSupplier Quotation Item` item on item.parent = sq.name
		where item.request_for_quotation in %(names)s and sq.supplier in %(suppliers)s and sq.docstatus < 2
		order by sq.creation desc, sq.name desc""",
		{"names": tuple(names), "suppliers": tuple(suppliers)},
		as_dict=True,
	):
		quotes[(row.rfq, row.supplier)].append(row.name)
	result = []
	for row in rows:
		key = (row.name, row.supplier)
		row[CLOSED_FIELD] = closed.get(row.name)
		row["items"] = items[row.name]
		status = metadata(row, responses.get(key), activities.get(key), bool(quotes[key]))
		linked = (responses.get(key) or {}).get("supplier_quotation")
		item_names = [item.item_name for item in items[row.name] if item.item_name]
		preview = ", ".join(item_names[:3]) + (f" +{len(item_names) - 3}" if len(item_names) > 3 else "")
		result.append(
			frappe._dict(
				name=row.name,
				supplier=row.supplier,
				company=row.company,
				supplier_display_name=frappe.get_cached_value("Supplier", row.supplier, "supplier_name"),
				items_preview=preview,
				item_count=len(items[row.name]),
				portal_status=status,
				quotation=linked if linked in quotes[key] else next(iter(quotes[key]), None),
			)
		)
	return result, has_more
