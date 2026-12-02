// Local supplier response lifecycle: private draft, review, explicit send.
window.doc = {{ portal_doc | tojson }};
window.supplier_response = {{ supplier_response | tojson }};

$(function () {
	const state = window.supplier_response;
	const draft = window.doc;
	let editable = state.can_edit;
	let busy = false;
	let dirty = false;
	let revision = state.revision;
	const api = "upande_procurement.supplier_portal.api.";
	const status = document.querySelector("#supplier-response-status");
	const notes = document.querySelector(".terms-feedback");
	const saveButton = document.querySelector("#save-supplier-draft");
	const reviewButton = document.querySelector("#review-supplier-response");
	const referenceInput = document.querySelector("#supplier-quotation-number");
	const currencyInput = document.querySelector("#supplier-quotation-currency");
	const exchangeInput = document.querySelector("#supplier-exchange-rate");
	const companyCurrency = state.company_currency;
	const numberFormat = {{ doc.number_format | tojson }};
	let currency = state.currency;
	const money = (value, precision = state.amount_precisions[currency]) => value == null ? "—" : format_number(value, numberFormat, precision);
	const escape = (value) => frappe.utils.escape_html(String(value == null ? "" : value));
	const showStatus = (message) => { status.textContent = message; };
	function enableButtons() {
		[saveButton, reviewButton, ...document.querySelectorAll(".supplier-bottom-actions [data-supplier-action]")].filter(Boolean).forEach(button => { button.disabled = busy || !editable; });
	}
	function updateTotal() {
		let total = 0;
		let baseTotal = 0;
		const precision = state.amount_precisions[currency];
		const fx = draft.conversion_rate;
		for (const row of draft.items) {
			const amount = row.qty == null || row.rate == null ? null : flt(row.qty * row.rate, precision);
			const display = document.querySelector(`.rfq-amount[data-idx="${row.idx}"]`);
			if (display) display.textContent = money(amount);
			if (amount != null && Number.isFinite(amount)) total += amount;
			if (amount != null && fx != null && Number.isFinite(fx)) baseTotal += flt(amount * fx, state.base_amount_precision);
		}
		document.querySelector(".tax-grand-total").textContent = money(total);
		const companyTotal = document.querySelector("#supplier-company-total");
		companyTotal.hidden = currency === companyCurrency;
		companyTotal.textContent = fx == null || !Number.isFinite(fx) ? __("Add an exchange rate.") : __("Equivalent") + ": " + companyCurrency + " " + money(baseTotal, state.base_amount_precision);
	}
	function collect() {
		for (const row of draft.items) {
			for (const field of ["qty", "rate"]) {
				const input = document.querySelector(`.rfq-${field}[data-idx="${row.idx}"]`);
				const raw = input.value.trim();
				const value = raw === "" ? null : Number(raw);
				if (value !== null && (!Number.isFinite(value) || value < 0)) {
					input.focus();
					throw new Error(__("Row {0}: enter a valid non-negative number.", [row.idx]));
				}
				row[field] = value;
			}
		}
		draft.terms = notes.value;
		draft.quotation_number = referenceInput.value;
		currency = currencyInput.value;
		draft.currency = currency;
		const rawExchange = exchangeInput.value.trim();
		const fx = currency === companyCurrency ? 1 : rawExchange === "" ? null : Number(rawExchange);
		if (fx !== null && (!Number.isFinite(fx) || fx <= 0)) throw new Error(__("Enter a positive exchange rate."));
		draft.conversion_rate = fx;
		updateTotal();
		return draft;
	}
	for (const row of draft.items) {
		for (const field of ["qty", "rate"]) {
			const input = document.querySelector(`.rfq-${field}[data-idx="${row.idx}"]`);
			input.value = row[field] == null ? "" : String(row[field]);
			input.disabled = !editable;
			input.inputMode = "decimal";
		}
	}
	notes.value = draft.terms || "";
	notes.disabled = !editable;
	notes.maxLength = 20000;
	referenceInput.value = draft.quotation_number || "";
	currencyInput.value = currency;
	exchangeInput.value = draft.conversion_rate == null ? "" : String(draft.conversion_rate);
	[referenceInput, currencyInput].forEach(input => { input.disabled = !editable; });
	// ERPNext's daily rate for the chosen currency; the supplier may keep or overwrite it.
	let dailyRate = null;
	const exchangeHelp = document.querySelector("#supplier-exchange-rate-help");
	const exchangeGroup = exchangeInput.closest(".form-group");
	function updateCurrencyDisplay() {
		const foreign = currency !== companyCurrency;
		exchangeInput.disabled = !editable || !foreign;
		if (!foreign) { exchangeInput.value = "1"; draft.conversion_rate = 1; }
		// A same-currency quote has nothing to convert, so the rate field is hidden.
		if (exchangeGroup) exchangeGroup.hidden = !foreign;
		const current = exchangeInput.value.trim();
		let help = "1 " + escape(currency) + " = " + escape(current || "…") + " " + escape(companyCurrency);
		if (foreign && dailyRate && dailyRate.currency === currency) {
			if (dailyRate.rate) {
				help = __("ERPNext daily rate {0}: 1 {1} = {2} {3}.", [escape(dailyRate.date), escape(currency), escape(dailyRate.rate), escape(companyCurrency)]);
				if (editable && Number(current) !== dailyRate.rate) {
					help += ` <a href="#" class="supplier-use-daily-rate">${__("Use daily rate")}</a>`;
				} else if (editable) {
					help += " " + __("You can change it.");
				}
			} else {
				help = __("No daily rate available for {0}. Enter your rate.", [escape(currency)]);
			}
		}
		exchangeHelp.innerHTML = help;
		document.querySelectorAll(".supplier-quote-currency, .supplier-quote-total-currency").forEach(span => { span.textContent = currency; });
	}
	async function fetchDailyRate(fill) {
		const requested = currency;
		if (!editable || requested === companyCurrency) return;
		try {
			const response = await frappe.call({method: api + "exchange_rate", type: "POST", args: {rfq_name: draft.name, supplier: draft.supplier, currency: requested}});
			if (requested !== currency) return; // the supplier picked another currency meanwhile
			dailyRate = {currency: requested, rate: response.message.rate, date: response.message.date};
			if (fill && dailyRate.rate) {
				exchangeInput.value = String(dailyRate.rate);
				markDirty();
			}
		} catch (_) {
			dailyRate = {currency: requested, rate: null};
		}
		updateCurrencyDisplay();
	}
	exchangeHelp.addEventListener("click", event => {
		if (!event.target.closest(".supplier-use-daily-rate") || !dailyRate || !dailyRate.rate) return;
		event.preventDefault();
		exchangeInput.value = String(dailyRate.rate);
		markDirty();
	});
	updateCurrencyDisplay();
	updateTotal();
	// Fill a missing rate for a foreign-currency draft; always fetch so the hint can compare.
	if (editable && currency !== companyCurrency) fetchDailyRate(exchangeInput.value.trim() === "");
	const availability = state.rfq_status.availability;
	showStatus(availability !== "open" ? state.rfq_status.label + " · " + __("Read-only") : !editable ? __("Submitted · Read-only") : state.saved_at ? __("Draft saved") : __("Opened · No reply yet"));
	if (state.tracking_enabled) {
		frappe.call({method: "upande_procurement.supplier_portal.status.mark_opened", type: "POST", args: {rfq_name: draft.name, supplier: draft.supplier}})
			.then(response => {
				const metadata = response.message;
				sessionStorage.setItem("supplier-rfq-list-refresh", "1");
				if (metadata.availability === "open" && metadata.response_key === "opened" && revision > 0) return;
				state.rfq_status = metadata;
				status.dataset.state = metadata.key;
				document.querySelectorAll(".supplier-rfq-dates[data-availability]").forEach(row => { row.dataset.availability = metadata.availability; });
				if (metadata.availability !== "open" || metadata.response_key === "submitted") {
					editable = false;
					[referenceInput, currencyInput, exchangeInput, notes, ...document.querySelectorAll(".rfq-qty, .rfq-rate")].forEach(input => { input.disabled = true; });
					enableButtons();
					showStatus(metadata.label + " · " + __("Read-only"));
				}
			})
			.catch(() => { /* Tracking failure does not discard the supplier's work. */ });
	}
	document.addEventListener("supplier-rfq-expired", () => {
		if (state.rfq_status.availability === "closed") return;
		editable = false;
		[referenceInput, currencyInput, exchangeInput, notes, ...document.querySelectorAll(".rfq-qty, .rfq-rate")].forEach(input => { input.disabled = true; });
		enableButtons();
		status.dataset.state = "expired";
		showStatus(__("Expired · Read-only"));
	});
	function markDirty() {
		if (!editable) return;
		dirty = true;
		showStatus(__("Unsaved changes"));
		try { collect(); updateCurrencyDisplay(); } catch (_) { /* Save/Review displays validation errors. */ }
	}
	$(".rfq-qty, .rfq-rate, .terms-feedback, #supplier-quotation-number, #supplier-exchange-rate").on("input", markDirty);
	currencyInput.addEventListener("change", () => {
		currency = currencyInput.value;
		exchangeInput.value = currency === companyCurrency ? "1" : "";
		updateCurrencyDisplay();
		markDirty();
		frappe.show_alert({message: __("Currency changed. Check your unit prices."), indicator: "orange"});
		fetchDailyRate(true);
	});
	window.addEventListener("beforeunload", event => {
		if (dirty) { event.preventDefault(); event.returnValue = ""; }
	});
	async function persist(method) {
		const body = collect();
		busy = true; enableButtons();
		try {
			const response = await frappe.call({method: api + method, type: "POST", args: {doc: body, revision}});
			const result = response.message;
			state.rfq_status = result.rfq_status;
			status.dataset.state = result.rfq_status.key;
			revision = result.revision;
			dirty = false;
			sessionStorage.setItem("supplier-rfq-list-refresh", "1");
			Object.assign(draft, result.body);
			currency = result.currency;
			currencyInput.value = currency;
			referenceInput.value = result.quotation_number;
			exchangeInput.value = result.conversion_rate == null ? "" : String(result.conversion_rate);
			updateCurrencyDisplay();
			for (const row of draft.items) for (const field of ["qty", "rate"]) {
				document.querySelector(`.rfq-${field}[data-idx="${row.idx}"]`).value = row[field] == null ? "" : String(row[field]);
			}
			updateTotal();
			showStatus(__("Draft saved"));
			return result;
		} finally { busy = false; enableButtons(); }
	}
	function displayError(error) {
		if (error instanceof Error && error.message) frappe.msgprint({title: __("Response not sent"), message: escape(error.message), indicator: "red"});
	}
	// The bar under the item list repeats the header buttons for long RFQs.
	document.querySelectorAll(".supplier-bottom-actions [data-supplier-action]").forEach(button => {
		button.addEventListener("click", () => {
			const target = button.dataset.supplierAction === "save" ? saveButton : reviewButton;
			if (target && !target.disabled) target.click();
		});
	});
	if (saveButton) saveButton.addEventListener("click", async () => {
		try { await persist("save_draft"); frappe.show_alert({message: __("Draft saved"), indicator: "green"}); }
		catch (error) { displayError(error); }
	});
	if (reviewButton) reviewButton.addEventListener("click", async () => {
		try {
			const review = await persist("review_response");
			let sending = false;
			const rows = review.items.map((row, index) => `<tr><td>${index + 1}</td><td>${escape(row.item_name)}</td><td>${escape(row.qty)}</td><td>${escape(row.uom)}</td><td>${money(row.rate)}</td><td>${money(row.amount)}</td><td>${escape(row.required_date)}</td></tr>`).join("");
			const termsSection = review.buyer_terms ? `<details><summary>${__("Terms & delivery")}</summary>${review.buyer_terms}</details>` : "";
			const dialog = new frappe.ui.Dialog({
				title: __("Confirm submission"), size: "extra-large",
				primary_action_label: __("Submit"),
				primary_action: async () => {
					if (sending) return;
					sending = true; dialog.disable_primary_action();
					try {
						const response = await frappe.call({method: api + "send_response", type: "POST", args: {rfq_name: draft.name, supplier: draft.supplier, revision: review.revision}});
						dirty = false;
						sessionStorage.setItem("supplier-rfq-list-refresh", "1");
						window.location.assign("/supplier-quotations/" + encodeURIComponent(response.message.quotation));
					} catch (error) { sending = false; dialog.enable_primary_action(); displayError(error); }
				},
				secondary_action_label: __("Cancel"),
				secondary_action: () => dialog.hide(),
			});
			dialog.$body.html(`<div class="supplier-review"><p>${__("Check your quotation before submitting.")}</p><p><strong>${__("Quotation Number")}:</strong> ${escape(review.quotation_number || __("Not provided"))}<br><strong>${__("Quotation Currency")}:</strong> ${escape(review.currency)}${review.currency === review.company_currency ? "" : `<br><strong>${__("Exchange Rate")}:</strong> 1 ${escape(review.currency)} = ${escape(review.conversion_rate)} ${escape(review.company_currency)}${dailyRate && dailyRate.currency === review.currency && dailyRate.rate && Number(review.conversion_rate) !== dailyRate.rate ? ` <span class="text-muted">(${__("ERPNext daily rate {0}", [escape(dailyRate.rate)])})</span>` : ""}`}</p><div class="table-responsive"><table class="table table-bordered"><thead><tr><th>#</th><th>${__("Item")}</th><th>${__("Qty")}</th><th>${__("UOM")}</th><th>${__("Rate")}</th><th>${__("Amount")}</th><th>${__("Required date")}</th></tr></thead><tbody>${rows}</tbody></table></div><p><strong>${__("Item total")}: ${escape(currency)} ${money(review.net_total)}</strong></p>${review.currency === review.company_currency ? "" : `<p>${__("Equivalent")}: ${escape(review.company_currency)} ${money(review.base_net_total, state.base_amount_precision)}</p>`}<p class="text-muted">${__("VAT and delivery charges in notes are excluded from this total.")}</p>${termsSection}<h5>${__("Your notes")}</h5><p class="supplier-review-notes">${escape(review.body.terms)}</p><p><strong>${__("Submitted quotations are read-only.")}</strong></p></div>`);
			dialog.show();
		} catch (error) { displayError(error); }
	});
});
