"""Shared helpers: is the portal on, who is a portal supplier, and a safe system context."""

from contextlib import contextmanager

import frappe
from frappe.utils import cint

SETTINGS = "Supplier Portal Settings"
RESPONSE_DOCTYPE = "Supplier RFQ Response"
ACTIVITY_DOCTYPE = "Supplier RFQ Activity"
CLOSED_FIELD = "custom_supplier_portal_closed"


def settings():
	return frappe.get_cached_doc(SETTINGS)


def enabled():
	return bool(frappe.db.get_single_value(SETTINGS, "enabled"))


# Highest list offset accepted from a URL; larger values only come from hand-edited links.
MAX_START = 100_000


def page_start(value):
	"""A safe list offset from a query-string value."""
	return min(MAX_START, max(0, cint(value)))


def portal_suppliers(user=None, include_disabled=False):
	"""Suppliers the user may act for: Portal User rows on enabled Suppliers."""
	user = user or frappe.session.user
	if user == "Guest":
		return []
	linked = frappe.get_all(
		"Portal User", filters={"parenttype": "Supplier", "user": user}, pluck="parent", order_by="parent"
	)
	if include_disabled or not linked:
		return linked
	disabled = set(frappe.get_all("Supplier", filters={"name": ["in", linked], "disabled": 1}, pluck="name"))
	return [supplier for supplier in linked if supplier not in disabled]


def is_portal_supplier(user=None):
	"""A website user with the Supplier role who is linked to at least one supplier.

	Disabled suppliers still count, so their users keep getting the portal's (now empty) pages
	instead of falling back to ERPNext's own supplier pages.
	"""
	user = user or frappe.session.user
	if user == "Guest" or frappe.get_cached_value("User", user, "user_type") != "Website User":
		return False
	return "Supplier" in frappe.get_roles(user) and bool(portal_suppliers(user, include_disabled=True))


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
