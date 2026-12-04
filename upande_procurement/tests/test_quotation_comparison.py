# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt
"""The supplier quotation comparison report and the purchase orders it creates.

Builds its own items, suppliers, RFQ and quotations inside a transaction that is rolled back:

    bench --site <site> run-tests --app upande_procurement --module upande_procurement.tests.test_quotation_comparison --skip-before-tests
"""

from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import add_days, nowdate

from upande_procurement.purchasing import comparison
from upande_procurement.supplier_portal.report.supplier_quotation_comparison_view import (
	supplier_quotation_comparison_view as report,
)

PREFIX = "_UP Compare Test"


def fake_pdf():
	"""A small valid PDF (Frappe opens every uploaded PDF), without running the PDF renderer."""
	from io import BytesIO

	from pypdf import PdfWriter

	writer = PdfWriter()
	writer.add_blank_page(width=200, height=200)
	out = BytesIO()
	writer.write(out)
	return out.getvalue()


class TestQuotationComparison(IntegrationTestCase):
	def setUp(self):
		frappe.set_user("Administrator")
		company = frappe.get_all("Company", pluck="name", order_by="creation", limit=1)
		if not company:
			self.skipTest("Needs at least one Company")
		self.company = company[0]
		self.currency = frappe.get_cached_value("Company", self.company, "default_currency")
		self.uom = (
			"Nos" if frappe.db.exists("UOM", "Nos") else frappe.get_all("UOM", pluck="name", limit=1)[0]
		)
		self.items = [self.make_item("A"), self.make_item("B")]
		self.cheap = self.make_supplier("Cheap")
		self.dear = self.make_supplier("Dear")
		self.late = self.make_supplier("Late")  # invited, has not quoted yet
		self.rfq = self.make_rfq([self.cheap, self.dear, self.late])
		# Cheap wins item A, Dear wins item B; Cheap is lowest overall.
		self.sq_cheap = self.make_quotation(self.cheap, (100, 60))
		self.sq_dear = self.make_quotation(self.dear, (150, 50))

	def tearDown(self):
		frappe.set_user("Administrator")
		frappe.db.rollback()

	# ---------------------------------------------------------------- fixtures

	def make_item(self, suffix):
		code = f"{PREFIX} Item {suffix}"
		if not frappe.db.exists("Item", code):
			group = frappe.db.get_value("Item Group", {"is_group": 0}) or frappe.db.get_value(
				"Item Group", {}
			)
			frappe.get_doc(
				{
					"doctype": "Item",
					"item_code": code,
					"item_name": code,
					"item_group": group,
					"stock_uom": self.uom,
					"is_stock_item": 0,
				}
			).insert(ignore_mandatory=True)
		return code

	def make_supplier(self, suffix):
		group = frappe.db.get_value("Supplier Group", {"is_group": 0}) or frappe.db.get_value(
			"Supplier Group", {}
		)
		return (
			frappe.get_doc(
				{
					"doctype": "Supplier",
					"supplier_name": f"{PREFIX} {suffix}",
					"supplier_group": group,
					"default_currency": self.currency,
				}
			)
			.insert(ignore_mandatory=True)
			.name
		)

	def make_rfq(self, suppliers):
		schedule_date = add_days(nowdate(), 7)
		rfq = frappe.get_doc(
			{
				"doctype": "Request for Quotation",
				"company": self.company,
				"transaction_date": nowdate(),
				"schedule_date": schedule_date,
				"message_for_supplier": "Please quote.",
				"suppliers": [{"supplier": s, "send_email": 0} for s in suppliers],
				"items": [
					{
						"item_code": code,
						"qty": qty,
						"uom": self.uom,
						"stock_uom": self.uom,
						"conversion_factor": 1,
						"schedule_date": schedule_date,
					}
					for code, qty in zip(self.items, (10, 4), strict=True)
				],
			}
		)
		rfq.insert()
		rfq.submit()
		return rfq

	def make_quotation(self, supplier, rates, submit=True, qtys=(10, 4)):
		sq = frappe.get_doc(
			{
				"doctype": "Supplier Quotation",
				"supplier": supplier,
				"company": self.company,
				"transaction_date": nowdate(),
				"valid_till": add_days(nowdate(), 30),
				"currency": self.currency,
				"conversion_rate": 1,
				"items": [
					{
						"item_code": row.item_code,
						"qty": qty,
						"rate": rate,
						"uom": self.uom,
						"conversion_factor": 1,
						"request_for_quotation": self.rfq.name,
						"request_for_quotation_item": row.name,
					}
					for row, rate, qty in zip(self.rfq.items, rates, qtys, strict=True)
					if rate is not None  # None: item not quoted
				],
			}
		)
		sq.flags.ignore_mandatory = True  # client sites often add their own mandatory fields
		sq.insert()
		if submit:
			sq.submit()
		return sq.name

	def key(self, matrix, supplier):
		return next(s.key for s in matrix.suppliers if s.supplier == supplier)

	def selection(self, matrix, item, supplier, qty):
		row = next(r for r in matrix.rows if r.item_code == item)
		key = self.key(matrix, supplier)
		return {"rfq_item": row.rfq_item, "supplier_key": key, "sq_item": row.quotes[key].sq_item, "qty": qty}

	def order(self, selections, reason=None, **kwargs):
		with patch("frappe.utils.pdf.get_pdf", return_value=fake_pdf()):
			return comparison.create_purchase_orders(self.rfq.name, selections, reason=reason, **kwargs)

	# ------------------------------------------------------------------ matrix

	def test_prices_are_ranked_per_item_and_suppliers_summarised(self):
		m = comparison.build(self.rfq.name)
		cheap, dear = self.key(m, self.cheap), self.key(m, self.dear)
		a, b = m.rows
		self.assertEqual((a.quotes[cheap].rank, a.quotes[dear].rank), ("best", "worst"))
		self.assertEqual((b.quotes[cheap].rank, b.quotes[dear].rank), ("worst", "best"))
		self.assertEqual(m.summary[cheap].total, 100 * 10 + 60 * 4)
		self.assertEqual(m.summary[dear].total, 150 * 10 + 50 * 4)
		self.assertEqual(m.best_single, cheap)
		self.assertEqual(m.best_mix, 100 * 10 + 50 * 4)
		self.assertEqual((m.summary[cheap].wins, m.summary[dear].wins), (1, 1))

	def test_suppliers_are_ranked_best_price_first_part_quotes_last(self):
		# Late quotes only item A, at the lowest price of all: still ranked after the full quotes.
		self.make_quotation(self.late, (10, None))
		m = comparison.build(self.rfq.name)
		self.assertEqual([s.supplier for s in m.suppliers], [self.cheap, self.dear, self.late])
		columns = report.execute({"request_for_quotation": self.rfq.name})[0]
		self.assertEqual(
			[c["fieldname"] for c in columns[:5]], ["requested", "qty", "item_code", "item_name", "uom"]
		)
		self.assertEqual(columns[5]["label"], frappe.db.get_value("Supplier", self.cheap, "supplier_name"))

	def test_latest_quotation_per_supplier_is_compared(self):
		newer = self.make_quotation(self.cheap, (90, 55))
		m = comparison.build(self.rfq.name)
		self.assertEqual(len(m.suppliers), 2)
		self.assertEqual(next(s for s in m.suppliers if s.supplier == self.cheap).quotation, newer)

	def test_zero_rate_lines_count_as_not_quoted(self):
		frappe.db.set_value(
			"Supplier Quotation Item",
			{"parent": self.sq_dear, "item_code": self.items[1]},
			{"rate": 0, "base_rate": 0},
		)
		m = comparison.build(self.rfq.name)
		self.assertNotIn(self.key(m, self.dear), m.rows[1].quotes)
		self.assertFalse(m.summary[self.key(m, self.dear)].complete)

	def test_draft_quotations_can_be_left_out(self):
		self.make_quotation(self.late, (80, 40), submit=False)
		self.assertEqual(len(comparison.build(self.rfq.name).suppliers), 3)
		self.assertEqual(len(comparison.build(self.rfq.name, include_drafts=0).suppliers), 2)

	def test_report_returns_a_column_per_supplier_and_summary_rows(self):
		columns, data, _message, _chart, summary = report.execute({"request_for_quotation": self.rfq.name})
		supplier_columns = [c for c in columns if c["fieldname"].startswith("s") and "quotation" in c]
		self.assertEqual(len(supplier_columns), 2)
		qty = next(c for c in columns if c["fieldname"] == "qty")
		self.assertFalse(qty.get("editable"))  # read-only: the total of the ticked quantities
		first = data[0]
		self.assertEqual((first["qty"], first["to_order"]), (0, 10))
		self.assertEqual([d["row_type"] for d in data[-3:]], ["total", "quoted", "wins"])
		self.assertTrue(summary)

	# ---------------------------------------------------------- purchase orders

	def test_lowest_prices_become_one_order_per_supplier_with_snapshot(self):
		m = comparison.build(self.rfq.name)
		orders = self.order(
			[
				self.selection(m, self.items[0], self.cheap, 7),  # quantity changed from 10
				self.selection(m, self.items[1], self.dear, 4),
			]
		)
		self.assertEqual(len(orders), 2)
		by_supplier = {o["supplier"]: frappe.get_doc("Purchase Order", o["name"]) for o in orders}
		cheap_po = by_supplier[self.cheap]
		self.assertEqual(cheap_po.docstatus, 0)
		self.assertEqual([(i.item_code, i.qty, i.rate) for i in cheap_po.items], [(self.items[0], 7, 100)])
		self.assertEqual(cheap_po.items[0].supplier_quotation, self.sq_cheap)
		for po in by_supplier.values():
			files = frappe.get_all(
				"File",
				filters={"attached_to_doctype": "Purchase Order", "attached_to_name": po.name},
				fields=["file_name", "is_private"],
			)
			self.assertEqual(len(files), 1)
			self.assertTrue(files[0].file_name.endswith(".pdf"))
			self.assertTrue(files[0].is_private)
			self.assertTrue(
				frappe.db.exists("Comment", {"reference_name": po.name, "comment_type": "Comment"})
			)

	def test_not_lowest_price_needs_a_reason(self):
		m = comparison.build(self.rfq.name)
		pick = [self.selection(m, self.items[0], self.dear, 10)]
		self.assertRaises(frappe.ValidationError, self.order, pick)
		orders = self.order(pick, reason="Dear delivers next week; Cheap is out of stock.")
		comment = frappe.db.get_value(
			"Comment", {"reference_name": orders[0]["name"], "comment_type": "Comment"}, "content"
		)
		self.assertIn("Cheap is out of stock", comment)

	def test_one_item_can_be_split_between_suppliers(self):
		m = comparison.build(self.rfq.name)
		split = [
			self.selection(m, self.items[0], self.cheap, 1),
			self.selection(m, self.items[0], self.dear, 2),  # the dearer supplier: needs a reason
		]
		self.assertRaises(frappe.ValidationError, self.order, split)
		orders = self.order(split, reason="Cheap can only deliver one this week.")
		lines = {
			o["supplier"]: [
				(i.item_code, i.qty, i.rate) for i in frappe.get_doc("Purchase Order", o["name"]).items
			]
			for o in orders
		}
		self.assertEqual(lines, {self.cheap: [(self.items[0], 1, 100)], self.dear: [(self.items[0], 2, 150)]})
		picks = comparison._selected(m, split)
		html = frappe.render_template(
			comparison.SNAPSHOT_TEMPLATE, comparison.snapshot_context(m, picks, "split", [])
		)
		self.assertEqual(html.count("&#10003;"), 2)

	def test_can_order_more_than_was_quoted(self):
		m = comparison.build(self.rfq.name)
		po = self.order([self.selection(m, self.items[0], self.cheap, 25)])[0]["name"]
		self.assertEqual(frappe.get_doc("Purchase Order", po).items[0].qty, 25)

	def test_ordered_quantity_reduces_what_is_left(self):
		m = comparison.build(self.rfq.name)
		self.order([self.selection(m, self.items[0], self.cheap, 6)])
		m = comparison.build(self.rfq.name)
		row = m.rows[0]
		self.assertEqual((row.ordered, row.remaining), (6, 4))
		self.assertEqual(row.quotes[self.key(m, self.cheap)].available, 4)
		self.assertTrue(row.orders)
		# no limit: a second order may go past what was quoted
		po = self.order([self.selection(m, self.items[0], self.cheap, 5)])[0]["name"]
		self.assertEqual(frappe.get_doc("Purchase Order", po).items[0].qty, 5)

	def test_fully_ordered_line_can_be_ordered_again(self):
		m = comparison.build(self.rfq.name)
		first = self.order([self.selection(m, self.items[0], self.cheap, 10)])[0]["name"]
		frappe.get_doc("Purchase Order", first).submit()  # ERPNext now counts the line as fully ordered
		m = comparison.build(self.rfq.name)
		self.assertEqual(m.rows[0].quotes[self.key(m, self.cheap)].available, 0)
		po = frappe.get_doc(
			"Purchase Order", self.order([self.selection(m, self.items[0], self.cheap, 3)])[0]["name"]
		)
		self.assertEqual([(d.item_code, d.qty) for d in po.items], [(self.items[0], 3)])
		self.assertTrue(po.items[0].supplier_quotation_item)

	def test_tampered_or_duplicate_selections_are_refused(self):
		m = comparison.build(self.rfq.name)
		good = self.selection(m, self.items[0], self.cheap, 5)
		for bad in (
			[dict(good, sq_item="not-a-line")],
			[dict(good, supplier_key="s9")],
			[dict(good, qty=0)],
			[good, dict(good, qty=1)],  # same supplier twice for one item
			[],
		):
			self.assertRaises(frappe.ValidationError, self.order, bad, "reason")

	def test_draft_quotation_is_submitted_when_ordered(self):
		draft = self.make_quotation(self.late, (10, 5), submit=False)
		m = comparison.build(self.rfq.name)
		self.order([self.selection(m, self.items[0], self.late, 10)])
		self.assertEqual(frappe.db.get_value("Supplier Quotation", draft, "docstatus"), 1)

	def test_expired_quotation_cannot_be_ordered(self):
		frappe.db.set_value("Supplier Quotation", self.sq_cheap, "valid_till", add_days(nowdate(), -1))
		m = comparison.build(self.rfq.name)
		self.assertRaises(
			frappe.ValidationError, self.order, [self.selection(m, self.items[0], self.cheap, 5)]
		)

	def test_snapshot_shows_choice_and_escapes_text(self):
		m = comparison.build(self.rfq.name)
		picks = comparison._selected(m, [self.selection(m, self.items[1], self.cheap, 4)])
		html = frappe.render_template(
			comparison.SNAPSHOT_TEMPLATE,
			comparison.snapshot_context(m, picks, "<script>x</script> faster delivery", []),
		)
		self.assertIn("faster delivery", html)
		self.assertNotIn("<script>x</script>", html)
		self.assertIn(self.rfq.name, html)
		self.assertIn("Items not ordered at the lowest price", html)
