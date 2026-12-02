# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt
"""End-to-end checks for the supplier portal.

Every test builds its own company-independent data (items, suppliers, portal users, a
submitted RFQ) inside a transaction that is rolled back afterwards, so the suite can be
run on a client site before the portal is enabled:

    bench --site <site> run-tests --app upande_procurement --skip-before-tests
"""

import json

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import add_days, nowdate

from upande_procurement.supplier_portal import api, quotation, status
from upande_procurement.supplier_portal.access import has_app_permission
from upande_procurement.supplier_portal.renderer import portal_page_for
from upande_procurement.supplier_portal.utils import CLOSED_FIELD, RESPONSE_DOCTYPE

PREFIX = "_UP Portal Test"


class TestSupplierPortal(IntegrationTestCase):
	def setUp(self):
		frappe.set_user("Administrator")
		self.company = frappe.get_all("Company", pluck="name", order_by="creation", limit=1)
		if not self.company:
			self.skipTest("Needs at least one Company")
		self.company = self.company[0]
		self.company_currency = frappe.get_cached_value("Company", self.company, "default_currency")
		self.set_portal(enabled=1)
		self.uom = (
			"Nos" if frappe.db.exists("UOM", "Nos") else frappe.get_all("UOM", pluck="name", limit=1)[0]
		)
		self.items = [self.make_item("A"), self.make_item("B")]
		self.supplier, self.user = self.make_supplier("1")
		self.other_supplier, self.other_user = self.make_supplier("2")
		self.uninvited_supplier, self.uninvited_user = self.make_supplier("3")
		self.rfq = self.make_rfq([self.supplier, self.other_supplier])

	def tearDown(self):
		frappe.set_user("Administrator")
		frappe.db.rollback()

	# ---------------------------------------------------------------- fixtures

	def set_portal(self, enabled):
		settings = frappe.get_single("Supplier Portal Settings")
		settings.enabled = enabled
		settings.closing_time = "23:59:59"
		settings.track_opened_from = add_days(nowdate(), -30)
		settings.save()

	def make_item(self, suffix):
		code = f"{PREFIX} Item {suffix}"
		if frappe.db.exists("Item", code):
			return code
		group = frappe.db.get_value("Item Group", {"is_group": 0}) or frappe.db.get_value("Item Group", {})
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
		email = f"up-portal-test-{suffix}@example.com"
		if not frappe.db.exists("User", email):
			frappe.get_doc(
				{
					"doctype": "User",
					"email": email,
					"first_name": f"{PREFIX} {suffix}",
					"user_type": "Website User",
					"send_welcome_email": 0,
				}
			).insert()
		group = frappe.db.get_value("Supplier Group", {"is_group": 0}) or frappe.db.get_value(
			"Supplier Group", {}
		)
		supplier = frappe.get_doc(
			{
				"doctype": "Supplier",
				"supplier_name": f"{PREFIX} Supplier {suffix}",
				"supplier_group": group,
				"default_currency": self.company_currency,
				"portal_users": [{"user": email}],
			}
		).insert(ignore_mandatory=True)  # client sites often add their own mandatory fields
		return supplier.name, email

	def make_rfq(self, suppliers, schedule_date=None):
		schedule_date = schedule_date or add_days(nowdate(), 7)
		rfq = frappe.get_doc(
			{
				"doctype": "Request for Quotation",
				"company": self.company,
				"transaction_date": nowdate(),
				"schedule_date": schedule_date,
				"subject": f"{PREFIX} RFQ",
				"message_for_supplier": "Please quote.",
				"suppliers": [{"supplier": supplier, "send_email": 0} for supplier in suppliers],
				"items": [
					{
						"item_code": code,
						"qty": qty,
						"uom": self.uom,
						"stock_uom": self.uom,
						"conversion_factor": 1,
						"schedule_date": schedule_date,
					}
					for code, qty in zip(self.items, (10, 5), strict=True)
				],
			}
		)
		rfq.insert()
		rfq.submit()
		return rfq

	def body(self, rfq=None, supplier=None, rows=None, **header):
		rfq = rfq or self.rfq
		rows = rows or [(10, 100), (5, 40)]
		return {
			"name": rfq.name,
			"supplier": supplier or self.supplier,
			"currency": header.get("currency", self.company_currency),
			"conversion_rate": header.get("conversion_rate", 1),
			"quotation_number": header.get("quotation_number", "T-001"),
			"terms": header.get("terms", "Delivery in 3 days"),
			"items": [
				{"name": row.name, "qty": qty, "rate": rate}
				for row, (qty, rate) in zip(rfq.items, rows, strict=True)
			],
		}

	def submit(self, body):
		"""Save, review and send as the current user; returns the send result."""
		saved = api.save_draft(json.dumps(body), 0)
		reviewed = api.review_response(json.dumps(body), saved["revision"])
		return api.send_response(body["name"], body["supplier"], reviewed["revision"])

	# ------------------------------------------------------------------ access

	def test_portal_user_gets_supplier_role_and_portal_landing(self):
		self.assertIn("Supplier", frappe.get_roles(self.user))
		self.assertEqual(frappe.db.get_value("User", self.user, "default_app"), "upande_procurement")
		frappe.set_user(self.user)
		self.assertTrue(has_app_permission())
		frappe.set_user("Administrator")
		self.assertFalse(has_app_permission())

	def test_supplier_cannot_act_for_another_supplier(self):
		frappe.set_user(self.user)
		self.assertEqual(api._authorize(self.rfq.name, self.supplier).name, self.rfq.name)
		self.assertRaises(frappe.PermissionError, api._authorize, self.rfq.name, self.other_supplier)

	def test_uninvited_supplier_is_refused(self):
		frappe.set_user(self.uninvited_user)
		self.assertRaises(frappe.PermissionError, api._authorize, self.rfq.name, self.uninvited_supplier)

	def test_inbox_lists_only_own_rfqs(self):
		frappe.set_user(self.user)
		rows, _more = status.get_rfq_rows(txt=self.rfq.name)
		self.assertEqual({(row.name, row.supplier) for row in rows}, {(self.rfq.name, self.supplier)})

	def test_native_make_quotation_is_blocked_for_portal_suppliers(self):
		frappe.set_user(self.user)
		self.assertRaises(
			frappe.PermissionError, quotation.native_create_supplier_quotation, json.dumps(self.body())
		)

	def test_pages_fall_back_to_erpnext_when_disabled(self):
		frappe.set_user(self.user)
		self.assertEqual(portal_page_for("Request for Quotation"), "supplier_portal/rfqs")
		frappe.set_user("Administrator")
		self.set_portal(enabled=0)
		frappe.set_user(self.user)
		self.assertIsNone(portal_page_for("Request for Quotation"))

	# ----------------------------------------------------------- quote flow

	def test_partial_quote_creates_draft_supplier_quotation(self):
		frappe.set_user(self.user)
		result = self.submit(self.body(rows=[(6, 100), (0, None)]))
		self.assertFalse(result["already_sent"])
		sq = frappe.get_doc("Supplier Quotation", result["quotation"])
		self.assertEqual(sq.docstatus, 0)
		self.assertEqual(sq.supplier, self.supplier)
		self.assertEqual(sq.owner, self.user)
		self.assertEqual(sq.quotation_number, "T-001")
		self.assertEqual(len(sq.items), 1)
		self.assertEqual((sq.items[0].item_code, sq.items[0].qty, sq.items[0].rate), (self.items[0], 6, 100))
		self.assertEqual(sq.items[0].request_for_quotation, self.rfq.name)
		self.assertIn("Not quoted", sq.terms)
		self.assertIn("Quantity differs", sq.terms)
		response = api._existing(self.rfq.name, self.supplier)
		self.assertEqual((response.status, response.supplier_quotation), ("Sent", sq.name))

	def test_second_send_returns_existing_quotation(self):
		frappe.set_user(self.user)
		first = self.submit(self.body())
		response = api._existing(self.rfq.name, self.supplier)
		again = api.send_response(self.rfq.name, self.supplier, response.revision)
		self.assertTrue(again["already_sent"])
		self.assertEqual(again["quotation"], first["quotation"])
		self.assertRaises(frappe.ValidationError, api.save_draft, json.dumps(self.body()), response.revision)

	def test_quoted_item_needs_a_price(self):
		frappe.set_user(self.user)
		saved = api.save_draft(json.dumps(self.body(rows=[(10, None), (5, 40)])), 0)
		self.assertRaises(
			frappe.ValidationError,
			api.review_response,
			json.dumps(self.body(rows=[(10, None), (5, 40)])),
			saved["revision"],
		)

	def test_at_least_one_item_must_be_quoted(self):
		frappe.set_user(self.user)
		self.assertRaises(
			frappe.ValidationError, api.review_response, json.dumps(self.body(rows=[(0, None), (0, None)])), 0
		)

	def test_stale_revision_is_rejected(self):
		frappe.set_user(self.user)
		api.save_draft(json.dumps(self.body()), 0)
		self.assertRaises(frappe.TimestampMismatchError, api.save_draft, json.dumps(self.body()), 0)

	def test_tampered_rows_are_rejected(self):
		frappe.set_user(self.user)
		body = self.body()
		body["items"][0]["name"] = "not-an-rfq-row"
		self.assertRaises(frappe.ValidationError, api.save_draft, json.dumps(body), 0)

	def test_closed_rfq_refuses_changes(self):
		self.rfq.db_set(CLOSED_FIELD, 1)
		frappe.set_user(self.user)
		self.assertRaises(frappe.ValidationError, api.save_draft, json.dumps(self.body()), 0)

	def test_rfq_expires_after_required_date(self):
		expired = self.make_rfq([self.supplier], schedule_date=add_days(nowdate(), -1))
		self.assertEqual(status.availability(expired), "expired")
		self.assertEqual(status.availability(self.rfq), "open")

	def test_deleting_quotation_reopens_the_response(self):
		frappe.set_user(self.user)
		result = self.submit(self.body())
		frappe.set_user("Administrator")
		frappe.delete_doc("Supplier Quotation", result["quotation"])
		response = api._existing(self.rfq.name, self.supplier)
		self.assertEqual((response.status, response.supplier_quotation), ("Draft", None))
		self.assertEqual(response.reviewed_revision, 0)

	def test_cancelling_quotation_reopens_the_response(self):
		frappe.set_user(self.user)
		result = self.submit(self.body())
		frappe.set_user("Administrator")
		sq = frappe.get_doc("Supplier Quotation", result["quotation"])
		sq.submit()
		sq.cancel()
		self.assertEqual(frappe.db.get_value(RESPONSE_DOCTYPE, {"supplier_quotation": sq.name}), None)
		self.assertEqual(api._existing(self.rfq.name, self.supplier).status, "Draft")

	def test_foreign_currency_rate_difference_is_noted(self):
		foreign = next(
			(
				c
				for c in ("USD", "EUR", "GBP")
				if c != self.company_currency and frappe.db.get_value("Currency", c, "enabled")
			),
			None,
		)
		if not foreign:
			self.skipTest("Needs an enabled foreign currency")
		frappe.get_doc(
			{
				"doctype": "Currency Exchange",
				"date": nowdate(),
				"from_currency": foreign,
				"to_currency": self.company_currency,
				"exchange_rate": 100,
				"for_buying": 1,
				"for_selling": 1,
			}
		).insert(ignore_if_duplicate=True)
		frappe.set_user(self.user)
		result = self.submit(self.body(currency=foreign, conversion_rate=110))
		sq = frappe.get_doc("Supplier Quotation", result["quotation"])
		self.assertEqual((sq.currency, sq.conversion_rate), (foreign, 110))
		self.assertIn("Exchange rate", sq.terms)
