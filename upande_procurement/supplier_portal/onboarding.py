"""One onboarding email for new portal suppliers: the RFQ email itself.

When an RFQ is sent, ERPNext creates a portal user for every supplier email that has none.
Frappe then mails that user a separate, generic "Welcome to <site>" message holding the only
set-password link, while the RFQ email gets just a link to /login#forgot. Suppliers read the
RFQ, overlook the welcome email, and cannot sign in.

While the portal is enabled this module:

- stops the separate welcome email for users created by an RFQ, and
- hands the RFQ email a real set-password link (`update_password_link`), both for users it
  creates and for existing supplier users who have never signed in. Their sign-in returns
  them to the RFQ (User.redirect_url).

The RFQ email template decides how to show the link; ERPNext passes it as an <a> tag.
All of this applies only when the RFQ's message actually shows that link (checked by
rendering it with a marker link). A message that does not, such as ERPNext's one-line
default or an older template, keeps ERPNext's own behaviour: new users get Frappe's welcome
email, and existing users keep the set-password link they already have.

Users who have signed in before get no link, and desk users and other parties' users are
never given one.
"""

import frappe
from erpnext.buying.doctype.request_for_quotation.request_for_quotation import (
	RequestforQuotation as ERPNextRequestforQuotation,
)

from upande_procurement.supplier_portal.utils import enabled

CREATING_FLAG = "upande_procurement_rfq_creating_user"
LINK_MARKER = "/upande-procurement-link-check/update-password?key=check"


class RequestforQuotation(ERPNextRequestforQuotation):
	def create_user(self, rfq_supplier, link):
		if not (_portal_enabled() and self.shows_password_link(rfq_supplier)):
			return super().create_user(rfq_supplier, link)
		frappe.flags[CREATING_FLAG] = True
		try:
			user, _forgot_link = super().create_user(rfq_supplier, link)
		finally:
			frappe.flags[CREATING_FLAG] = False
		return user, user._reset_password()

	def update_supplier_contact(self, rfq_supplier, link):
		update_password_link, contact = super().update_supplier_contact(rfq_supplier, link)
		if update_password_link or not _portal_enabled() or not self.shows_password_link(rfq_supplier):
			return update_password_link, contact
		return set_password_link(rfq_supplier.email_id, rfq_supplier.supplier, link), contact

	def shows_password_link(self, rfq_supplier):
		"""Whether this RFQ's message, as the supplier would get it, includes update_password_link."""
		if rfq_supplier.flags.shows_password_link is None:
			rfq_supplier.flags.shows_password_link = self._render_shows_link(rfq_supplier)
		return rfq_supplier.flags.shows_password_link

	def _render_shows_link(self, rfq_supplier):
		message = self.mfs_html if self.use_html else self.message_for_supplier
		if not message or "update_password_link" not in message:
			return False
		args = self.as_dict()
		if rfq_supplier.contact and frappe.db.exists("Contact", rfq_supplier.contact):
			args["contact"] = frappe.get_doc("Contact", rfq_supplier.contact).as_dict()
		args.update(
			{
				"supplier": rfq_supplier.supplier,
				"supplier_name": rfq_supplier.supplier_name,
				"update_password_link": f'<a href="{LINK_MARKER}">Set Password</a>',
				"portal_link": "",
				"user_fullname": "",
			}
		)
		try:
			# nosemgrep: frappe-semgrep-rules.rules.security.frappe-ssti
			rendered = frappe.render_template(message, args, restrict_globals=True)
		except Exception:
			return False
		return LINK_MARKER in rendered


def set_password_link(email, supplier, rfq_link):
	"""A fresh set-password link for a supplier user who has never signed in, else "".

	Generating a link replaces the user's previous one, so only the newest RFQ email's
	link works. The supplier can always fall back to "Login with Email Link".
	"""
	if not email or not frappe.db.exists("User", email):
		return ""
	user = frappe.get_doc("User", email)
	if not user.enabled or user.user_type != "Website User" or user.last_login:
		return ""
	if not frappe.db.exists("Portal User", {"parenttype": "Supplier", "parent": supplier, "user": user.name}):
		return ""
	user.db_set("redirect_url", rfq_link, update_modified=False)
	return user._reset_password()


def skip_welcome_email(doc, method=None):
	"""User before_insert: the RFQ email carries the set-password link instead."""
	if frappe.flags.get(CREATING_FLAG):
		doc.send_welcome_email = 0


def _portal_enabled():
	try:
		return enabled()
	except frappe.DoesNotExistError:
		return False
