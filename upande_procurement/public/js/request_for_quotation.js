// Opens the side-by-side quotation comparison (tick prices, create purchase orders) for this RFQ.
frappe.ui.form.on("Request for Quotation", {
	refresh(frm) {
		if (frm.doc.docstatus !== 1) return;
		frm.add_custom_button(
			__("Compare Quotations and Order"),
			() => {
				frappe.route_options = { request_for_quotation: frm.doc.name };
				frappe.set_route("query-report", "Supplier Quotation Comparison View");
			},
			__("View")
		);
	},
});
