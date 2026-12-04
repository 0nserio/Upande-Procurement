"""Compare the quotations received for one RFQ, and turn the chosen prices into purchase orders.

One row per RFQ item, one column per supplier (their latest quotation for the RFQ). Prices are
compared per RFQ unit in company currency, so foreign-currency quotes and quotes in another UOM
line up. The same matrix feeds the report, the purchase orders and the snapshot attached to them.
"""

from collections import defaultdict

import frappe
from frappe import _
from frappe.utils import cint, flt, fmt_money, getdate, now_datetime, nowdate

RFQ = "Request for Quotation"
SQ = "Supplier Quotation"
SNAPSHOT_TEMPLATE = "templates/includes/purchasing/quotation_comparison_snapshot.html"


def _quotation_items(rfq_name):
	"""Every quoted line for this RFQ, with its quotation's header (cancelled ones left out)."""
	sq = frappe.qb.DocType(SQ)
	item = frappe.qb.DocType("Supplier Quotation Item")
	return (
		frappe.qb.from_(item)
		.join(sq)
		.on(item.parent == sq.name)
		.select(
			item.name,
			item.parent,
			item.item_code,
			item.qty,
			item.stock_qty,
			item.ordered_qty,
			item.rate,
			item.base_rate,
			item.conversion_factor,
			item.uom,
			item.request_for_quotation_item,
			sq.supplier,
			sq.supplier_name,
			sq.docstatus,
			sq.status,
			sq.currency,
			sq.conversion_rate,
			sq.valid_till,
			sq.transaction_date,
			sq.creation,
		)
		.where((item.request_for_quotation == rfq_name) & (item.parenttype == SQ) & (sq.docstatus < 2))
		.orderby(item.idx)
		.run(as_dict=True)
	)


def _orders(sq_items):
	"""Purchase order lines (not cancelled) made from these quotation lines."""
	if not sq_items:
		return []
	return frappe.get_all(
		"Purchase Order Item",
		filters={"supplier_quotation_item": ["in", list(sq_items)], "docstatus": ["<", 2]},
		fields=["parent", "supplier_quotation_item", "stock_qty"],
		order_by="creation",
	)


def _rank(quotes):
	"""Lowest price(s) are best, the highest is worst; nothing to rank with fewer than two quotes."""
	prices = [flt(q.price, 4) for q in quotes.values()]
	low, high = (min(prices), max(prices)) if prices else (0, 0)
	best_key = None
	for key, quote in quotes.items():
		price = flt(quote.price, 4)
		quote.rank = ""
		if len(quotes) > 1 and price == low:
			quote.rank = "best"
		elif len(quotes) > 1 and price == high and high > low:
			quote.rank = "worst"
		if price == low and best_key is None:
			best_key = key
	return best_key, low


