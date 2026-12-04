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
	// Commas are accepted only as thousands separators (1,200 or 12,500.50); "1,5" is refused, not guessed.
	const parseNumber = (raw) => {
		const text = String(raw).trim();
		if (text === "") return null;
		if (text.includes(",") && !/^\d{1,3}(,\d{3})+(\.\d+)?$/.test(text)) return NaN;
		return Number(text.replace(/,/g, ""));
	};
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
				const value = parseNumber(raw);
				if (value !== null && (!Number.isFinite(value) || value < 0)) {
					input.focus();
					throw new Error(__("Row {0}: enter a valid number, like 1200 or 1,200.50.", [row.idx]));
				}
				row[field] = value;
			}
		}
		draft.quotation_number = referenceInput.value;
		currency = currencyInput.value;
		draft.currency = currency;
		const rawExchange = exchangeInput.value.trim();
		const fx = currency === companyCurrency ? 1 : parseNumber(rawExchange);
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
	referenceInput.value = draft.quotation_number || "";
	currencyInput.value = currency;
	exchangeInput.value = draft.conversion_rate == null ? "" : String(draft.conversion_rate);
	referenceInput.disabled = !editable;
	// A supplier with a Billing Currency quotes in it; purchasing sets it, not the supplier.
	currencyInput.disabled = !editable || Boolean(state.currency_locked);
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
				if (editable && parseNumber(current) !== dailyRate.rate) {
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
	// Remove / add back: a removed item has no quantity. Only this RFQ's own rows can be added back.
	const rowFor = idx => document.querySelector(`.rfq-item[data-idx="${idx}"]`);
	const addBox = document.querySelector(".supplier-add-item");
	const addSelect = document.querySelector("#supplier-add-item-select");
	const quotedCount = document.querySelector("#supplier-quoted-count");
	const isRemoved = row => row.qty == null || row.qty === 0;
	function renderRows() {
		let number = 0;
		for (const row of draft.items) {
			const tr = rowFor(row.idx);
			if (!tr) continue;
			tr.hidden = isRemoved(row);
			if (!tr.hidden) tr.querySelector(".supplier-item-number").textContent = ++number;
			tr.querySelector(".supplier-remove-item").hidden = !editable;
			const requested = tr.querySelector(".supplier-requested");
			if (requested) requested.hidden = tr.hidden || Number(row.qty) === Number(tr.dataset.requested);
		}
		const removed = draft.items.filter(isRemoved);
		for (const option of addSelect.options) {
			if (option.value) option.hidden = option.disabled = !removed.some(row => String(row.idx) === option.value);
		}
		addSelect.value = "";
		addBox.hidden = !editable || !removed.length;
		quotedCount.textContent = removed.length
			? __("{0} of {1} items", [draft.items.length - removed.length, draft.items.length])
			: __("{0} items", [draft.items.length]);
	}
	document.querySelectorAll(".supplier-remove-item").forEach(button => {
		button.addEventListener("click", () => {
			if (!editable) return;
			document.querySelector(`.rfq-qty[data-idx="${button.dataset.idx}"]`).value = "";
			markDirty();
			const row = draft.items.find(item => String(item.idx) === button.dataset.idx);
			if (row) row.qty = null;
			renderRows();
		});
	});
	document.querySelector("#supplier-add-item").addEventListener("click", () => {
		const idx = addSelect.value;
		const tr = idx && rowFor(idx);
		if (!editable || !tr) return;
		tr.querySelector(".rfq-qty").value = tr.dataset.requested;
		markDirty();
		const row = draft.items.find(item => String(item.idx) === idx);
		if (row) row.qty = Number(tr.dataset.requested);
		renderRows();
		tr.querySelector(".rfq-rate").focus();
	});
	// The supplier's own quotation PDF: attach, replace or remove while the draft is open.
	const documentLink = document.querySelector("#supplier-document-link");
	const documentNone = document.querySelector("#supplier-document-none");
	const documentInput = document.querySelector("#supplier-document-input");
	const documentChoose = document.querySelector("#supplier-document-choose");
	const documentRemove = document.querySelector("#supplier-document-remove");
	const maxDocumentBytes = 10 * 1024 * 1024;
	function renderDocument() {
		const file = state.attachment;
		documentLink.hidden = !file;
		documentNone.hidden = Boolean(file);
		if (file) {
			documentLink.href = file.url;
			documentLink.textContent = file.file_name + " · " + file.size;
		}
		documentChoose.hidden = !editable;
		documentChoose.textContent = file ? __("Replace PDF") : __("Attach PDF");
		documentRemove.hidden = !editable || !file;
		documentChoose.disabled = documentRemove.disabled = busy;
	}
	documentChoose.addEventListener("click", () => { if (editable && !busy) documentInput.click(); });
	documentInput.addEventListener("change", () => {
		const file = documentInput.files[0];
		documentInput.value = "";
		if (!file || !editable) return;
		if (!/\.pdf$/i.test(file.name)) { displayError(new Error(__("Only PDF files can be attached."))); return; }
		if (file.size > maxDocumentBytes) { displayError(new Error(__("The PDF must be 10 MB or smaller."))); return; }
		const reader = new FileReader();
		reader.onload = async () => {
			busy = true; enableButtons(); renderDocument();
			try {
				const response = await frappe.call({method: "upande_procurement.supplier_portal.attachments.upload_quotation_document", type: "POST", args: {rfq_name: draft.name, supplier: draft.supplier, filename: file.name, filedata: reader.result}});
				state.attachment = response.message;
				frappe.show_alert({message: __("PDF attached"), indicator: "green"});
			} catch (error) { displayError(error); }
			finally { busy = false; enableButtons(); renderDocument(); }
		};
		reader.onerror = () => displayError(new Error(__("The file could not be read. Choose the PDF again.")));
		reader.readAsDataURL(file);
	});
	documentRemove.addEventListener("click", async () => {
		if (!editable || busy || !state.attachment) return;
		busy = true; enableButtons(); renderDocument();
		try {
			await frappe.call({method: "upande_procurement.supplier_portal.attachments.remove_quotation_document", type: "POST", args: {rfq_name: draft.name, supplier: draft.supplier}});
			state.attachment = null;
		} catch (error) { displayError(error); }
		finally { busy = false; enableButtons(); renderDocument(); }
	});
	updateCurrencyDisplay();
	updateTotal();
	renderRows();
	renderDocument();
	// Fill a missing rate for a foreign-currency draft; always fetch so the hint can compare.
	if (editable && currency !== companyCurrency) fetchDailyRate(exchangeInput.value.trim() === "");
	const availability = state.rfq_status.availability;
	showStatus(availability !== "open" ? state.rfq_status.label + " · " + __("Read-only") : !editable ? __("Sent · Read-only") : state.saved_at ? __("Draft saved") : __("Opened · No reply yet"));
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
					[referenceInput, currencyInput, exchangeInput, ...document.querySelectorAll(".rfq-qty, .rfq-rate")].forEach(input => { input.disabled = true; });
					enableButtons();
					renderRows();
					showStatus(metadata.label + " · " + __("Read-only"));
				}
			})
			.catch(() => { /* Tracking failure does not discard the supplier's work. */ });
	}
	document.addEventListener("supplier-rfq-expired", () => {
		if (state.rfq_status.availability === "closed") return;
		editable = false;
		[referenceInput, currencyInput, exchangeInput, ...document.querySelectorAll(".rfq-qty, .rfq-rate")].forEach(input => { input.disabled = true; });
		enableButtons();
		renderRows();
		renderDocument();
		status.dataset.state = "expired";
		showStatus(__("Expired · Read-only"));
	});
	function markDirty() {
		if (!editable) return;
		dirty = true;
		showStatus(__("Unsaved changes"));
		try { collect(); updateCurrencyDisplay(); } catch (_) { /* Save/Review displays validation errors. */ }
	}
	$(".rfq-qty, .rfq-rate, #supplier-quotation-number, #supplier-exchange-rate").on("input", markDirty);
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
			renderRows();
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
			const quoted = review.items.filter(row => row.quoted);
			const notQuoted = review.items.filter(row => !row.quoted).map(row => escape(row.item_name)).join(", ");
			const rows = quoted.map((row, index) => `<tr><td>${index + 1}</td><td>${escape(row.item_name)}</td><td>${escape(row.qty)}</td><td>${escape(row.uom)}</td><td>${money(row.rate)}</td><td>${money(row.amount)}</td><td>${escape(row.required_date)}</td></tr>`).join("");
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
			dialog.$body.html(`<div class="supplier-review"><p>${__("Check your quotation before submitting.")}</p><p><strong>${__("Quotation Number")}:</strong> ${escape(review.quotation_number || __("Not provided"))}<br><strong>${__("Quotation Currency")}:</strong> ${escape(review.currency)}${review.currency === review.company_currency ? "" : `<br><strong>${__("Exchange Rate")}:</strong> 1 ${escape(review.currency)} = ${escape(review.conversion_rate)} ${escape(review.company_currency)}${dailyRate && dailyRate.currency === review.currency && dailyRate.rate && Number(review.conversion_rate) !== dailyRate.rate ? ` <span class="text-muted">(${__("ERPNext daily rate {0}", [escape(dailyRate.rate)])})</span>` : ""}`}</p><div class="table-responsive"><table class="table table-bordered"><thead><tr><th>#</th><th>${__("Item")}</th><th>${__("Qty")}</th><th>${__("UOM")}</th><th>${__("Rate")}</th><th>${__("Amount")}</th><th>${__("Required date")}</th></tr></thead><tbody>${rows}</tbody></table></div><p><strong>${__("Item total")}: ${escape(currency)} ${money(review.net_total)}</strong></p>${review.currency === review.company_currency ? "" : `<p>${__("Equivalent")}: ${escape(review.company_currency)} ${money(review.base_net_total, state.base_amount_precision)}</p>`}${notQuoted ? `<p class="text-muted">${__("Not included")}: ${notQuoted}</p>` : ""}<p><strong>${__("Your quotation document")}:</strong> ${state.attachment ? escape(state.attachment.file_name) : __("None attached")}</p>${termsSection}<p><strong>${__("Submitted quotations are read-only.")}</strong></p></div>`);
			dialog.show();
		} catch (error) { displayError(error); }
	});
});
