# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt
"""End-to-end checks for the supplier portal.

Every test builds its own company-independent data (items, suppliers, portal users, a
submitted RFQ) inside a transaction that is rolled back afterwards, so the suite can be
run on a client site before the portal is enabled:

    bench --site <site> run-tests --app upande_procurement --skip-before-tests
"""

import base64
import json
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import add_days, get_url_to_form, get_url_to_list, nowdate
from werkzeug.test import EnvironBuilder
from werkzeug.wrappers import Request

from upande_procurement.supplier_portal import (
	access,
	api,
	attachments,
	documents,
	onboarding,
	printing,
	quotation,
	renderer,
	status,
)
from upande_procurement.supplier_portal.access import has_app_permission
from upande_procurement.supplier_portal.links import document_chain
from upande_procurement.supplier_portal.renderer import portal_page_for
from upande_procurement.supplier_portal.utils import (
	CLOSED_FIELD,
	MAX_START,
	RESPONSE_DOCTYPE,
	is_portal_supplier,
	page_start,
	portal_suppliers,
)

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

	def test_order_and_invoice_routes_are_closed_to_portal_suppliers(self):
		frappe.set_user(self.user)
		self.assertEqual(portal_page_for("Purchase Order"), "supplier_portal/closed")
		self.assertEqual(portal_page_for("Purchase Invoice"), "supplier_portal/closed")
		frappe.form_dict.doctype = "Purchase Order"
		self.assertEqual(portal_page_for("order"), "supplier_portal/closed")
		frappe.form_dict.doctype = "Purchase Invoice"
		self.assertEqual(portal_page_for("order"), "supplier_portal/closed")
		frappe.form_dict.doctype = "Sales Order"
		self.assertIsNone(portal_page_for("order"))
		frappe.form_dict.pop("doctype", None)
		frappe.set_user("Administrator")
		self.assertIsNone(portal_page_for("Purchase Order"))

	def test_pages_fall_back_to_erpnext_when_disabled(self):
		frappe.set_user(self.user)
		self.assertEqual(portal_page_for("Request for Quotation"), "supplier_portal/rfqs")
		frappe.set_user("Administrator")
		self.set_portal(enabled=0)
		frappe.set_user(self.user)
		self.assertIsNone(portal_page_for("Request for Quotation"))

	def guest_visit(self, path, query=b"", doctype=None):
		"""Resolve a page as a signed-out visitor; returns the renderer and its response."""
		frappe.set_user("Guest")
		if doctype:
			frappe.form_dict.doctype = doctype
		request = SimpleNamespace(path=path, query_string=query)
		try:
			with patch.object(frappe.local, "request", request, create=True):
				page = renderer.SupplierPortalPage(path.strip("/").split("/")[0] if not doctype else "rfq")
				response = page.render() if page.redirect_to else None
		finally:
			frappe.form_dict.pop("doctype", None)
			frappe.flags.redirect_location = None
		return page, response

	def test_signed_out_rfq_link_goes_to_login_and_back(self):
		path = f"/rfq/{self.rfq.name}"
		page, response = self.guest_visit(
			path, f"supplier={self.supplier}".encode(), doctype="Request for Quotation"
		)
		self.assertTrue(page.can_render())
		self.assertEqual(response.status_code, 302)
		location = response.headers["Location"]
		self.assertTrue(location.startswith("/login?redirect-to="))
		self.assertEqual(
			parse_qs(urlsplit(location).query)["redirect-to"], [f"{path}?supplier={self.supplier}"]
		)

	def test_signed_out_list_pages_go_to_login(self):
		frappe.set_user("Guest")
		with patch.object(
			frappe.local, "request", SimpleNamespace(path="/rfq", query_string=b""), create=True
		):
			self.assertEqual(
				renderer.login_redirect_for("Request for Quotation"), "/login?redirect-to=%2Frfq"
			)
		with patch.object(
			frappe.local,
			"request",
			SimpleNamespace(path="/supplier-quotations", query_string=b""),
			create=True,
		):
			self.assertEqual(
				renderer.login_redirect_for("Supplier Quotation"), "/login?redirect-to=%2Fsupplier-quotations"
			)

	def test_no_login_redirect_for_closed_pages_signed_in_users_or_disabled_portal(self):
		request = SimpleNamespace(path="/purchase-orders", query_string=b"")
		with patch.object(frappe.local, "request", request, create=True):
			frappe.set_user("Guest")
			self.assertIsNone(renderer.login_redirect_for("Purchase Order"))
			self.assertIsNone(renderer.login_redirect_for("not-a-portal-page"))
			frappe.set_user(self.user)
			self.assertIsNone(renderer.login_redirect_for("Request for Quotation"))
			frappe.set_user("Administrator")
			self.set_portal(enabled=0)
			frappe.set_user("Guest")
			self.assertIsNone(renderer.login_redirect_for("Request for Quotation"))
		frappe.set_user("Administrator")
		page = renderer.SupplierPortalPage("Request for Quotation")
		self.assertNotIn("/login", page.redirect_to or "")

	def test_desk_user_opening_a_supplier_link_goes_to_the_desk(self):
		frappe.set_user("Administrator")
		frappe.form_dict.update({"doctype": "Request for Quotation", "name": self.rfq.name})
		try:
			url = renderer.desk_redirect_for("rfq")
		finally:
			frappe.form_dict.pop("doctype", None)
			frappe.form_dict.pop("name", None)
		self.assertEqual(url, get_url_to_form("Request for Quotation", self.rfq.name))
		self.assertEqual(
			renderer.desk_redirect_for("Supplier Quotation"), get_url_to_list("Supplier Quotation")
		)
		self.assertIsNone(renderer.desk_redirect_for("Purchase Order"))
		frappe.set_user(self.user)
		self.assertIsNone(renderer.desk_redirect_for("Request for Quotation"))

	def open_rfq_page(self, name, supplier=None):
		from upande_procurement.templates.pages.supplier_portal import rfq as rfq_page

		frappe.flags.supplier_portal_page = "supplier_portal/rfq"
		frappe.form_dict.update({"name": name, "supplier": supplier})
		try:
			context = frappe._dict()
			rfq_page.get_context(context)
			return context
		finally:
			frappe.flags.supplier_portal_page = None
			frappe.form_dict.pop("name", None)
			frappe.form_dict.pop("supplier", None)

	def test_supplier_is_told_why_an_rfq_is_refused(self):
		frappe.set_user(self.uninvited_user)
		with self.assertRaises(renderer.PortalRefusal) as refused:
			self.open_rfq_page(self.rfq.name, self.supplier)
		self.assertIn("another company", refused.exception.title)
		self.assertIn(self.rfq.name, refused.exception.message)

		frappe.set_user("Administrator")
		draft = frappe.copy_doc(self.rfq)
		draft.docstatus = 0  # copy_doc keeps the source's docstatus
		draft.insert()
		frappe.set_user(self.user)
		with self.assertRaises(renderer.PortalRefusal) as refused:
			self.open_rfq_page(draft.name)
		self.assertIn("not open yet", refused.exception.title)

	def test_link_made_out_to_another_supplier_opens_own_copy(self):
		frappe.set_user(self.user)
		context = self.open_rfq_page(self.rfq.name, self.other_supplier)
		self.assertEqual(context.doc.supplier, self.supplier)

	def test_refusal_renders_an_explanation_not_a_login_button(self):
		frappe.set_user(self.user)
		refusal = renderer.PortalRefusal("Title <b>", "Message <script>")
		request = Request(EnvironBuilder(path="/rfq/x", headers={"Host": "localhost"}).get_environ())
		with patch.object(frappe.local, "request", request, create=True):
			response = renderer.render_refusal(refusal)
		html = response.get_data(as_text=True)
		self.assertEqual(response.status_code, 403)
		self.assertIn("Your requests for quotation", html)
		self.assertIn("Message &lt;script&gt;", html)
		self.assertNotIn("<script>alert", html)

	# ---------------------------------------------------- onboarding (one email)

	def new_rfq_supplier(self, email):
		group = frappe.db.get_value("Supplier Group", {"is_group": 0}) or frappe.db.get_value(
			"Supplier Group", {}
		)
		return frappe.get_doc(
			{
				"doctype": "Supplier",
				"supplier_name": f"{PREFIX} New {email}",
				"supplier_group": group,
				"default_currency": self.company_currency,
			}
		).insert(ignore_mandatory=True)

	def send_rfq(self, rows, message="Please quote. {{ update_password_link }}"):
		"""Submit an RFQ that emails `rows`; returns {email: update_password_link} as built."""
		sent = {}

		def capture(doc, data, update_password_link, rfq_link, preview=False):
			sent[data.email_id] = update_password_link

		rfq = frappe.copy_doc(self.rfq)
		rfq.docstatus = 0  # copy_doc keeps the source's docstatus
		rfq.suppliers = []
		for supplier, email in rows:
			rfq.append("suppliers", {"supplier": supplier, "email_id": email, "send_email": 1})
		rfq.send_document_print = 0
		rfq.email_template = ""  # None would pick up a site's default RFQ template
		rfq.use_html = 0
		rfq.message_for_supplier = message
		with patch.object(onboarding.RequestforQuotation, "supplier_rfq_mail", capture):
			rfq.insert()
			rfq.submit()
		return rfq, sent

	def test_new_supplier_gets_set_password_link_in_rfq_email_and_no_welcome_email(self):
		supplier = self.new_rfq_supplier("1")
		email = "up-portal-new-1@example.com"
		with patch("frappe.core.doctype.user.user.User.send_welcome_mail_to_user") as welcome:
			rfq, sent = self.send_rfq([(supplier.name, email)])
		welcome.assert_not_called()
		self.assertIn("/update-password?key=", sent[email])
		user = frappe.get_doc("User", email)
		self.assertEqual(user.send_welcome_email, 0)
		self.assertEqual(user.user_type, "Website User")
		self.assertTrue(user.redirect_url.endswith(f"/rfq/{rfq.name}"))
		self.assertIn(email, {row.user for row in frappe.get_doc("Supplier", supplier.name).portal_users})

	def test_supplier_who_never_signed_in_gets_a_fresh_link_on_the_next_rfq(self):
		rfq, sent = self.send_rfq([(self.supplier, self.user)])
		self.assertIn("/update-password?key=", sent[self.user])
		self.assertTrue(frappe.db.get_value("User", self.user, "redirect_url").endswith(f"/rfq/{rfq.name}"))

	def test_no_link_for_signed_in_suppliers_or_desk_users(self):
		frappe.db.set_value("User", self.user, "last_login", frappe.utils.now())
		_rfq, sent = self.send_rfq([(self.supplier, self.user)])
		self.assertFalse(sent[self.user])
		desk = "up-portal-desk@example.com"
		frappe.get_doc(
			{"doctype": "User", "email": desk, "first_name": "Desk", "send_welcome_email": 0}
		).insert().add_roles("Purchase User")
		self.assertEqual(frappe.db.get_value("User", desk, "user_type"), "System User")
		self.assertEqual(onboarding.set_password_link(desk, self.supplier, "/rfq/x"), "")

	def test_message_without_the_link_keeps_erpnext_onboarding(self):
		"""ERPNext's one-line default, or a template that only mentions the link, must not
		swallow the welcome email or replace a link the supplier already has."""
		supplier = self.new_rfq_supplier("3")
		email = "up-portal-new-3@example.com"
		with patch("frappe.core.doctype.user.user.User.send_welcome_mail_to_user") as welcome:
			_rfq, sent = self.send_rfq([(supplier.name, email)], message="Please quote.")
		welcome.assert_called_once()
		self.assertTrue(sent[email].endswith("/login#forgot"))

		key = frappe.db.get_value("User", self.user, "reset_password_key")
		mentions_only = "{% if update_password_link %}Check your welcome email.{% endif %}"
		_rfq, sent = self.send_rfq([(self.supplier, self.user)], message=mentions_only)
		self.assertFalse(sent[self.user])
		self.assertEqual(frappe.db.get_value("User", self.user, "reset_password_key"), key)

	def test_portal_disabled_keeps_erpnext_onboarding(self):
		self.set_portal(enabled=0)
		supplier = self.new_rfq_supplier("2")
		email = "up-portal-new-2@example.com"
		with patch("frappe.core.doctype.user.user.User.send_welcome_mail_to_user") as welcome:
			_rfq, sent = self.send_rfq([(supplier.name, email)])
		welcome.assert_called_once()
		self.assertTrue(sent[email].endswith("/login#forgot"))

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
		# The portal leaves the quotation's Terms to purchasing.
		self.assertFalse(sq.terms)
		response = api._existing(self.rfq.name, self.supplier)
		self.assertEqual((response.status, response.supplier_quotation), ("Sent", sq.name))

	def test_linked_documents_show_only_own_chain(self):
		frappe.set_user(self.user)
		mine = self.submit(self.body())["quotation"]
		frappe.set_user(self.other_user)
		theirs = self.submit(self.body(supplier=self.other_supplier))["quotation"]
		frappe.set_user(self.user)

		def names(chain):
			return {stage.doctype: [d.name for d in stage.docs] for stage in chain}

		from_rfq = names(document_chain("Request for Quotation", self.rfq.name, self.supplier))
		self.assertEqual(from_rfq["Request for Quotation"], [self.rfq.name])
		self.assertEqual(from_rfq["Supplier Quotation"], [mine])
		self.assertNotIn(theirs, from_rfq["Supplier Quotation"])
		self.assertEqual(set(from_rfq), {"Request for Quotation", "Supplier Quotation"})
		from_sq = document_chain("Supplier Quotation", mine, self.supplier)
		self.assertEqual(names(from_sq)["Request for Quotation"], [self.rfq.name])
		current = [d for stage in from_sq for d in stage.docs if d.current]
		self.assertEqual([d.name for d in current], [mine])
		# An RFQ with no reply yet has nothing to link.
		frappe.set_user("Administrator")
		unanswered = self.make_rfq([self.supplier]).name
		frappe.set_user(self.user)
		self.assertEqual(document_chain("Request for Quotation", unanswered, self.supplier), [])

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

	def foreign_currency(self):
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
		return foreign

	def test_foreign_currency_rate_difference_is_noted(self):
		foreign = self.foreign_currency()
		frappe.db.set_value("Supplier", self.supplier, "default_currency", foreign)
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
		self.assertFalse(sq.terms)
		comments = frappe.get_all(
			"Comment",
			filters={"reference_doctype": "Supplier Quotation", "reference_name": sq.name},
			pluck="content",
		)
		self.assertTrue(any("Exchange rate" in (content or "") for content in comments))

	def test_billing_currency_is_used_and_cannot_be_changed(self):
		foreign = self.foreign_currency()
		frappe.db.set_value("Supplier", self.supplier, "default_currency", foreign)
		frappe.set_user(self.user)
		context = api.get_response_context(self.rfq.name, self.supplier)
		self.assertEqual((context["currency"], context["currencies"]), (foreign, [foreign]))
		self.assertTrue(context["currency_locked"])
		# A tampered or stale browser asking for another currency still gets the billing currency.
		result = self.submit(self.body(currency=self.company_currency, conversion_rate=110))
		sq = frappe.get_doc("Supplier Quotation", result["quotation"])
		self.assertEqual((sq.currency, sq.conversion_rate), (foreign, 110))

	def test_supplier_without_billing_currency_can_choose(self):
		foreign = self.foreign_currency()
		frappe.db.set_value("Supplier", self.supplier, "default_currency", None)
		frappe.set_user(self.user)
		context = api.get_response_context(self.rfq.name, self.supplier)
		self.assertFalse(context["currency_locked"])
		self.assertEqual(context["currency"], self.company_currency)
		self.assertIn(foreign, context["currencies"])
		result = self.submit(self.body(currency=foreign, conversion_rate=110))
		self.assertEqual(frappe.db.get_value("Supplier Quotation", result["quotation"], "currency"), foreign)

	def test_unsent_draft_follows_a_new_billing_currency(self):
		foreign = self.foreign_currency()
		frappe.set_user(self.user)
		api.save_draft(json.dumps(self.body()), 0)  # saved in the company currency
		frappe.set_user("Administrator")
		frappe.db.set_value("Supplier", self.supplier, "default_currency", foreign)
		frappe.set_user(self.user)
		context = api.get_response_context(self.rfq.name, self.supplier)
		self.assertEqual(context["currency"], foreign)
		self.assertIsNone(context["conversion_rate"])  # the supplier enters (or accepts) a rate

	# ------------------------------------------------- hidden internals (fixes 1-9)

	def test_erpnext_web_list_api_is_closed_to_portal_suppliers(self):
		frappe.set_user(self.user)
		for doctype in ("Purchase Invoice", "Purchase Order", "Supplier Quotation"):
			self.assertRaises(frappe.PermissionError, access.get_list_data, doctype)

	def test_generic_print_is_closed_to_portal_suppliers_only(self):
		self.assertFalse(printing.generic_print_allowed(user=self.user))
		self.assertTrue(printing.generic_print_allowed(user="Administrator"))
		self.set_portal(enabled=0)
		self.assertTrue(printing.generic_print_allowed(user=self.user))

	def test_internal_fields_never_reach_the_browser(self):
		frappe.set_user(self.user)
		saved = api.save_draft(json.dumps(self.body()), 0)
		api.review_response(json.dumps(self.body()), saved["revision"])
		context = api.get_response_context(self.rfq.name, self.supplier)
		self.assertFalse(
			[key for key in context["body"] if key.startswith("_") or key == "buying_price_list"]
		)

	def test_order_and_invoice_menu_items_are_hidden_from_portal_suppliers(self):
		menu = [
			{"route": "/rfq", "reference_doctype": "Request for Quotation"},
			{"route": "/supplier-quotations", "reference_doctype": "Supplier Quotation"},
			{"route": "/purchase-orders", "reference_doctype": "Purchase Order"},
			{"route": "/purchase-invoices", "reference_doctype": "Purchase Invoice"},
		]
		frappe.set_user(self.user)
		kept = renderer.hide_internal_menu_items(frappe._dict(sidebar_items=menu))["sidebar_items"]
		self.assertEqual([item["route"] for item in kept], ["/rfq", "/supplier-quotations"])
		frappe.set_user("Administrator")
		self.assertIsNone(renderer.hide_internal_menu_items(frappe._dict(sidebar_items=menu)))

	def test_taxes_show_deductions_and_skip_valuation_only_charges(self):
		doc = frappe._dict(
			currency=self.company_currency,
			taxes=[
				frappe._dict(category="Total", add_deduct_tax="Add", tax_amount=16, description="VAT"),
				frappe._dict(category="Valuation", add_deduct_tax="Add", tax_amount=5, description="Freight"),
				frappe._dict(category="Total", add_deduct_tax="Deduct", tax_amount=2, description="WHT"),
				frappe._dict(
					category="Total",
					add_deduct_tax="Add",
					tax_amount=1,
					description=None,
					account_head="Secret - X",
				),
			],
		)
		rows = documents.tax_rows(doc)
		self.assertEqual([row[0] for row in rows], ["VAT", "WHT", "Tax"])
		self.assertIn("-", rows[1][1])

	def test_purchasing_draft_quotation_is_hidden_from_supplier(self):
		draft = frappe.get_doc(
			{
				"doctype": "Supplier Quotation",
				"supplier": self.supplier,
				"company": self.company,
				"items": [{"item_code": self.items[0], "qty": 1, "rate": 5, "uom": self.uom}],
			}
		).insert(ignore_mandatory=True)
		self.assertFalse(documents.quotation_visible(draft.name, 0))
		frappe.set_user(self.user)
		sent = self.submit(self.body())["quotation"]
		self.assertTrue(documents.quotation_visible(sent, 0))
		self.assertRaises(frappe.PermissionError, documents.get_visible_quotation, draft.name)

	def test_disabled_supplier_loses_data_but_keeps_portal_pages(self):
		frappe.db.set_value("Supplier", self.supplier, "disabled", 1)
		frappe.set_user(self.user)
		self.assertNotIn(self.supplier, portal_suppliers())
		self.assertTrue(is_portal_supplier())
		self.assertRaises(frappe.PermissionError, api._authorize, self.rfq.name, self.supplier)

	def test_huge_list_offsets_are_capped(self):
		self.assertEqual(page_start("99999999999999999999"), MAX_START)
		self.assertEqual(page_start("-5"), 0)
		frappe.set_user(self.user)
		status.get_rfq_rows(start="99999999999999999999")

	# ------------------------------------------------------------ new features

	def test_prices_accept_thousands_commas(self):
		frappe.set_user(self.user)
		body = self.body()
		body["items"][0]["rate"] = "1,200"
		body["items"][1]["rate"] = "12,500.50"
		sq = frappe.get_doc("Supplier Quotation", self.submit(body)["quotation"])
		self.assertEqual([row.rate for row in sq.items], [1200, 12500.5])

	def test_ambiguous_comma_is_refused(self):
		frappe.set_user(self.user)
		body = self.body()
		body["items"][0]["rate"] = "1,5"
		self.assertRaises(frappe.ValidationError, api.save_draft, json.dumps(body), 0)

	def pdf(self, title="quote"):
		from io import BytesIO

		from pypdf import PdfWriter

		writer = PdfWriter()
		writer.add_blank_page(width=200, height=200)
		writer.add_metadata({"/Title": title})
		out = BytesIO()
		writer.write(out)
		return base64.b64encode(out.getvalue()).decode()

	def test_quotation_pdf_is_attached_sent_and_emailed(self):
		settings = frappe.get_single("Supplier Portal Settings")
		settings.notify_rfq_owner = 0
		settings.notification_recipients = "purchasing@example.com"
		settings.save()
		frappe.set_user(self.user)
		info = attachments.upload_quotation_document(
			self.rfq.name, self.supplier, "Our quote.pdf", self.pdf()
		)
		self.assertEqual(info["file_name"], "Our quote.pdf")
		# Replacing keeps one file; the open draft's revision is untouched.
		attachments.upload_quotation_document(self.rfq.name, self.supplier, "v2.pdf", self.pdf("v2"))
		response = api._existing(self.rfq.name, self.supplier)
		self.assertEqual(len(attachments.response_files(response.name)), 1)
		self.assertEqual(int(response.revision), 0)
		# Capture the email instead of relying on the site's outgoing email account.
		with patch("frappe.sendmail") as sendmail:
			quotation_name = self.submit(self.body())["quotation"]
		files = attachments.supplier_files("Supplier Quotation", quotation_name, self.supplier)
		self.assertEqual([f["file_name"] for f in files], ["v2.pdf"])
		sendmail.assert_called_once()
		email = sendmail.call_args.kwargs
		self.assertEqual(email["recipients"], ["purchasing@example.com"])
		self.assertEqual(
			(email["reference_doctype"], email["reference_name"]), ("Supplier Quotation", quotation_name)
		)
		self.assertIn(self.rfq.name, email["subject"])
		self.assertEqual(len(email["attachments"]), 1)

	def test_only_real_pdfs_are_accepted(self):
		frappe.set_user(self.user)
		not_pdf = base64.b64encode(b"MZ fake").decode()
		broken = base64.b64encode(b"%PDF-1.4 truncated").decode()
		self.assertRaises(
			frappe.ValidationError,
			attachments.upload_quotation_document,
			self.rfq.name,
			self.supplier,
			"quote.pdf",
			broken,
		)
		self.assertRaises(
			frappe.ValidationError,
			attachments.upload_quotation_document,
			self.rfq.name,
			self.supplier,
			"quote.pdf",
			not_pdf,
		)
		self.assertRaises(
			frappe.ValidationError,
			attachments.upload_quotation_document,
			self.rfq.name,
			self.supplier,
			"quote.exe",
			self.pdf(),
		)

	def test_other_supplier_cannot_attach_to_my_response(self):
		frappe.set_user(self.other_user)
		self.assertRaises(
			frappe.PermissionError,
			attachments.upload_quotation_document,
			self.rfq.name,
			self.supplier,
			"quote.pdf",
			self.pdf(),
		)
