"""The supplier's own quotation document (one PDF), kept with the draft and copied to the Supplier Quotation."""

import base64
import binascii
import json
import re

import frappe
from frappe import _
from frappe.rate_limiter import rate_limit

from upande_procurement.supplier_portal.utils import RESPONSE_DOCTYPE

MAX_BYTES = 10 * 1024 * 1024


def fmt_size(size):
	size = float(size or 0)
	for unit in ("bytes", "KB", "MB"):
		if size < 1024 or unit == "MB":
			return f"{int(size)} {unit}" if unit == "bytes" else f"{size:.1f} {unit}"
		size /= 1024


def response_files(response_name):
	if not response_name:
		return []
	return frappe.get_all(
		"File",
		filters={"attached_to_doctype": RESPONSE_DOCTYPE, "attached_to_name": response_name, "is_folder": 0},
		fields=["name", "file_name", "file_url", "file_size"],
		order_by="creation desc",
	)


def _info(row):
	return {"file_name": row.file_name, "url": row.file_url, "size": fmt_size(row.file_size or 0)}


def attachment_info(response_name):
	files = response_files(response_name)
	return _info(files[0]) if files else None


def supplier_files(doctype, name, supplier):
	"""Files on a document that the supplier's own users uploaded (never purchasing's attachments)."""
	users = frappe.get_all(
		"Portal User", filters={"parenttype": "Supplier", "parent": supplier}, pluck="user"
	)
	if not users:
		return []
	rows = frappe.get_all(
		"File",
		filters={
			"attached_to_doctype": doctype,
			"attached_to_name": name,
			"owner": ["in", users],
			"is_folder": 0,
		},
		fields=["name", "file_name", "file_url", "file_size"],
		order_by="creation",
	)
	return [_info(row) for row in rows]


def _clean_name(filename):
	if not isinstance(filename, str):
		frappe.throw(_("Choose a PDF file."))
	name = re.split(r"[\\/]", filename)[-1].strip()
	if not name.lower().endswith(".pdf"):
		frappe.throw(_("Only PDF files can be attached."))
	stem = re.sub(r"[^\w .()-]+", "_", name[:-4]).strip(" .") or "quotation"
	return stem[:120] + ".pdf"


def _decode(filedata):
	if not isinstance(filedata, str):
		frappe.throw(_("Choose a PDF file."))
	if filedata.startswith("data:"):
		filedata = filedata.split(",", 1)[-1]
	# base64 is 4/3 of the size; refuse oversized uploads before decoding them.
	if len(filedata) > MAX_BYTES * 4 // 3 + 8:
		frappe.throw(_("The PDF must be {0} or smaller.").format(fmt_size(MAX_BYTES)))
	try:
		content = base64.b64decode(filedata, validate=True)
	except (binascii.Error, ValueError):
		frappe.throw(_("The file could not be read. Choose the PDF again."))
	if not content or len(content) > MAX_BYTES:
		frappe.throw(_("The PDF must be {0} or smaller.").format(fmt_size(MAX_BYTES)))
	if not content.startswith(b"%PDF-"):
		frappe.throw(_("Only PDF files can be attached."))
	# Frappe reads every uploaded PDF (to refuse embedded JavaScript); a damaged one should
	# get a clear message, not a server error.
	from io import BytesIO

	from pypdf import PdfReader

	try:
		PdfReader(BytesIO(content))
	except Exception:
		frappe.throw(_("This PDF could not be opened. Save it again as a PDF and retry."))
	return content


def _editable_response(rfq_name, supplier, create=False):
	from upande_procurement.supplier_portal import api

	rfq = api._authorize(rfq_name, supplier, lock=True)
	response = api._existing(rfq.name, supplier, lock=True)
	if response and response.status == "Sent":
		frappe.throw(_("This response has already been sent and is locked."))
	if not response and create:
		# A draft holder for the file. Revision 0 keeps any open tab's next save valid.
		body = {
			"name": rfq.name,
			"supplier": supplier,
			"currency": api._currency(rfq, supplier),
			"items": [{"name": r.name, "idx": r.idx, "qty": r.qty, "rate": None} for r in rfq.items],
		}
		response = frappe.get_doc(
			{
				"doctype": RESPONSE_DOCTYPE,
				"rfq": rfq.name,
				"supplier": supplier,
				"status": "Draft",
				"revision": 0,
				"reviewed_revision": 0,
				"response_json": json.dumps(body),
			}
		)
		response.insert(ignore_permissions=True, set_name=api._name(rfq.name, supplier))
	return response


def _delete(response_name):
	for row in response_files(response_name):
		frappe.delete_doc("File", row.name, ignore_permissions=True)


@frappe.whitelist(methods=["POST"])
@rate_limit(limit=20, seconds=60)
def upload_quotation_document(rfq_name, supplier, filename, filedata):
	"""Attach (or replace) the supplier's quotation PDF on their draft."""
	name = _clean_name(filename)
	content = _decode(filedata)
	response = _editable_response(rfq_name, supplier, create=True)
	_delete(response.name)
	frappe.get_doc(
		{
			"doctype": "File",
			"file_name": name,
			"attached_to_doctype": RESPONSE_DOCTYPE,
			"attached_to_name": response.name,
			"is_private": 1,
			"content": content,
		}
	).insert(ignore_permissions=True)
	return attachment_info(response.name)


@frappe.whitelist(methods=["POST"])
@rate_limit(limit=20, seconds=60)
def remove_quotation_document(rfq_name, supplier):
	response = _editable_response(rfq_name, supplier)
	if response:
		_delete(response.name)
	return None


def copy_to_quotation(response_name, quotation):
	"""Attach the draft's PDF to the new Supplier Quotation; returns the new File names."""
	names = []
	for row in response_files(response_name):
		copy = frappe.get_doc(
			{
				"doctype": "File",
				"file_url": row.file_url,
				"file_name": row.file_name,
				"is_private": 1,
				"attached_to_doctype": "Supplier Quotation",
				"attached_to_name": quotation,
			}
		)
		copy.insert(ignore_permissions=True)
		if copy.file_name != row.file_name:
			# Frappe names a shared file after its URL; keep the name the supplier uploaded.
			frappe.db.set_value("File", copy.name, "file_name", row.file_name, update_modified=False)
		names.append(copy.name)
	return names
