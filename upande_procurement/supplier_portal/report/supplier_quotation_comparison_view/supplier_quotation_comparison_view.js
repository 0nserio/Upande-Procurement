// Copyright (c) 2026, Upande and contributors
// For license information, please see license.txt

(() => {
	const METHOD = "upande_procurement.purchasing.comparison.create_purchase_orders";
	// picks[rfq_item] = { supplier_key: qty, ... }, keyed by RFQ item row (unique across RFQs).
	// An item can be split between suppliers; "Qty to order" is the read-only total of its picks.
	const state = { picks: {}, button: null };
	const EPS = 1e-9;

	const esc = (value) => frappe.utils.escape_html(value == null ? "" : String(value));
	const report = () => frappe.query_report;
	const item_rows = () => (report().data || []).filter((row) => row.row_type === "item");
	const row_of = (rfq_item) => item_rows().find((row) => row.rfq_item === rfq_item);
	const supplier_columns = () => (report().columns || []).filter((col) => /^s\d+$/.test(col.fieldname));
	const column_of = (key) => supplier_columns().find((col) => col.fieldname === key);
	// Requested less what is already on purchase orders.
	const still_to_order = (row) => flt(row.to_order);
	const allocations = (row) => state.picks[row.rfq_item] || {};
	const allocated = (row, except_key) =>
		Object.entries(allocations(row)).reduce((sum, [key, qty]) => sum + (key === except_key ? 0 : qty), 0);
	// Bulk ticks skip items with nothing left to order (already on a purchase order).
	const open_rows = () => item_rows().filter((row) => still_to_order(row) > 0);

	const CSS = `
		.sqc-cell { display: flex; align-items: center; justify-content: flex-end; gap: 6px; margin: 0;
			width: 100%; cursor: pointer; font-weight: normal; border-radius: 4px; padding: 0 4px; }
		.sqc-cell input { margin: 0; cursor: pointer; }
		.sqc-best { color: var(--green-600); font-weight: 600; }
		.sqc-worst { color: var(--red-600); }
		.sqc-picked { background: var(--blue-50); box-shadow: inset 0 0 0 1.5px var(--blue-500); }
		.sqc-alloc { color: var(--blue-700); font-weight: 700; text-decoration: underline dotted; }
		.sqc-part { color: var(--text-muted); font-size: var(--text-xs); }
		.sqc-under { color: var(--orange-600); font-weight: 600; }
		.sqc-over { color: var(--red-600); font-weight: 600; }
		.sqc-done { color: var(--green-600); font-weight: 600; }
		.sqc-sum { font-weight: 600; }
		.sqc-dialog table { width: 100%; }
		.sqc-dialog td, .sqc-dialog th { padding: 4px 6px; border-bottom: 1px solid var(--border-color); }
		.sqc-dialog .num { text-align: right; white-space: nowrap; }
		.sqc-dialog .sqc-warn { color: var(--red-600); }
		.sqc-dialog .sqc-note { color: var(--orange-600); }
		.sqc-dialog h6 { margin: 14px 0 4px; }
	`;

	function refresh_cells() {
		// Redraw the Qty to order and supplier cells from state (ticks, quantities);
		// keeps sorting, column filters and scroll position.
		const dt = report().datatable;
		if (dt) {
			const redraw = (cell) => {
				const id = dt.datamanager.getColumn(cell.colIndex)?.id || "";
				if (id === "qty" || /^s\d+$/.test(id)) dt.cellmanager.refreshCell(cell, true);
			};
			dt.datamanager.getRows().forEach((row) => row.forEach(redraw));
		}
		update_button();
	}

	function update_button() {
		const count = item_rows().reduce((sum, row) => sum + Object.keys(allocations(row)).length, 0);
		state.button?.text(
			count ? __("Create Purchase Orders ({0})", [count]) : __("Create Purchase Orders")
		);
	}

	function set_pick(rfq_item, key, qty) {
		const picks = (state.picks[rfq_item] = state.picks[rfq_item] || {});
		if (qty > 0) picks[key] = qty;
		else delete picks[key];
		if (!Object.keys(picks).length) delete state.picks[rfq_item];
	}

	function ask_quantity(row, key) {
		const quote = row.quotes[key];
		const column = column_of(key);
		const others = allocated(row, key);
		const current = allocations(row)[key];
		const open = Math.max(0, still_to_order(row) - others);
		const fallback = Math.min(open > EPS ? open : still_to_order(row), quote.available);
		const dialog = new frappe.ui.Dialog({
			title: __("How many from {0}?", [column?.label || key]),
			fields: [
				{
					fieldtype: "HTML",
					fieldname: "info",
					options: `<p class="text-muted">${esc(row.item_name)} · ${format_currency(
						quote.price,
						row.company_currency
					)} / ${esc(row.uom)}<br>${__(
						"Still to order {0}; already given to other suppliers {1}.",
						[format_number(still_to_order(row)), format_number(others)]
					)}<br>${__("Up to {0} can be ordered from this quotation.", [
						format_number(quote.available),
					])}</p>`,
				},
				{
					fieldtype: "Float",
					fieldname: "qty",
					label: __("Quantity ({0})", [row.uom]),
					reqd: 1,
					default: current || fallback,
				},
			],
			primary_action_label: __("Set"),
			primary_action({ qty }) {
				qty = flt(qty);
				if (qty <= 0) {
					frappe.msgprint(__("Enter a quantity above zero, or untick the price."));
					return;
				}
				if (qty > quote.available + EPS) {
					frappe.msgprint(
						__("Only {0} can be ordered from this quotation.", [format_number(quote.available)])
					);
					return;
				}
				set_pick(row.rfq_item, key, qty);
				dialog.hide();
			},
		});
		dialog.onhide = () => refresh_cells(); // also clears the tick if the dialog was cancelled
		dialog.show();
	}

	function tick_all(choose_key) {
		open_rows().forEach((row) => {
			const key = choose_key(row);
			if (!key || !row.quotes[key]) return;
			const qty = Math.min(still_to_order(row), row.quotes[key].available);
			if (qty <= EPS) return;
			delete state.picks[row.rfq_item];
			set_pick(row.rfq_item, key, qty);
		});
		refresh_cells();
	}

	function tick_supplier() {
		const options = supplier_columns().map((col) => ({ label: col.label, value: col.fieldname }));
		if (!options.length) return;
		frappe.prompt(
			{
				fieldname: "supplier",
				fieldtype: "Select",
				label: __("Supplier"),
				options,
				default: options[0].value,
				reqd: 1,
			},
			({ supplier }) => tick_all(() => supplier),
			__("Order every item from one supplier"),
			__("Tick")
		);
	}

	function selected_lines() {
		const lines = [];
		item_rows().forEach((row) => {
			Object.entries(allocations(row)).forEach(([key, qty]) => {
				const quote = row.quotes[key];
				if (!quote) return;
				lines.push({
					row,
					key,
					quote,
					column: column_of(key),
					qty,
					not_lowest: Object.keys(row.quotes).length > 1 && quote.rank !== "best",
				});
			});
		});
		return lines;
	}

	function summary_html(lines) {
		const currency = item_rows()[0]?.company_currency;
		const money = (value) => format_currency(value, currency);
		const groups = {};
		lines.forEach((line) => (groups[line.key] = groups[line.key] || []).push(line));
		let html = `<div class="sqc-dialog">`;

		const mismatched = [...new Set(lines.map((line) => line.row))].filter(
			(row) => Math.abs(allocated(row) - still_to_order(row)) > EPS
		);
		if (mismatched.length) {
			html += `<p class="sqc-note">${__(
				"Ordering a different quantity than is still to order (requested less already ordered) for:"
			)} ${mismatched
				.map(
					(row) =>
						`${esc(row.item_name)} (${format_number(allocated(row))} / ${format_number(
							still_to_order(row)
						)})`
				)
				.join(", ")}</p>`;
		}

		Object.values(groups).forEach((group) => {
			const col = group[0].column;
			const total = group.reduce((sum, line) => sum + line.quote.price * line.qty, 0);
			const notes = [];
			if (col.draft) notes.push(__("draft quotation, it will be submitted first"));
			if (col.expired) notes.push(`<span class="sqc-warn">${__("expired")}</span>`);
			html += `<h6>${esc(col.label)} · ${esc(col.quotation)}${
				notes.length ? ` <small class="text-muted">(${notes.join(", ")})</small>` : ""
			}</h6><table><tr><th>${__("Item")}</th><th class="num">${__("Qty")}</th><th class="num">${__(
				"Price"
			)}</th><th class="num">${__("Amount")}</th></tr>`;
			group.forEach((line) => {
				const warn = [];
				if (line.not_lowest) {
					const low = line.row.quotes[line.row.best_key];
					warn.push(__("not the lowest ({0})", [money(low.price)]));
				}
				if (line.qty > line.quote.available + EPS) {
					warn.push(
						__("only {0} can be ordered from this quotation", [
							format_number(line.quote.available),
						])
					);
				}
				html += `<tr><td>${esc(line.row.item_name)}${
					warn.length ? `<br><small class="sqc-warn">${warn.join("; ")}</small>` : ""
				}</td><td class="num">${format_number(line.qty)} ${esc(
					line.row.uom
				)}</td><td class="num">${money(line.quote.price)}</td><td class="num">${money(
					line.quote.price * line.qty
				)}</td></tr>`;
			});
			html += `<tr><td colspan="3"><b>${__("Total")}</b></td><td class="num"><b>${money(
				total
			)}</b></td></tr></table>`;
		});
		const selected = lines.reduce((sum, line) => sum + line.quote.price * line.qty, 0);
		const lowest = lines.reduce((sum, line) => sum + line.row.lowest * line.qty, 0);
		html += `<p class="text-muted" style="margin-top: 12px">${__(
			"Selected {0} · lowest prices for the same items {1}. A PDF of this comparison is attached to every purchase order.",
			[money(selected), money(lowest)]
		)}</p></div>`;
		return html;
	}

	function create_purchase_orders() {
		const lines = selected_lines();
		if (!lines.length) {
			frappe.msgprint(__("Tick a price and enter a quantity for each item you want to order."));
			return;
		}
		const need_reason = lines.some((line) => line.not_lowest);
		const suppliers = new Set(lines.map((line) => line.key)).size;
		const dialog = new frappe.ui.Dialog({
			title: __("Create Purchase Orders"),
			size: "large",
			fields: [
				{ fieldtype: "HTML", fieldname: "summary", options: summary_html(lines) },
				{
					fieldtype: "Small Text",
					fieldname: "reason",
					label: __("Reason for choosing these suppliers"),
					reqd: need_reason ? 1 : 0,
					description: need_reason
						? __("Some items are not at the lowest price. The reason is saved on each purchase order.")
						: __("Optional. Saved on each purchase order with the comparison."),
				},
			],
			primary_action_label:
				suppliers === 1
					? __("Create 1 Purchase Order")
					: __("Create {0} Purchase Orders", [suppliers]),
			primary_action(values) {
				frappe.call({
					method: METHOD,
					type: "POST",
					freeze: true,
					freeze_message: __("Creating purchase orders…"),
					args: {
						request_for_quotation: report().get_filter_value("request_for_quotation"),
						include_drafts: report().get_filter_value("include_drafts") ? 1 : 0,
						reason: values.reason || "",
						selections: lines.map((line) => ({
							rfq_item: line.row.rfq_item,
							supplier_key: line.key,
							sq_item: line.quote.sq_item,
							qty: line.qty,
						})),
					},
					callback(r) {
						if (!r.message) return;
						dialog.hide();
						lines.forEach((line) => {
							delete state.picks[line.row.rfq_item];
						});
						const list = r.message
							.map(
								(po) =>
									`<li><a href="/app/purchase-order/${encodeURIComponent(
										po.name
									)}">${esc(po.name)}</a> · ${esc(po.supplier_name)} · ${po.items} ${__(
										"items"
									)} · ${esc(po.grand_total)}</li>`
							)
							.join("");
						frappe.msgprint({
							title: __("Purchase orders created"),
							indicator: "green",
							message: `<ul>${list}</ul><p class="text-muted">${__(
								"Drafts, with the comparison PDF attached."
							)}</p>`,
						});
						report().refresh();
					},
				});
			},
		});
		dialog.show();
	}

	function format_qty_cell(data) {
		// Read-only: what you ticked across suppliers. Green when it covers what is still to order,
		// orange when it is less, red when it is more.
		const given = allocated(data);
		if (!Object.keys(allocations(data)).length) return "";
		const open = still_to_order(data);
		const cls = Math.abs(given - open) <= EPS ? "sqc-done" : given < open ? "sqc-under" : "sqc-over";
		const split = Object.entries(allocations(data))
			.map(([key, qty]) => `${column_of(key)?.label || key}: ${format_number(qty)}`)
			.join(" · ");
		return `<div style="text-align: right" class="${cls}" title="${esc(
			__("{0}. Still to order {1}.", [split, format_number(open)])
		)}">${format_number(given)}</div>`;
	}

	function format_supplier_cell(value, column, data) {
		const key = column.fieldname;
		const currency = data.company_currency;
		if (data.row_type === "item") {
			const quote = data.quotes && data.quotes[key];
			if (!quote) return `<span class="text-muted" title="${__("Not quoted")}">—</span>`;
			const tips = [];
			if (quote.currency !== currency) {
				tips.push(`${quote.currency} ${format_number(quote.rate)} × ${quote.conversion_rate}`);
			}
			tips.push(__("Quoted {0} {1}", [format_number(quote.quoted_qty), data.uom]));
			if (quote.available < quote.quoted_qty) {
				tips.push(__("{0} still to order", [format_number(quote.available)]));
			}
			const qty = allocations(data)[key];
			const part =
				!qty && quote.quoted_qty < flt(data.requested)
					? ` <span class="sqc-part">(${format_number(quote.quoted_qty)})</span>`
					: "";
			const alloc = qty
				? `<span class="sqc-alloc" data-item="${esc(data.rfq_item)}" data-col="${esc(
						key
				  )}" title="${__("Change quantity")}">${format_number(qty)} ×</span>`
				: "";
			const rank = quote.rank === "best" ? "sqc-best" : quote.rank === "worst" ? "sqc-worst" : "";
			return `<label class="sqc-cell ${rank} ${qty ? "sqc-picked" : ""}" title="${esc(
				tips.join(" · ")
			)}"><input type="checkbox" class="sqc-pick" data-item="${esc(
				data.rfq_item
			)}" data-col="${esc(key)}" ${qty ? "checked" : ""}>${part}${alloc}<span>${format_currency(
				value,
				currency
			)}</span></label>`;
		}
		const flags = (data.flags && data.flags[key]) || {};
		if (data.row_type === "total") {
			const cls = flags.best_single ? "sqc-best" : "";
			return `<div class="sqc-sum ${cls}" style="text-align: right">${format_currency(
				value,
				currency
			)}</div>`;
		}
		const cls = data.row_type === "wins" && flags.most_wins ? "sqc-best" : "";
		return `<div class="sqc-sum ${cls}" style="text-align: right">${esc(value ?? "")}</div>`;
	}

	frappe.query_reports["Supplier Quotation Comparison View"] = {
		filters: [
			{
				fieldname: "request_for_quotation",
				label: __("Request for Quotation"),
				fieldtype: "Link",
				options: "Request for Quotation",
				reqd: 1,
				get_query: () => ({ filters: { docstatus: 1 } }),
			},
			{
				fieldname: "include_drafts",
				label: __("Include draft quotations"),
				fieldtype: "Check",
				default: 1,
			},
		],

		onload(query_report) {
			frappe.dom.set_style(CSS, "supplier-quotation-comparison-view");
			state.button = query_report.page.add_inner_button(
				__("Create Purchase Orders"),
				create_purchase_orders
			);
			query_report.page.add_inner_button(
				__("Tick lowest prices"),
				() => tick_all((row) => row.best_key),
				__("Actions")
			);
			query_report.page.add_inner_button(
				__("Order every item from one supplier"),
				tick_supplier,
				__("Actions")
			);
			query_report.page.add_inner_button(
				__("Clear ticks"),
				() => {
					state.picks = {};
					refresh_cells();
				},
				__("Actions")
			);
			$(query_report.page.wrapper)
				.off(".sqc")
				.on("click.sqc", ".sqc-alloc", (event) => {
					// the quantity on a ticked price: change it without unticking
					event.preventDefault();
					event.stopPropagation();
					const row = row_of(event.currentTarget.dataset.item);
					if (row) ask_quantity(row, event.currentTarget.dataset.col);
				})
				.on("change.sqc", "input.sqc-pick", (event) => {
					const el = event.currentTarget;
					const row = row_of(el.dataset.item);
					if (!row) return;
					if (el.checked) {
						ask_quantity(row, el.dataset.col);
					} else {
						set_pick(row.rfq_item, el.dataset.col, 0);
						refresh_cells();
					}
				});
		},

		formatter(value, row, column, data, default_formatter) {
			if (!data) return default_formatter(value, row, column, data);
			if (/^s\d+$/.test(column.fieldname)) return format_supplier_cell(value, column, data);
			if (data.row_type !== "item") {
				return column.fieldname === "item_name" ? `<span class="sqc-sum">${esc(value)}</span>` : "";
			}
			if (column.fieldname === "qty") return format_qty_cell(data);
			if (column.fieldname === "orders") {
				return (value || "")
					.split(", ")
					.filter(Boolean)
					.map(
						(name) =>
							`<a href="/app/purchase-order/${encodeURIComponent(name)}">${esc(name)}</a>`
					)
					.join(", ");
			}
			return default_formatter(value, row, column, data);
		},

		get_datatable_options(options) {
			return Object.assign(options, { cellHeight: 36 });
		},

		after_datatable_render() {
			const rows = new Set(item_rows().map((row) => row.rfq_item));
			Object.keys(state.picks).forEach((key) => rows.has(key) || delete state.picks[key]);
			update_button();
		},
	};
})();
