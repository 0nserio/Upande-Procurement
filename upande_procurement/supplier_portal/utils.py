"""Shared helpers: is the portal on, who is a portal supplier, and a safe system context."""

from contextlib import contextmanager

import frappe

SETTINGS = "Supplier Portal Settings"
RESPONSE_DOCTYPE = "Supplier RFQ Response"
ACTIVITY_DOCTYPE = "Supplier RFQ Activity"
CLOSED_FIELD = "custom_supplier_portal_closed"


def settings():
	return frappe.get_cached_doc(SETTINGS)


def enabled():
	return bool(frappe.db.get_single_value(SETTINGS, "enabled"))


def portal_suppliers(user=None):
	"""Suppliers the user may act for: Portal User rows on Supplier."""
	user = user or frappe.session.user
	if user == "Guest":
		return []
	return frappe.get_all(
		"Portal User", filters={"parenttype": "Supplier", "user": user}, pluck="parent", order_by="parent"
	)


def is_portal_supplier(user=None):
	"""A website user with the Supplier role who is linked to at least one supplier."""
	user = user or frappe.session.user
	if user == "Guest" or frappe.get_cached_value("User", user, "user_type") != "Website User":
		return False
	return "Supplier" in frappe.get_roles(user) and bool(portal_suppliers(user))


@contextmanager
def as_system():
	"""Run ERPNext lookups that need desk permissions, for a supplier we have already authorized.

	Swaps in a throwaway copy of the session. `frappe.set_user` must not be used here:
	inside a web request it overwrites the supplier's real session.
	"""
	original = frappe.local.session
	frappe.local.session = frappe._dict(original, user="Administrator")
	try:
		yield
	finally:
		frappe.local.session = original
