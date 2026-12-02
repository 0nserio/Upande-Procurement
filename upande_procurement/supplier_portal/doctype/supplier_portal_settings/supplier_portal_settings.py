# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt

import frappe
from frappe.model.document import Document
from frappe.utils import now_datetime


class SupplierPortalSettings(Document):
	def validate(self):
		# Statuses before this moment were never tracked, so they show as "Not tracked"
		# instead of a misleading "Unopened".
		if self.enabled and not self.track_opened_from:
			self.track_opened_from = now_datetime()

	def on_update(self):
		if self.enabled:
			from upande_procurement.supplier_portal.access import sync_all_portal_users

			sync_all_portal_users()
