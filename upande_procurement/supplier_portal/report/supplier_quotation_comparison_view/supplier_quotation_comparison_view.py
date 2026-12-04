# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt
"""Items down, suppliers across: the quotations received for one RFQ, side by side.

The browser adds the tick boxes and a quantity per ticked price; "Create Purchase Orders" sends the
ticks to upande_procurement.purchasing.comparison.create_purchase_orders.
"""

import frappe
from frappe import _
from frappe.utils import flt

from upande_procurement.purchasing.comparison import build


def execute(filters=None):
	filters = frappe._dict(filters or {})
	if not filters.get("request_for_quotation"):
		return [], []
	matrix = build(filters.request_for_quotation, filters.get("include_drafts", 1))
	return columns(matrix), data(matrix), message(matrix), None, report_summary(matrix)


def _supplier_label(matrix, supplier):
	notes = []
	if supplier.currency != matrix.company_currency:
		notes.append(supplier.currency)
	if supplier.docstatus == 0:
		notes.append(_("Draft"))
	if supplier.expired:
		notes.append(_("Expired"))
	return supplier.supplier_name + (f" ({', '.join(notes)})" if notes else "")


def columns(matrix):
	cols = [
		{"fieldname": "requested", "label": _("Requested"), "fieldtype": "Float", "width": 100},
		# read-only: the total of the quantities ticked across suppliers (filled in by the report script)
		{"fieldname": "qty", "label": _("Qty to order"), "fieldtype": "Float", "width": 120},
		{
			"fieldname": "item_code",
			"label": _("Item Code"),
			"fieldtype": "Link",
			"options": "Item",
			"width": 120,
		},
		{"fieldname": "item_name", "label": _("Item Name"), "fieldtype": "Data", "width": 220},
		{"fieldname": "uom", "label": _("UOM"), "fieldtype": "Link", "options": "UOM", "width": 70},
	]
	for s in matrix.suppliers:
		cols.append(
			{
				"fieldname": s.key,
				"label": _supplier_label(matrix, s),
				"fieldtype": "Currency",
				"options": "company_currency",
				"width": 200,
				# read by the report script
				"supplier": s.supplier,
				"quotation": s.quotation,
				"draft": s.docstatus == 0,
				"expired": s.expired,
			}
		)
	cols.append({"fieldname": "orders", "label": _("Already ordered"), "fieldtype": "Data", "width": 190})
	return cols


def data(matrix):
	out = []
	for r in matrix.rows:
		row = {
			"row_type": "item",
			"rfq_item": r.rfq_item,
			"idx": r.idx,
			"qty": 0,
			"to_order": r.remaining,  # requested less what is already on purchase orders
			"requested": r.requested,
			"uom": r.uom,
			"item_code": r.item_code,
			"item_name": r.item_name,
			"company_currency": matrix.company_currency,
			"quotes": r.quotes,
			"best_key": r.best_key,
			"lowest": r.lowest,
			"ordered": r.ordered,
			"orders": ", ".join(r.orders),
		}
		for key, quote in r.quotes.items():
			row[key] = quote.price
		out.append(row)

	totals = {
		"row_type": "total",
		"item_name": _("Total at requested qty"),
		"company_currency": matrix.company_currency,
	}
	quoted = {"row_type": "quoted", "item_name": _("Items quoted")}
	wins = {"row_type": "wins", "item_name": _("Lowest prices")}
	flags = {}
	for s in matrix.suppliers:
		summary = matrix.summary[s.key]
		totals[s.key] = summary.total
		quoted[s.key] = f"{summary.quoted} / {len(matrix.rows)}"
		wins[s.key] = summary.wins
		flags[s.key] = {
			"complete": summary.complete,
			"best_single": matrix.best_single == s.key,
			"most_wins": matrix.most_wins == s.key,
		}
	for summary_row in (totals, quoted, wins):
		summary_row["flags"] = flags
	return [*out, totals, quoted, wins]


def message(matrix):
	if not matrix.suppliers:
		return _("No quotations have been received for {0} yet.").format(matrix.rfq)
	return (
		'<span class="indicator green">{0}</span>&nbsp;&nbsp;'
		'<span class="indicator red">{1}</span>&nbsp;&nbsp;'
		'<span class="indicator blue">{2}</span>&nbsp;&nbsp;'
		'<span class="text-muted">{3}</span>'
	).format(
		_("Lowest price"),
		_("Highest price"),
		_("Chosen"),
		_(
			"Prices per RFQ unit in {0}. Tick a price and enter how many to order from that supplier; an item can be split between suppliers. Qty to order adds up what you ticked. Then Create Purchase Orders."
		).format(matrix.company_currency),
	)


def report_summary(matrix):
	if not matrix.suppliers:
		return []
	names = {s.key: s.supplier_name for s in matrix.suppliers}
	cards = [
		{
			"value": f"{len(matrix.suppliers)} / {matrix.invited}",
			"label": _("Quotations received / invited"),
			"datatype": "Data",
		}
	]
	if matrix.best_single:
		cards += [
			{
				"value": names[matrix.best_single],
				"label": _("Best single supplier (all items)"),
				"datatype": "Data",
				"indicator": "Green",
			},
			{
				"value": matrix.summary[matrix.best_single].total,
				"label": _("Best single supplier total"),
				"datatype": "Currency",
				"currency": matrix.company_currency,
			},
		]
	cards.append(
		{
			"value": matrix.best_mix,
			"label": _("Lowest price per item ({0} of {1} items)").format(
				matrix.best_mix_rows, len(matrix.rows)
			),
			"datatype": "Currency",
			"currency": matrix.company_currency,
			"indicator": "Green",
		}
	)
	saving = matrix.summary[matrix.best_single].total - matrix.best_mix if matrix.best_single else 0
	if matrix.best_mix_rows == len(matrix.rows) and flt(saving, 2) > 0:
		cards.append(
			{
				"value": saving,
				"label": _("Saving by splitting the order"),
				"datatype": "Currency",
				"currency": matrix.company_currency,
				"indicator": "Blue",
			}
		)
	return cards
