"""Give portal suppliers the Supplier role and land them on the portal after login."""

import frappe

from upande_procurement.supplier_portal.utils import enabled, is_portal_supplier

APP = "upande_procurement"


def sync_portal_user(user):
	"""Website users linked to a supplier get the Supplier role and the portal as their home.

	ERPNext creates these users when an RFQ is submitted, but only grants the Supplier role
	when a System Manager saves the Supplier, so invited suppliers are otherwise locked out.
	Desk (System) users are never changed.
	"""
	if not frappe.db.exists("User", user):
		return
	doc = frappe.get_doc("User", user)
	if doc.user_type != "Website User" or not doc.enabled:
		return
	changed = False
	if "Supplier" not in {row.role for row in doc.roles}:
		doc.append("roles", {"role": "Supplier"})
		changed = True
	if not doc.default_app:
		doc.default_app = APP
		changed = True
	if changed:
		doc.flags.ignore_permissions = True
		doc.save()


def sync_supplier(doc, method=None):
	"""Supplier on_update: covers portal users added by hand and by RFQ submission."""
	if not enabled():
		return
	for row in doc.get("portal_users") or []:
		if row.user:
			sync_portal_user(row.user)


def sync_all_portal_users():
	for user in frappe.get_all(
		"Portal User", filters={"parenttype": "Supplier"}, pluck="user", distinct=True
	):
		if user:
			sync_portal_user(user)


def has_app_permission():
	"""The portal tile shows only for supplier website users (it is their login landing)."""
	return enabled() and is_portal_supplier()