def build(rfq_name, include_drafts=True):
	"""The comparison for one submitted RFQ as a dict: suppliers, rows and summary."""
	if not isinstance(rfq_name, str) or not frappe.db.exists(RFQ, rfq_name):
		frappe.throw(_("Choose a Request for Quotation."))
	frappe.has_permission(RFQ, "read", rfq_name, throw=True)
	rfq = frappe.get_doc(RFQ, rfq_name)
	company_currency = frappe.get_cached_value("Company", rfq.company, "default_currency")
	today = getdate(nowdate())

	lines = _quotation_items(rfq.name)
	headers = {}
	for line in lines:
		if line.docstatus == 0 and not cint(include_drafts):
			continue
		current = headers.get(line.supplier)
		if not current or (line.transaction_date, line.creation) > (
			current.transaction_date,
			current.creation,
		):
			headers[line.supplier] = line

	suppliers = []
	for index, head in enumerate(
		sorted(headers.values(), key=lambda h: (h.supplier_name or h.supplier).lower())
	):
		suppliers.append(
			frappe._dict(
				key=f"s{index}",
				supplier=head.supplier,
				supplier_name=head.supplier_name or head.supplier,
				quotation=head.parent,
				docstatus=head.docstatus,
				status=head.status,
				currency=head.currency,
				conversion_rate=flt(head.conversion_rate) or 1,
				valid_till=head.valid_till,
				transaction_date=head.transaction_date,
				expired=bool(head.valid_till and getdate(head.valid_till) < today),
			)
		)
	by_quotation = {s.quotation: s for s in suppliers}

	# Match quotation lines to RFQ rows; old quotations without the row link match on a unique item code.
	rows_by_code = defaultdict(list)
	for row in rfq.items:
		rows_by_code[row.item_code].append(row.name)
	row_of = {}
	for line in lines:
		row = line.request_for_quotation_item
		if not row and len(rows_by_code.get(line.item_code, [])) == 1:
			row = rows_by_code[line.item_code][0]
		row_of[line.name] = row

	ordered = defaultdict(float)  # per RFQ row
	ordered_line = defaultdict(
		float
	)  # per quotation line, draft orders included (ERPNext counts only submitted)
	order_names = defaultdict(list)
	for po in _orders(row_of):
		row = row_of.get(po.supplier_quotation_item)
		ordered[row] += flt(po.stock_qty)
		ordered_line[po.supplier_quotation_item] += flt(po.stock_qty)
		if po.parent not in order_names[row]:
			order_names[row].append(po.parent)

	quoted = {}
	for line in lines:
		if line.parent in by_quotation and row_of.get(line.name) and flt(line.base_rate) > 0:
			quoted.setdefault((line.parent, row_of[line.name]), line)

	rows = []
	for row in rfq.items:
		factor = flt(row.conversion_factor) or 1
		requested = flt(row.qty)
		requested_stock = flt(row.stock_qty) or requested * factor
		quotes = {}
		for s in suppliers:
			line = quoted.get((s.quotation, row.name))
			if not line:
				continue
			line_factor = flt(line.conversion_factor) or 1
			quotes[s.key] = frappe._dict(
				quotation=s.quotation,
				sq_item=line.name,
				rate=flt(line.rate),
				uom=line.uom,
				currency=s.currency,
				conversion_rate=s.conversion_rate,
				# company currency, per RFQ unit
				price=flt(flt(line.base_rate) / line_factor * factor, 6),
				quoted_qty=flt(line.stock_qty) / factor,
				available=max(0.0, flt(line.stock_qty) - max(flt(line.ordered_qty), ordered_line[line.name]))
				/ factor,
			)
		best_key, low = _rank(quotes)
		rows.append(
			frappe._dict(
				rfq_item=row.name,
				idx=row.idx,
				item_code=row.item_code,
				item_name=row.item_name or row.item_code,
				uom=row.uom,
				conversion_factor=factor,
				warehouse=row.warehouse,
				schedule_date=row.schedule_date,
				requested=requested,
				ordered=flt(ordered[row.name] / factor, 6),
				remaining=flt(max(0.0, requested_stock - ordered[row.name]) / factor, 6),
				orders=order_names[row.name],
				quotes=quotes,
				best_key=best_key,
				lowest=low if quotes else None,
			)
		)

	summary = {}
	for s in suppliers:
		mine = [r for r in rows if s.key in r.quotes]
		summary[s.key] = frappe._dict(
			total=sum(r.quotes[s.key].price * r.requested for r in mine),
			quoted=len(mine),
			wins=sum(1 for r in mine if r.quotes[s.key].rank == "best" or len(r.quotes) == 1),
			complete=len(mine) == len(rows),
		)
	# Rank the columns: suppliers who quoted every item first, cheapest total first; then part
	# quotes by how many items they cover, then total.
	suppliers.sort(key=lambda s: (-summary[s.key].quoted, summary[s.key].total))
	for position, s in enumerate(suppliers):
		s.rank = position + 1
	complete = [s for s in suppliers if summary[s.key].complete]
	best_single = min(complete, key=lambda s: summary[s.key].total) if complete else None
	most_wins = max(suppliers, key=lambda s: summary[s.key].wins) if suppliers else None
	quoted_rows = [r for r in rows if r.quotes]
	best_mix = sum(r.lowest * r.requested for r in quoted_rows)

	return frappe._dict(
		rfq=rfq.name,
		company=rfq.company,
		company_currency=company_currency,
		transaction_date=rfq.transaction_date,
		invited=len(rfq.suppliers),
		suppliers=suppliers,
		rows=rows,
		summary=summary,
		best_single=best_single.key if best_single else None,
		most_wins=most_wins.key if most_wins and summary[most_wins.key].wins else None,
		best_mix=best_mix,
		best_mix_rows=len(quoted_rows),
	)


# ------------------------------------------------------------------ purchase orders


