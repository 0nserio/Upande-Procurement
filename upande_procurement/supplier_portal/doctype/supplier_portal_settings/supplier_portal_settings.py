# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import now_datetime


class SupplierPortalSettings(Document):
	def validate(self):
		# Statuses before this moment were never tracked, so they show as "Not tracked"
		# instead of a misleading "Unopened".
		if self.enabled and not self.track_opened_from:
			self.track_opened_from = now_datetime()
		self.validate_recipients()
		self.validate_print_formats()

	def validate_recipients(self):
		import re

		from frappe.utils import validate_email_address

		for address in re.split(r"[\s,;]+", self.notification_recipients or ""):
			if address and not validate_email_address(address):
				frappe.throw(_("{0} is not a valid email address.").format(address))

	def validate_print_formats(self):
		from upande_procurement.supplier_portal.printing import PRINT_FIELDS

		for doctype, field in PRINT_FIELDS.items():
			name = self.get(field)
			if name and frappe.db.get_value("Print Format", name, "doc_type") != doctype:
				frappe.throw(_("{0} is not a {1} print format.").format(name, doctype))

	def on_update(self):
		if self.enabled:
			from upande_procurement.supplier_portal.access import sync_all_portal_users

			sync_all_portal_users()
