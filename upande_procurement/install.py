import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

from upande_procurement.supplier_portal.utils import CLOSED_FIELD

CUSTOM_FIELDS = {
	"Request for Quotation": [
		{
			"fieldname": CLOSED_FIELD,
			"label": "Close Supplier Responses",
			"fieldtype": "Check",
			"insert_after": "status",
			"allow_on_submit": 1,
			"description": "Stops suppliers saving or submitting responses on the portal. Existing quotations remain available.",
		}
	]
}


def after_install():
	create_custom_fields(CUSTOM_FIELDS, update=True)


def after_migrate():
	create_custom_fields(CUSTOM_FIELDS, update=True)


def before_uninstall():
	for doctype, fields in CUSTOM_FIELDS.items():
		for field in fields:
			frappe.delete_doc_if_exists("Custom Field", f"{doctype}-{field['fieldname']}")
	frappe.db.set_value("User", {"default_app": "upande_procurement"}, "default_app", None)