def _selected(matrix, selections):
	"""Check the browser's picks against the matrix rebuilt on the server."""
	if isinstance(selections, str):
		selections = frappe.parse_json(selections)
	if not isinstance(selections, list) or not selections:
		frappe.throw(_("Tick at least one price to order."))
	rows = {r.rfq_item: r for r in matrix.rows}
	suppliers = {s.key: s for s in matrix.suppliers}
	picks, seen = [], set()
	for pick in selections:
		if not isinstance(pick, dict):
			frappe.throw(_("Invalid selection."))
		row = rows.get(pick.get("rfq_item"))
		quote = row.quotes.get(pick.get("supplier_key")) if row else None
		if not quote or quote.sq_item != pick.get("sq_item"):
			frappe.throw(
				_("The quotations changed since you opened the report. Refresh it and choose again.")
			)
		# An item may be split between suppliers, but each supplier appears once per item.
		if (row.rfq_item, pick["supplier_key"]) in seen:
			frappe.throw(
				_("Row {0} ({1}): {2} is chosen twice.").format(
					row.idx, row.item_code, suppliers[pick["supplier_key"]].supplier_name
				)
			)
		seen.add((row.rfq_item, pick["supplier_key"]))
		qty = flt(pick.get("qty"))
		if qty <= 0:
			frappe.throw(_("Row {0} ({1}): enter a quantity above zero.").format(row.idx, row.item_code))
		supplier = suppliers[pick["supplier_key"]]
		picks.append(frappe._dict(row=row, quote=quote, supplier=supplier, qty=qty))
	return picks


def _ready_quotations(picks):
	"""Expired quotations cannot be ordered; drafts are submitted first (ERPNext orders only from submitted ones)."""
	quotations = {p.supplier.quotation: p.supplier for p in picks}
	for name, supplier in quotations.items():
		if supplier.expired:
			frappe.throw(
				_("Quotation {0} from {1} expired on {2}.").format(
					name, supplier.supplier_name, frappe.format(supplier.valid_till, "Date")
				)
			)
	drafts = [name for name, supplier in quotations.items() if supplier.docstatus == 0]
	if drafts and frappe.get_all("Workflow", filters={"document_type": SQ, "is_active": 1}, limit=1):
		frappe.throw(
			_("Approve these draft quotations through their workflow first: {0}").format(", ".join(drafts))
		)
	for name in drafts:
		doc = frappe.get_doc(SQ, name)
		doc.submit()  # checks the user's submit permission
	return list(quotations)


def _add_dropped_lines(po, quotation, lines):
	if not lines:
		return
	from frappe.model.mapper import map_child_doc

	table_map = {
		"doctype": "Purchase Order Item",
		"field_map": {
			"name": "supplier_quotation_item",
			"parent": "supplier_quotation",
			"material_request": "material_request",
			"material_request_item": "material_request_item",
			"sales_order": "sales_order",
		},
	}
	source = frappe.get_doc(SQ, quotation)
	for line in source.items:
		if line.name in lines:
			map_child_doc(line, po, table_map, source)  # appends to po.items


def _make_order(quotation, picks):
	from erpnext.buying.doctype.supplier_quotation.supplier_quotation import make_purchase_order

	by_line = {p.quote.sq_item: p for p in picks}
	po = make_purchase_order(quotation, args={"filtered_children": list(by_line)})
	# ERPNext leaves out quotation lines that are already fully ordered. Any quantity may be ordered
	# from any quotation, so map those lines in as well.
	_add_dropped_lines(po, quotation, set(by_line) - {item.supplier_quotation_item for item in po.items})
	today = getdate(nowdate())
	po.transaction_date = nowdate()
	for item in po.items:
		pick = by_line[item.supplier_quotation_item]
		factor = flt(item.conversion_factor) or 1
		item.qty = flt(pick.qty * pick.row.conversion_factor / factor, 6)
		item.stock_qty = flt(item.qty * factor, 6)
		item.schedule_date = max(today, getdate(pick.row.schedule_date or today))
		item.warehouse = item.warehouse or pick.row.warehouse
	po.schedule_date = min(item.schedule_date for item in po.items)
	po.run_method("calculate_taxes_and_totals")
	po.insert()
	return po


