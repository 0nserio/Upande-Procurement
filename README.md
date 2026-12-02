# Upande Procurement

A Frappe app that gives ERPNext suppliers a self-service portal for answering Requests for Quotation (RFQs).

Suppliers sign in, see the RFQs they are invited to, save a draft, and submit their prices. Each submission becomes a standard ERPNext **Supplier Quotation**, so purchasing compares quotes and raises Purchase Orders exactly as they do today.

The app changes no Frappe or ERPNext files. Switch it off, or uninstall it, and ERPNext's standard supplier pages come back.

---

## Contents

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

## Features

**For suppliers**

- **Lands on the portal.** After signing in, a supplier goes straight to `/portal`, which links to their RFQs and quotations, instead of the Desk.
- **RFQ inbox** at `/rfq`. Each RFQ shows a status: *Unopened*, *Opened*, *Draft saved*, *Submitted*, *Closed* or *Expired*. Open RFQs also show a live countdown to the closing time. The inbox has search and paging.
- **Quote form** for each RFQ:
  - unit price per item;
  - quantities, which may be lower than requested, or `0` for items the supplier cannot supply;
  - the supplier's own quotation number;
  - notes such as delivery, VAT, validity and payment terms.
- **Drafts.** Suppliers can save and come back later. A draft is private to the supplier and is not visible to purchasing.
- **Review before submitting.** Submitting opens a summary to confirm. Once confirmed, the quote is read-only.
- **Foreign-currency quotes.** The exchange rate is pre-filled with ERPNext's daily rate and can be changed by the supplier. If they change it, purchasing is told.
- **My quotations** at `/supplier-quotations`. Clicking an RFQ the supplier has already quoted opens that quotation directly.

**For purchasing**

- Each submission creates a **Draft Supplier Quotation** containing only the lines the supplier quoted. The supplier's user is recorded as its author.
- The quotation's terms list any items not quoted, any quantity differences, and any difference from the daily exchange rate.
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

Saving the settings with the portal enabled also prepares every existing supplier portal user (see step 4).

### 2. Portal Settings (standard ERPNext)

In **Portal Settings → Portal Menu**, make sure these items are enabled for the **Supplier** role:

| Route | Title |
|---|---|
| `/rfq` | Request for Quotations |
| `/supplier-quotations` | Supplier Quotation |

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

- **Pages.** The app registers a `page_renderer` hook. When the portal is enabled and the visitor is a portal supplier, ERPNext's `/rfq`, `/rfq/<name>`, `/supplier-quotations` and `/supplier-quotations/<name>` routes are served by the app's pages. Everyone else (purchasing staff, guests, sites with the portal off) gets ERPNext's standard pages. Links in ERPNext's RFQ emails keep working unchanged.
- **Closing.** An RFQ stops accepting quotes at the closing time on its Required Date, or as soon as purchasing ticks **Close Supplier Responses** on the RFQ. Suppliers can still view a closed RFQ.
- **Partial quotes.** A quantity of `0`, or a blank quantity, means "not quoted". At least one item must be quoted, and each quoted item needs a price.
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
| Supplier Quotation | `supplier`, `company`, `currency`, `conversion_rate`, `quotation_number`, `terms`, `buying_price_list`, `items` (`request_for_quotation`, `material_request`, `warehouse`, `qty`, `rate`) |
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
- Endpoints are POST-only. The exchange-rate and open-tracking endpoints are rate-limited.

## Known limitations

- VAT, freight, validity and lead time are captured as free-text notes, not separate fields.
- Suppliers cannot attach files (for example, a PDF quotation) on the portal.
- Purchasing is not notified automatically when a supplier submits. Use a Notification on *Supplier RFQ Response* or watch Draft Supplier Quotations.
- An RFQ supplier row shows *Received* only once purchasing submits the Supplier Quotation. This is standard ERPNext behaviour.
- Prices must be entered without thousands separators (`1250`, not `1,250`).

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
- falling back to ERPNext's pages when the portal is off.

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
│   ├── access.py                 # Supplier role and portal landing for portal users
│   ├── renderer.py               # serves the portal pages on ERPNext's routes
│   ├── utils.py                  # settings, portal-supplier checks, system context
│   └── doctype/                  # Supplier Portal Settings, Supplier RFQ Response/Activity
├── templates/
│   ├── pages/supplier_portal/    # rfqs, rfq, quotations, quotation pages
│   └── includes/supplier_portal/ # rows, form, JS and CSS
└── tests/test_supplier_portal.py
```

## Roadmap

- [x] Runs as a standalone app with no Frappe or ERPNext core changes
- [x] Supplier Portal Settings
- [x] Automatic Supplier role for portal users
- [x] Supplier login lands on the portal, not Desk
- [x] Automated test suite
- [ ] Notify purchasing on submission
- [ ] Structured validity, lead time and VAT fields
- [ ] Supplier file attachments
- [ ] Deadline reminder emails
- [ ] Accept thousands separators in prices

## License

MIT. See [LICENSE](LICENSE).
