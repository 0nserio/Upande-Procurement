# Upande Procurement

A Frappe app that gives ERPNext suppliers a self-service portal for answering Requests for Quotation (RFQs).

Suppliers sign in, see the RFQs they are invited to, save a draft, and submit their prices. Each submission becomes a standard ERPNext **Supplier Quotation**, so purchasing compares quotes and raises Purchase Orders exactly as they do today.

The app changes no Frappe or ERPNext files. Switch it off, or uninstall it, and ERPNext's standard supplier pages come back.

---

## Contents

- [What the supplier quotation portal does](#what-the-supplier-quotation-portal-does)
- [Features](#features)
- [Requirements](#requirements)
- [Installation](#installation)
- [Configuration](#configuration)
- [How it works](#how-it-works)
- [Data model](#data-model)
- [ERPNext records it uses](#erpnext-records-it-uses)
- [Security model](#security-model)
- [Known limitations](#known-limitations)
- [Development](#development)
- [Roadmap](#roadmap)
- [License](#license)

---

## What the supplier quotation portal does

### The quotation, start to finish

| Step | Who | What happens |
|---|---|---|
| 1. Invite | Purchasing | Submits an RFQ in ERPNext as usual. Invited suppliers get the standard RFQ email; their portal users get the Supplier role automatically. |
| 2. Sign in | Supplier | Lands on `/portal`, not the Desk, and sees an **RFQ inbox** with a status and live countdown for each RFQ. |
| 3. Open | Supplier | Opening an RFQ is recorded (*Unopened → Opened*) so purchasing can see who has looked. |
| 4. Quote | Supplier | Enters a unit price per item, can offer a **smaller quantity**, **remove** items they can't supply and **add them back** (only the RFQ's own items), and adds their own quotation number. Prices may use thousands separators (`1,200`). |
| 5. Currency | Supplier | Can quote in another currency; the exchange rate is pre-filled from ERPNext's daily rate and can be changed. |
| 6. Attach | Supplier | Can attach **their own quotation as a PDF** (optional, up to 10 MB). |
| 7. Save | Supplier | Saves a **private draft** and comes back later. Purchasing doesn't see drafts. |
| 8. Review and submit | Supplier | Confirms a summary of what is and isn't quoted, then submits. The reply is locked. |
| 9. Quotation created | System | A **Draft Supplier Quotation** is created with only the quoted lines and the supplier's PDF attached. A changed exchange rate is noted on its timeline. |
| 10. Purchasing told | System | The RFQ's creator (and any purchasing mailbox you set) gets an **email** with the items quoted, total, exchange rate and the supplier's PDF. |
| 11. Compare and order | Purchasing | Standard ERPNext: review and submit the quotation, compare, create the Purchase Order. |
| 12. Follow up | Supplier | Sees the **purchase order** (delivery and invoicing progress) and **invoices**, downloads **PDFs**, and follows the **linked documents** RFQ › Quotation › Purchase order › Invoice on every page. |

### Rules it enforces

- **Deadline:** quotes close at a set time on the RFQ's Required Date, or as soon as purchasing ticks *Close Supplier Responses*. The server enforces it, whatever the browser shows.
- **Only the RFQ's items:** item, UOM and warehouse always come from the RFQ; prices and totals are recalculated on the server.
- **One reply per supplier per RFQ:** sending twice returns the same quotation; two open tabs can't overwrite each other.
- **Re-open on cancel:** if purchasing cancels or deletes the quotation, the supplier can quote again.

### What suppliers never see

- Other suppliers, their quotations, prices or documents.
- Internal statuses: quotations only show *Sent*; invoices show no payment status (no Paid, Unpaid, Overdue or outstanding amount); unknown statuses show nothing.
- Goods receipts, cost centres, price lists, workflow states, hold reasons, the quotation's Terms, or purchasing's own draft quotations.
- ERPNext's generic print and list APIs: PDFs come only from the portal, in the format you choose or a supplier-safe layout.

### What you control (Supplier Portal Settings)

- Portal on or off (off restores ERPNext's standard supplier pages).
- The closing time on the Required Date.
- Who is emailed on submission.
- The print format for supplier PDFs of orders, invoices and quotations.

---

## Features

**For suppliers**

- **Lands on the portal.** After signing in, a supplier goes straight to `/portal`, which links to their RFQs and quotations, instead of the Desk.
- **RFQ inbox** at `/rfq`. Each RFQ shows a status: *Unopened*, *Opened*, *Draft saved*, *Submitted*, *Closed* or *Expired*. Open RFQs also show a live countdown to the closing time. The inbox has search and paging.
- **Quote form** for each RFQ:
  - unit price per item;
  - quantities, which may be lower than requested;
  - **Remove** for items the supplier cannot supply, and **Add an item back** to restore them. Only the RFQ's own items can be added; nothing else;
  - the supplier's own quotation number;
  - prices with thousands separators (`1,200` or `12,500.50`). A comma that is not a thousands separator (`1,5`) is refused rather than guessed;
  - **their own quotation as a PDF** (optional, one file, up to 10 MB). It can be replaced or removed until submission, and is attached to the Supplier Quotation and to the email to purchasing.
- **Drafts.** Suppliers can save and come back later. A draft is private to the supplier and is not visible to purchasing.
- **Review before submitting.** Submitting opens a summary to confirm. Once confirmed, the quote is read-only.
- **Foreign-currency quotes.** The exchange rate is pre-filled with ERPNext's daily rate and can be changed by the supplier. If they change it, purchasing is told.
- **My quotations** at `/supplier-quotations`. Clicking an RFQ the supplier has already quoted opens that quotation directly.
- **Purchase orders** at `/purchase-orders` and **invoices** at `/purchase-invoices`, in the same style: order status in supplier wording (Awaiting delivery, Delivered · invoice pending, Completed), delivered/invoiced progress, items, taxes and totals, links between quotation, order and invoice, and a **Download PDF** button. PDFs (orders, invoices and quotations) come from the portal, in the print format chosen in Supplier Portal Settings or the portal's own supplier layout. Internal states are not shown: quotations only show *Sent*, and invoices show no payment status (Paid, Unpaid, Overdue).
- **Linked documents** on every RFQ, quotation, order and invoice page: RFQ › Quotation › Purchase order › Invoice, with a count per step (for example `RFQ (1) · Quotation (1) · Purchase order (1) · Invoice (5)`). It follows the item links in both directions (including through goods receipts, which are never shown) and only lists the signed-in supplier's own documents.

**For purchasing**

- **Email on submission** to the RFQ's creator and/or a purchasing mailbox, with the quoted items, total, exchange rate and the supplier's PDF attached. It needs an outgoing Email Account; if sending fails, the submission still goes through and the error is in *Error Log*.
- Each submission creates a **Draft Supplier Quotation** containing only the lines the supplier quoted. The supplier's user is recorded as its author.
- The portal never writes the quotation's **Terms**; that field stays for purchasing. If the supplier's exchange rate differs from ERPNext's daily rate, a comment is added to the quotation's timeline.
- If purchasing cancels or deletes a portal quotation, the supplier's response re-opens so they can quote again.
- Comparison and ordering use standard ERPNext: the *Supplier Quotation Comparison* report, then *Create → Purchase Order*.

## Requirements

| | Version |
|---|---|
| Frappe | v16 |
| ERPNext | v16 |
| Python | 3.14 (as required by Frappe v16) |

## Installation

```bash
cd ~/frappe-bench
bench get-app https://github.com/0nserio/Upande-Procurement.git
bench --site <your-site> install-app upande_procurement
bench --site <your-site> migrate
bench restart
```

Then turn the portal on in **Supplier Portal Settings** (see below). Until you do, nothing changes for anyone.

To remove it:

```bash
bench --site <your-site> uninstall-app upande_procurement
```

Uninstalling removes the app's custom field and clears the portal as suppliers' default landing page.

## Configuration

### 1. Supplier Portal Settings

Open **Supplier Portal Settings** in Desk (System Manager only).

| Setting | Purpose |
|---|---|
| Enable supplier portal | Turns the portal on for this site. While it is off, ERPNext's standard `/rfq` and `/supplier-quotations` pages are used. |
| Quotes close at | The time on each RFQ's **Required Date** when quoting closes, in the System Settings time zone. Default `23:59` (end of the day). |
| Track opened from | RFQs created before this show no Unopened/Opened status. Set automatically the first time the portal is enabled. |
| Email the RFQ's creator | On by default. The user who created the RFQ gets an email each time a supplier submits. |
| Also email | Extra addresses (one per line) that get every submission, for example a purchasing mailbox. |
| Purchase Order / Purchase Invoice / Supplier Quotation print format | The format used for the supplier's PDF. Leave empty for the portal's supplier layout, which shows only supplier-safe fields. |

Saving the settings with the portal enabled also prepares every existing supplier portal user (see step 4).

### 2. Portal Settings (standard ERPNext)

In **Portal Settings → Portal Menu**, make sure these items are enabled for the **Supplier** role:

| Route | Title |
|---|---|
| `/rfq` | Request for Quotations |
| `/supplier-quotations` | Supplier Quotation |
| `/purchase-orders` | Purchase Order |
| `/purchase-invoices` | Purchase Invoice |

### 3. Email

- **Email Account:** set up an outgoing account. To send RFQs from one shared address instead of each buyer's own, set *Buying Settings → Fixed Email*.
- **Email Template:** create an RFQ invitation template and select it on the RFQ. Useful variables:

| Variable | Contains |
|---|---|
| `{{ supplier_name }}` | Supplier name |
| `{{ name }}` | RFQ number |
| `{{ portal_link }}` | Button linking to the RFQ on the portal |
| `{{ update_password_link }}` | "Set password" link for new users |
| `{{ items }}` | Requested items (loop over rows) |
| `{{ terms }}` | Purchasing terms |
| `{{ company }}` | Buying company |

Do not type a fixed deadline or currency into the template. The portal shows the real closing time, and suppliers choose their currency.

### 4. Supplier access

A supplier can use the portal once their user is listed under **Supplier → Portal Users**. ERPNext adds the user, contact and portal-user link automatically when an RFQ is submitted with that supplier's email.

While the portal is enabled, the app makes sure every **Website User** linked to a supplier:

- has the **Supplier** role. ERPNext only adds it when a System Manager saves the Supplier, so RFQ-invited suppliers are otherwise locked out;
- has **Upande Procurement** as their default app, so they land on `/portal` after signing in.

Desk (System) users and disabled users are never changed.

## How it works

```
Purchasing                     Supplier (portal)                     ERPNext
──────────                     ─────────────────                     ───────
Submit RFQ ─────────────────▶ Invitation email
                               Sign in → /portal → /rfq inbox
                               Open RFQ ───────────────────────────▶ Supplier RFQ Activity (opened)
                               Save draft ─────────────────────────▶ Supplier RFQ Response (Draft)
                               Submit → review → Confirm ──────────▶ Draft Supplier Quotation
                                                                     Supplier RFQ Response (Sent, locked)
Review Draft SQ ◀──────────────────────────────────────────────────
Submit SQ → compare → PO                                             (standard ERPNext)
Cancel / delete SQ ────────────────────────────────────────────────▶ Response re-opened for the supplier
```

- **Pages.** The app registers a `page_renderer` hook. When the portal is enabled and the visitor is a portal supplier, ERPNext's `/rfq`, `/supplier-quotations`, `/purchase-orders` and `/purchase-invoices` routes (and their `/<name>` pages) are served by the app's pages. Everyone else (purchasing staff, guests, sites with the portal off) gets ERPNext's standard pages. Links in ERPNext's RFQ emails keep working unchanged.
- **Closing.** An RFQ stops accepting quotes at the closing time on its Required Date, or as soon as purchasing ticks **Close Supplier Responses** on the RFQ. Suppliers can still view a closed RFQ.
- **Partial quotes.** A removed item (no quantity) is not quoted. At least one item must be quoted, and each quoted item needs a price. Purchase orders and invoices are read-only on the portal; only submitted ones are listed.
- **Concurrency.**
  - Every save carries a revision number, so a draft open in two tabs cannot silently overwrite itself.
  - Submitting row-locks the RFQ and the response.
  - Sending twice returns the existing quotation instead of creating a second one.

## Data model

| DocType | One record per | Key fields |
|---|---|---|
| **Supplier Portal Settings** (single) | site | `enabled`, `closing_time`, `track_opened_from` |
| **Supplier RFQ Response** | RFQ + supplier | `rfq`, `supplier`, `status` (Draft / Sent), `revision`, `reviewed_revision`, `response_json`, `supplier_quotation`, `sent_by`, `sent_at` |
| **Supplier RFQ Activity** | RFQ + supplier | `rfq`, `supplier`, `first_opened_at/by`, `last_opened_at/by` |

**Custom field** (created on install and migrate):

| DocType | Field | Type | Purpose |
|---|---|---|---|
| Request for Quotation | `custom_supplier_portal_closed` (Close Supplier Responses) | Check | Close the RFQ to suppliers before its deadline |

Only System Managers can open the three DocTypes in Desk. Suppliers reach them only through the portal's server methods.

## ERPNext records it uses

The app adds no parallel purchasing records. Everything ends up in standard ERPNext fields.

| ERPNext DocType | Fields read or written |
|---|---|
| Request for Quotation | `name`, `company`, `docstatus`, `schedule_date` (Required Date), `terms`, `items` (item, qty, UOM, schedule date, description) |
| Request for Quotation Supplier | `supplier` |
| Supplier | `supplier_name`, `default_currency`, `default_price_list`, `portal_users` |
| Supplier Quotation | `supplier`, `company`, `currency`, `conversion_rate`, `quotation_number`, `buying_price_list`, `items` (`request_for_quotation`, `material_request`, `warehouse`, `qty`, `rate`) |
| Purchase Order (read-only) | `status`, `transaction_date`, `schedule_date`, `per_received`, `per_billed`, `items`, `taxes`, totals, `terms` |
| Purchase Invoice (read-only) | `status`, `bill_no`, `bill_date`, `posting_date`, `due_date`, `outstanding_amount`, `items`, `taxes`, totals |
| User | `roles` (Supplier), `default_app` |
| Currency Exchange / Currency Exchange Settings | daily buying rate, via `erpnext.setup.utils.get_exchange_rate` |
| Portal Settings, Buying Settings, Email Template, Email Account | configuration only |

Supplier Quotations are built with ERPNext's own RFQ helpers (`add_items`, `validate_existing_supplier_quotation`). Item defaults, warehouses and pricing therefore follow your existing ERPNext setup.

## Security model

- Every portal endpoint checks all of the following before it reads or writes anything:
  - the user is signed in and has the **Supplier** role;
  - the user is a **Portal User** of the supplier;
  - that supplier is **invited** on the RFQ;
  - the RFQ is **submitted**.
- Write endpoints also check that the RFQ is still open.
- The `?supplier=` URL parameter is checked against the user's own suppliers. Changing it to another supplier returns *Not Permitted*.
- Prices, quantities and totals are re-validated and re-calculated on the server. Browser values are never trusted. Item, UOM and warehouse always come from the RFQ row.
- Suppliers get no Desk access and no read access to Items, Accounts or other suppliers' quotations. The two lookups that need more access, building the quotation and fetching the daily exchange rate, run in a short system context after the supplier has been authorized.
- ERPNext's one-click "Make Quotation" endpoint is refused for portal suppliers, so the deadline, review and partial-quote rules cannot be bypassed.
- Endpoints are POST-only (the PDF download is GET). The exchange-rate, open-tracking, attachment and PDF endpoints are rate-limited.
- **Nothing internal reaches the supplier.** While the portal is on, portal suppliers are refused ERPNext's web list API (`frappe.www.list.get_list_data`) for procurement documents, and Frappe's generic `/printview` and `download_pdf` (where any print format, including *Standard*, could be chosen). The internal price list and review fingerprint stay on the server. Purchasing's own draft quotations and the quotation's Terms are never shown. Unknown or internal statuses show no badge.
- **Attachments** must be real PDFs (checked by content, not just the name) up to 10 MB. Frappe also refuses PDFs with embedded JavaScript. Only files uploaded by the supplier's own users are shown back to them.
- **Disabled suppliers** see no documents and cannot quote. Their users still get the (empty) portal pages, not ERPNext's.
- None of this changes anything for staff, customers or other portals, and turning the portal off restores ERPNext's standard behaviour.

## Known limitations

- Suppliers cannot add free-text notes (VAT, freight, validity, lead time) on the portal; there are no structured fields for these yet. They can put them in their attached PDF.
- If the letter head's images cannot be fetched by the PDF engine, the portal PDF is produced without the letter head.
- An RFQ supplier row shows *Received* only once purchasing submits the Supplier Quotation. This is standard ERPNext behaviour.

## Development

```bash
bench get-app https://github.com/0nserio/Upande-Procurement.git
bench --site dev.localhost install-app upande_procurement
bench --site dev.localhost set-config allow_tests true
bench --site dev.localhost run-tests --app upande_procurement --skip-before-tests
```

The tests create their own suppliers, users, items and RFQ, and roll everything back. They need at least one Company on the site. They cover:

- the Supplier role and portal landing;
- access to other suppliers' RFQs, uninvited RFQs, and the blocked one-click quotation;
- drafts, revision conflicts and tampered rows;
- partial quotes and the "price required" and "at least one item" rules;
- closing and expiry;
- double-send protection;
- re-opening after the quotation is cancelled or deleted;
- foreign-currency notes;
- falling back to ERPNext's pages when the portal is off;
- hidden internals: the web list API and generic print closed to portal suppliers, no price list in the page, unknown statuses, taxes, purchasing's drafts, disabled suppliers, huge list offsets;
- prices with thousands separators;
- the PDF attachment (replace, real-PDF check, other suppliers refused) and the email to purchasing.

Run them on any new client site before enabling the portal.

### Layout

```
upande_procurement/
├── hooks.py                      # page renderer, doc events, method override, apps screen
├── install.py                    # custom field on install/migrate, clean-up on uninstall
├── supplier_portal/
│   ├── api.py                    # supplier endpoints: save, review, submit, exchange rate
│   ├── status.py                 # inbox rows, statuses, closing rules, open tracking
│   ├── quotation.py              # builds the Supplier Quotation; re-opens on cancel/delete
│   ├── documents.py              # purchase order and invoice pages
│   ├── links.py                  # linked documents: RFQ › Quotation › Order › Invoice
│   ├── printing.py               # supplier PDFs; closes generic print to portal suppliers
│   ├── attachments.py            # the supplier's quotation PDF
│   ├── notify.py                 # email to purchasing on submission
│   ├── access.py                 # Supplier role and portal landing for portal users
│   ├── renderer.py               # serves the portal pages on ERPNext's routes
│   ├── utils.py                  # settings, portal-supplier checks, system context
│   └── doctype/                  # Supplier Portal Settings, Supplier RFQ Response/Activity
├── templates/
│   ├── pages/supplier_portal/    # rfqs, rfq, quotations, quotation, orders, order, invoices, invoice
│   └── includes/supplier_portal/ # rows, form, JS and CSS
└── tests/test_supplier_portal.py
```

## Roadmap

- [x] Runs as a standalone app with no Frappe or ERPNext core changes
- [x] Supplier Portal Settings
- [x] Automatic Supplier role for portal users
- [x] Supplier login lands on the portal, not Desk
- [x] Automated test suite
- [x] Notify purchasing on submission
- [x] Purchase order and invoice pages
- [ ] Structured validity, lead time and VAT fields
- [x] Supplier quotation PDF attachment
- [ ] Deadline reminder emails
- [x] Accept thousands separators in prices
- [x] Supplier-safe PDFs; generic print and web list API closed to portal suppliers

## License

MIT. See [LICENSE](LICENSE).