@frappe.whitelist(methods=["POST"])
def create_purchase_orders(request_for_quotation, selections, reason=None, include_drafts=1):
	"""One draft purchase order per chosen quotation, each with a PDF snapshot of the comparison."""
	frappe.has_permission("Purchase Order", "create", throw=True)
	matrix = build(request_for_quotation, include_drafts)
	picks = _selected(matrix, selections)
	reason = (reason or "").strip()
	if not reason and any(p.quote.rank != "best" and len(p.row.quotes) > 1 for p in picks):
		frappe.throw(
			_("Some items are not ordered at the lowest price. Give the reason for choosing these suppliers.")
		)

	quotations = _ready_quotations(picks)
	orders = []
	for quotation in quotations:
		mine = [p for p in picks if p.supplier.quotation == quotation]
		po = _make_order(quotation, mine)
		for p in mine:
			p.purchase_order = po.name
		orders.append(po)

	content, extension = snapshot(matrix, picks, reason, orders)
	file_name = frappe.scrub(f"quotation_comparison_{matrix.rfq}") + extension
	for po in orders:
		frappe.get_doc(
			{
				"doctype": "File",
				"file_name": file_name,
				"attached_to_doctype": "Purchase Order",
				"attached_to_name": po.name,
				"is_private": 1,
				"content": content,
			}
		).insert(ignore_permissions=True)
		note = _("Supplier chosen from the quotation comparison for {0}; the comparison is attached.").format(
			matrix.rfq
		)
		if reason:
			note += "<br>" + _("Reason: {0}").format(frappe.utils.escape_html(reason))
		po.add_comment("Comment", note)

	return [
		{
			"name": po.name,
			"supplier": po.supplier,
			"supplier_name": po.supplier_name,
			"items": len(po.items),
			"grand_total": fmt_money(po.grand_total, currency=po.currency),
		}
		for po in orders
	]


# ------------------------------------------------------------------ snapshot


def snapshot_context(matrix, picks, reason, orders):
	money = lambda value: fmt_money(value, currency=matrix.company_currency)  # noqa: E731
	# "rfq_item|supplier_key" → pick, and the total being ordered per item (an item may be split)
	chosen = {f"{p.row.rfq_item}|{p.supplier.key}": p for p in picks}
	ordering = defaultdict(float)
	for p in picks:
		ordering[p.row.rfq_item] += p.qty
	order_of = {po.supplier: po for po in orders}
	not_lowest = []
	for p in picks:
		if len(p.row.quotes) > 1 and p.quote.rank != "best":
			low_key = p.row.best_key
			low_supplier = next(s for s in matrix.suppliers if s.key == low_key)
			not_lowest.append(
				frappe._dict(
					row=p.row,
					qty=p.qty,
					chosen=p.supplier.supplier_name,
					chosen_price=money(p.quote.price),
					lowest=low_supplier.supplier_name,
					lowest_price=money(p.row.lowest),
					extra=money((p.quote.price - p.row.lowest) * p.qty),
				)
			)
	selected_total = sum(p.quote.price * p.qty for p in picks)
	lowest_total = sum(p.row.lowest * p.qty for p in picks)
	per_order = []
	for s in matrix.suppliers:
		mine = [p for p in picks if p.supplier.key == s.key]
		if mine:
			per_order.append(
				frappe._dict(
					supplier=s,
					order=order_of.get(s.supplier),
					item_count=len(mine),
					total=money(sum(p.quote.price * p.qty for p in mine)),
				)
			)
	return {
		"m": matrix,
		"chosen": chosen,
		"ordering": ordering,
		"money": money,
		"fmt_qty": lambda value: frappe.format(value, "Float"),
		"fmt_date": lambda value: frappe.format(value, "Date") if value else "—",
		"reason": reason,
		"not_lowest": not_lowest,
		"per_order": per_order,
		"selected_total": money(selected_total),
		"lowest_total": money(lowest_total),
		"difference": money(selected_total - lowest_total),
		"generated_by": frappe.utils.get_fullname(frappe.session.user),
		"generated_on": frappe.format(now_datetime(), "Datetime"),
	}


def snapshot(matrix, picks, reason, orders):
	"""The comparison as the buyer chose from it: PDF, or HTML if the PDF renderer is unavailable."""
	html = frappe.render_template(SNAPSHOT_TEMPLATE, snapshot_context(matrix, picks, reason, orders))
	try:
		from frappe.utils.pdf import get_pdf

		options = {"orientation": "Landscape" if len(matrix.suppliers) > 2 else "Portrait"}
		# smart shrinking scales a wide supplier matrix to the page instead of cutting it off
		return get_pdf(html, options, smart_shrinking=True), ".pdf"
	except Exception:
		frappe.log_error(title="Quotation comparison snapshot PDF failed")
		frappe.clear_messages()
		return html.encode(), ".html"
