# AboSetta Data Audit Report (Phase 1)

> Generated automatically by `python -m src.audit` from `data/raw/abosetta_backup.json` (read-only, UTF-8).

## Executive Summary & Headline Findings

- **Store inventory discrepancy**: The backup contains **25 stores** (18 non-empty, **7 empty**: `accountOffsets, categories, cycleCounts, partnerTransactions, partners, scheduledReports, stockTransfers`), not 27 stores as claimed in `PLAN.md` and `CLAUDE.md`.
- **Mixed `invoices` document types (Critical)**: `invoices` (404 rows) combines customer sales (`customer`: 171), importer purchases (`importer`: 229, `isSupplierImporter=true`), and supplier-party invoices (`supplier`: 4).
  - All non-cancelled invoices (`status != 'cancelled'`, 393 rows) sum to **1,463,000.43**.
  - Strict customer sales (`accountPartyType == 'customer'`, non-cancelled) total **266,482.00** across **171** invoices (~5.49x lower than the naive total).
  - Note on `supplier`-party invoices: 3 non-cancelled rows add **5,550.00** (their `customerId` points to `suppliers.id`, not `customers.id`). Excluding only `importer` (`customer` + `supplier` non-cancelled) yields **174** invoices totaling **272,032.00**.
- **Date window discrepancy**: `invoiceDate` spans **2026-10-02 to 2026-12-10** (~10 weeks), contradicting the `2026-10-22` start date stated in `PLAN.md` and `CLAUDE.md`.

## T1.1 Source Mapping

### Non-Empty Stores & Inferred Schema

| store | row_count | col_count | columns_and_dtypes |
| --- | --- | --- | --- |
| users | 1 | 11 | id (str), fullName (str), email (str), phone (str), passwordHash (str), role (str), active (bool), createdAt (str), age (object), address (str), gmail (str) |
| customers | 44 | 10 | id (str), name (str), phone (str), email (str), notes (str), segment (str), addresses (object), address (str), createdAt (str), branchId (str) |
| products | 181 | 10 | id (str), sku (str), name (str), salePrice (int64), costPrice (float64), trackStock (bool), lowStock (int64), active (bool), needsSetup (bool), createdAt (str) |
| sales | 6 | 7 | id (str), name (str), phone (str), target (int64), branchId (str), createdAt (str), targets (object) |
| suppliers | 106 | 7 | id (str), name (str), phone (str), type (str), notes (str), active (bool), createdAt (str) |
| invoices | 404 | 43 | id (str), number (str), createdAt (str), proofs (object), versions (object), payments (object), version (int64), customerId (str), customerName (str), accountPartyType (str), accountPartyId (str), customerPhone (str), branchId (str), salesId (str), salesName (str), supplierId (str), supplierName (str), isSupplierImporter (object), items (object), subtotal (float64), discount (float64), discountReason (str), total (float64), date (str), invoiceDate (str), dueDate (str), paymentNotes (str), notes (str), status (str), isDraft (bool), shippingRequired (bool), shippingCost (int64), shippingAddress (str), shippingStatus (str), updatedAt (str), createdById (str), createdBy (str), stockApplied (bool), amountOnly (object), archived (object), cancelledAt (str), cancelledBy (str), returnProfitAdjustment (float64) |
| ledger | 302 | 25 | id (str), customerId (str), partyId (str), partyType (str), partyName (str), amount (float64), kind (str), source (str), date (str), recordedAt (str), dueDate (str), branchId (str), notes (str), createdAt (str), createdBy (str), createdById (str), receiptNumber (str), treasuryEffect (float64), method (str), updatedAt (str), updatedBy (str), sourceId (str), invoiceId (str), purchaseId (str), reference (str) |
| expenses | 57 | 9 | id (str), amount (int64), paymentMethod (str), reason (str), notes (str), admin (str), createdById (str), createdAt (str), updatedAt (str) |
| returns | 1 | 24 | id (str), invoiceId (str), invoiceNumber (str), customerId (str), customerName (str), partyType (str), type (str), returnedItems (object), replacementItems (object), returnedValue (int64), replacementValue (int64), returnedCost (int64), replacementCost (int64), difference (int64), cashAmount (int64), cashEffect (int64), paymentMethod (str), amount (int64), profitEffect (int64), reason (str), branchId (str), createdAt (str), date (str), by (str) |
| notifications | 404 | 6 | id (str), title (str), detail (str), tone (str), isRead (bool), createdAt (str) |
| audit | 1222 | 6 | id (str), action (str), entity (str), detail (str), user (str), createdAt (str) |
| approvals | 1853 | 10 | id (str), type (str), kind (str), status (str), title (str), detail (str), payload (object), invoiceId (str), createdAt (str), requestedBy (str) |
| settings | 3 | 14 | key (str), enabled (object), updatedAt (str), by (str), name (str), phone (str), address (str), footer (str), version (float64), versions (object), done (object), disabledIn (str), reason (str), at (str) |
| branches | 3 | 6 | id (str), name (str), phones (object), address (str), active (bool), createdAt (str) |
| inventoryBalances | 181 | 5 | id (str), productId (str), locationId (str), qty (float64), updatedAt (str) |
| inventoryMovements | 256 | 9 | id (str), productId (str), locationId (str), delta (float64), afterQty (float64), type (str), reference (str), createdAt (str), branchId (str) |
| treasuryAdditions | 1 | 8 | id (str), kind (str), amount (int64), paymentMethod (str), reason (str), branchId (str), createdAt (str), createdBy (str) |
| supplierPurchases | 72 | 19 | id (str), number (str), supplierId (str), supplierName (str), date (str), invoiceDate (str), items (object), total (float64), payments (object), dueDate (object), notes (str), createdAt (str), creator (str), branchId (str), updatedAt (str), status (str), archived (object), cancelledAt (str), cancelledBy (str) |

### `invoices` Breakdown by `accountPartyType` & `status`

| account_party_type | total_invoices | cancelled_invoices | non_cancelled_invoices | all_total_sum | non_cancelled_total_sum | share_of_non_cancelled_total_pct |
| --- | --- | --- | --- | --- | --- | --- |
| importer | 229 | 10 | 219 | 1,251,232.43 | 1,190,968.43 | 81.41 |
| customer | 171 | 0 | 171 | 266,482.00 | 266,482.00 | 18.21 |
| supplier | 4 | 1 | 3 | 6,250.00 | 5,550.00 | 0.38 |

### Store ID Relationships & Foreign-Key Verification

| relationship | parent_rows | non_empty_fk | empty_fk | matched_target | orphan_count | orphan_pct | notes |
| --- | --- | --- | --- | --- | --- | --- | --- |
| invoices.customerId -> customers.id (ALL) | 404 | 404 | 0 | 171 | 233 | 57.67 | Includes importer/supplier docs whose customerId holds a supplier ID |
| invoices[accountPartyType=customer].customerId -> customers.id | 171 | 171 | 0 | 171 | 0 | 0.00 | Real customer FK |
| invoices[accountPartyType=importer].customerId -> customers.id | 229 | 229 | 0 | 0 | 229 | 100.00 | Misnamed FK pointing to suppliers |
| invoices[accountPartyType=importer].customerId -> suppliers.id | 229 | 229 | 0 | 229 | 0 | 0.00 | Verifies non-customer invoices resolve against suppliers.id |
| invoices[accountPartyType=supplier].customerId -> customers.id | 4 | 4 | 0 | 0 | 4 | 100.00 | Misnamed FK pointing to suppliers |
| invoices[accountPartyType=supplier].customerId -> suppliers.id | 4 | 4 | 0 | 4 | 0 | 0.00 | Verifies non-customer invoices resolve against suppliers.id |
| invoices.supplierId -> suppliers.id | 404 | 229 | 175 | 229 | 0 | 0.00 | Populated only on importer invoices |
| invoices.branchId -> branches.id | 404 | 219 | 185 | 219 | 0 | 0.00 |  |
| invoices.salesId -> sales.id | 404 | 5 | 399 | 5 | 0 | 0.00 | Sparse rep attribution on invoices |
| supplierPurchases.supplierId -> suppliers.id | 72 | 72 | 0 | 72 | 0 | 0.00 |  |
| supplierPurchases.branchId -> branches.id | 72 | 1 | 71 | 1 | 0 | 0.00 |  |
| customers.branchId -> branches.id | 44 | 41 | 3 | 41 | 0 | 0.00 | Customers unassigned to a branch when empty |
| sales.branchId -> branches.id | 6 | 6 | 0 | 6 | 0 | 0.00 |  |
| inventoryBalances.productId -> products.id | 181 | 181 | 0 | 181 | 0 | 0.00 |  |
| inventoryMovements.productId -> products.id | 256 | 256 | 0 | 256 | 0 | 0.00 |  |
| ledger.partyId -> suppliers.id | 302 | 302 | 0 | 302 | 0 | 0.00 |  |
| returns.invoiceId -> invoices.id | 1 | 1 | 0 | 1 | 0 | 0.00 |  |
| invoices.items[].productId -> products.id | 2010 | 0 | 2010 | 0 | 0 | 0.00 | 100% manual line items with empty productId |

## T1.2 Data Availability

### Row Count Across All 25 Stores

| store | row_count | col_count | is_empty |
| --- | --- | --- | --- |
| users | 1 | 11 | False |
| customers | 44 | 10 | False |
| products | 181 | 10 | False |
| categories | 0 | 0 | True |
| sales | 6 | 7 | False |
| suppliers | 106 | 7 | False |
| invoices | 404 | 43 | False |
| ledger | 302 | 25 | False |
| expenses | 57 | 9 | False |
| returns | 1 | 24 | False |
| notifications | 404 | 6 | False |
| audit | 1222 | 6 | False |
| approvals | 1853 | 10 | False |
| scheduledReports | 0 | 0 | True |
| settings | 3 | 14 | False |
| branches | 3 | 6 | False |
| inventoryBalances | 181 | 5 | False |
| inventoryMovements | 256 | 9 | False |
| stockTransfers | 0 | 0 | True |
| cycleCounts | 0 | 0 | True |
| treasuryAdditions | 1 | 8 | False |
| partners | 0 | 0 | True |
| partnerTransactions | 0 | 0 | True |
| supplierPurchases | 72 | 19 | False |
| accountOffsets | 0 | 0 | True |

### Date Ranges per Date-Bearing Store

| store | date_field | populated_count | total_rows | min_date | max_date |
| --- | --- | --- | --- | --- | --- |
| users | createdAt | 1 | 1 | 2026-10-29T17:28:23.256Z | 2026-10-29T17:28:23.256Z |
| customers | createdAt | 44 | 44 | 2026-11-02T19:49:38.153Z | 2026-12-10T19:38:40.211Z |
| products | createdAt | 181 | 181 | 2026-10-29T17:36:13.035Z | 2026-12-02T19:06:06.458Z |
| sales | createdAt | 6 | 6 | 2026-10-29T17:29:40.590Z | 2026-10-30T16:43:22.101Z |
| suppliers | createdAt | 106 | 106 | 2026-10-29T17:30:27.661Z | 2026-12-01T20:35:12.215Z |
| invoices | createdAt | 404 | 404 | 2026-11-02T19:49:38.175Z | 2026-12-10T19:53:08.405Z |
| invoices | date | 404 | 404 | 2026-10-02 | 2026-12-10 |
| invoices | invoiceDate | 404 | 404 | 2026-10-02 | 2026-12-10 |
| invoices | dueDate | 55 | 404 | 2026-12-13 | 2026-12-24 |
| invoices | updatedAt | 404 | 404 | 2026-11-02T19:49:38.175Z | 2026-12-10T19:53:08.405Z |
| invoices | cancelledAt | 11 | 404 | 2026-11-26T13:39:01.623Z | 2026-12-04T19:21:07.649Z |
| ledger | date | 302 | 302 | 2026-03-13 | 2026-12-05 |
| ledger | recordedAt | 106 | 302 | 2026-10-29T17:31:29.077Z | 2026-12-05T14:41:31.508Z |
| ledger | createdAt | 302 | 302 | 2026-10-29T17:31:29.077Z | 2026-12-05T18:49:55.150Z |
| ledger | updatedAt | 3 | 302 | 2026-11-09T18:52:07.821Z | 2026-11-27T14:10:25.004Z |
| ledger | updatedBy | 3 | 302 | mohamed foush | mohamed foush |
| expenses | createdAt | 57 | 57 | 2026-11-03T17:53:22.306Z | 2026-12-10T19:54:59.653Z |
| expenses | updatedAt | 1 | 57 | 2026-11-06T19:02:20.222Z | 2026-11-06T19:02:20.222Z |
| returns | createdAt | 1 | 1 | 2026-11-26T15:50:29.474Z | 2026-11-26T15:50:29.474Z |
| returns | date | 1 | 1 | 2026-11-26 | 2026-11-26 |
| notifications | createdAt | 404 | 404 | 2026-11-02T19:49:38.201Z | 2026-12-10T19:53:11.405Z |
| audit | createdAt | 1222 | 1222 | 2026-10-29T17:28:23.258Z | 2026-12-10T19:55:05.653Z |
| approvals | createdAt | 1853 | 1853 | 2026-11-02T19:49:38.197Z | 2026-12-10T19:53:12.407Z |
| settings | updatedAt | 1 | 3 | 2026-11-26T13:08:00.828Z | 2026-11-26T13:08:00.828Z |
| settings | at | 1 | 3 | 2026-10-29T17:27:34.504Z | 2026-10-29T17:27:34.504Z |
| branches | createdAt | 3 | 3 | 2026-10-29T17:29:09.513Z | 2026-10-30T16:40:02.840Z |
| inventoryBalances | updatedAt | 181 | 181 | 2026-10-29T17:36:13.043Z | 2026-12-02T19:06:07.348Z |
| inventoryMovements | createdAt | 256 | 256 | 2026-10-29T17:36:13.044Z | 2026-12-02T19:06:07.357Z |
| treasuryAdditions | createdAt | 1 | 1 | 2026-11-03T18:42:40.651Z | 2026-11-03T18:42:40.651Z |
| supplierPurchases | date | 72 | 72 | 2026-10-07 | 2026-12-02 |
| supplierPurchases | invoiceDate | 72 | 72 | 2026-10-07 | 2026-12-02 |
| supplierPurchases | createdAt | 72 | 72 | 2026-10-29T17:36:13.041Z | 2026-12-02T19:06:06.460Z |
| supplierPurchases | updatedAt | 11 | 72 | 2026-11-03T19:57:17.445Z | 2026-12-01T19:21:44.244Z |
| supplierPurchases | cancelledAt | 2 | 72 | 2026-11-05T18:04:37.870Z | 2026-11-05T19:02:45.437Z |

### Invoice Date vs `createdAt` Comparison

| metric | value |
| --- | --- |
| total_invoices | 404 |
| invoiceDate_min | 2026-10-02 |
| invoiceDate_max | 2026-12-10 |
| differs_from_createdAt_day_count | 83 |
| differs_from_createdAt_day_pct | 20.54 |
| max_entry_lag_days | 34 |

### Null & Missing Value Percentages per Column (Non-Empty Stores)

| store | column | row_count | null_count | null_pct | empty_str_or_list_count | effective_missing_pct |
| --- | --- | --- | --- | --- | --- | --- |
| users | id | 1 | 0 | 0.00 | 0 | 0.00 |
| users | fullName | 1 | 0 | 0.00 | 0 | 0.00 |
| users | email | 1 | 0 | 0.00 | 0 | 0.00 |
| users | phone | 1 | 0 | 0.00 | 1 | 100.00 |
| users | passwordHash | 1 | 0 | 0.00 | 0 | 0.00 |
| users | role | 1 | 0 | 0.00 | 0 | 0.00 |
| users | active | 1 | 0 | 0.00 | 0 | 0.00 |
| users | createdAt | 1 | 0 | 0.00 | 0 | 0.00 |
| users | age | 1 | 1 | 100.00 | 0 | 100.00 |
| users | address | 1 | 0 | 0.00 | 1 | 100.00 |
| users | gmail | 1 | 0 | 0.00 | 1 | 100.00 |
| customers | id | 44 | 0 | 0.00 | 0 | 0.00 |
| customers | name | 44 | 0 | 0.00 | 0 | 0.00 |
| customers | phone | 44 | 0 | 0.00 | 0 | 0.00 |
| customers | email | 44 | 0 | 0.00 | 44 | 100.00 |
| customers | notes | 44 | 0 | 0.00 | 44 | 100.00 |
| customers | segment | 44 | 0 | 0.00 | 0 | 0.00 |
| customers | addresses | 44 | 0 | 0.00 | 44 | 100.00 |
| customers | address | 44 | 0 | 0.00 | 44 | 100.00 |
| customers | createdAt | 44 | 0 | 0.00 | 0 | 0.00 |
| customers | branchId | 44 | 0 | 0.00 | 3 | 6.82 |
| products | id | 181 | 0 | 0.00 | 0 | 0.00 |
| products | sku | 181 | 0 | 0.00 | 0 | 0.00 |
| products | name | 181 | 0 | 0.00 | 0 | 0.00 |
| products | salePrice | 181 | 0 | 0.00 | 0 | 0.00 |
| products | costPrice | 181 | 0 | 0.00 | 0 | 0.00 |
| products | trackStock | 181 | 0 | 0.00 | 0 | 0.00 |
| products | lowStock | 181 | 0 | 0.00 | 0 | 0.00 |
| products | active | 181 | 0 | 0.00 | 0 | 0.00 |
| products | needsSetup | 181 | 0 | 0.00 | 0 | 0.00 |
| products | createdAt | 181 | 0 | 0.00 | 0 | 0.00 |
| sales | id | 6 | 0 | 0.00 | 0 | 0.00 |
| sales | name | 6 | 0 | 0.00 | 0 | 0.00 |
| sales | phone | 6 | 0 | 0.00 | 6 | 100.00 |
| sales | target | 6 | 0 | 0.00 | 0 | 0.00 |
| sales | branchId | 6 | 0 | 0.00 | 0 | 0.00 |
| sales | createdAt | 6 | 0 | 0.00 | 0 | 0.00 |
| sales | targets | 6 | 5 | 83.33 | 0 | 83.33 |
| suppliers | id | 106 | 0 | 0.00 | 0 | 0.00 |
| suppliers | name | 106 | 0 | 0.00 | 0 | 0.00 |
| suppliers | phone | 106 | 0 | 0.00 | 0 | 0.00 |
| suppliers | type | 106 | 0 | 0.00 | 0 | 0.00 |
| suppliers | notes | 106 | 0 | 0.00 | 106 | 100.00 |
| suppliers | active | 106 | 0 | 0.00 | 0 | 0.00 |
| suppliers | createdAt | 106 | 0 | 0.00 | 0 | 0.00 |
| invoices | id | 404 | 0 | 0.00 | 0 | 0.00 |
| invoices | number | 404 | 0 | 0.00 | 0 | 0.00 |
| invoices | createdAt | 404 | 0 | 0.00 | 0 | 0.00 |
| invoices | proofs | 404 | 0 | 0.00 | 404 | 100.00 |
| invoices | versions | 404 | 0 | 0.00 | 389 | 96.29 |
| invoices | payments | 404 | 0 | 0.00 | 172 | 42.57 |
| invoices | version | 404 | 0 | 0.00 | 0 | 0.00 |
| invoices | customerId | 404 | 0 | 0.00 | 0 | 0.00 |
| invoices | customerName | 404 | 0 | 0.00 | 0 | 0.00 |
| invoices | accountPartyType | 404 | 0 | 0.00 | 0 | 0.00 |
| invoices | accountPartyId | 404 | 0 | 0.00 | 0 | 0.00 |
| invoices | customerPhone | 404 | 0 | 0.00 | 0 | 0.00 |
| invoices | branchId | 404 | 0 | 0.00 | 185 | 45.79 |
| invoices | salesId | 404 | 0 | 0.00 | 399 | 98.76 |
| invoices | salesName | 404 | 0 | 0.00 | 0 | 0.00 |
| invoices | supplierId | 404 | 0 | 0.00 | 175 | 43.32 |
| invoices | supplierName | 404 | 24 | 5.94 | 147 | 42.33 |
| invoices | isSupplierImporter | 404 | 24 | 5.94 | 0 | 5.94 |
| invoices | items | 404 | 0 | 0.00 | 24 | 5.94 |
| invoices | subtotal | 404 | 0 | 0.00 | 0 | 0.00 |
| invoices | discount | 404 | 0 | 0.00 | 0 | 0.00 |
| invoices | discountReason | 404 | 24 | 5.94 | 293 | 78.47 |
| invoices | total | 404 | 0 | 0.00 | 0 | 0.00 |
| invoices | date | 404 | 0 | 0.00 | 0 | 0.00 |
| invoices | invoiceDate | 404 | 0 | 0.00 | 0 | 0.00 |
| invoices | dueDate | 404 | 349 | 86.39 | 0 | 86.39 |
| invoices | paymentNotes | 404 | 24 | 5.94 | 259 | 70.05 |
| invoices | notes | 404 | 0 | 0.00 | 380 | 94.06 |
| invoices | status | 404 | 0 | 0.00 | 0 | 0.00 |
| invoices | isDraft | 404 | 0 | 0.00 | 0 | 0.00 |
| invoices | shippingRequired | 404 | 0 | 0.00 | 0 | 0.00 |
| invoices | shippingCost | 404 | 0 | 0.00 | 0 | 0.00 |
| invoices | shippingAddress | 404 | 24 | 5.94 | 380 | 100.00 |
| invoices | shippingStatus | 404 | 24 | 5.94 | 380 | 100.00 |
| invoices | updatedAt | 404 | 0 | 0.00 | 0 | 0.00 |
| invoices | createdById | 404 | 0 | 0.00 | 0 | 0.00 |
| invoices | createdBy | 404 | 0 | 0.00 | 0 | 0.00 |
| invoices | stockApplied | 404 | 0 | 0.00 | 0 | 0.00 |
| invoices | amountOnly | 404 | 380 | 94.06 | 0 | 94.06 |
| invoices | archived | 404 | 393 | 97.28 | 0 | 97.28 |
| invoices | cancelledAt | 404 | 393 | 97.28 | 0 | 97.28 |
| invoices | cancelledBy | 404 | 393 | 97.28 | 0 | 97.28 |
| invoices | returnProfitAdjustment | 404 | 403 | 99.75 | 0 | 99.75 |
| ledger | id | 302 | 0 | 0.00 | 0 | 0.00 |
| ledger | customerId | 302 | 0 | 0.00 | 302 | 100.00 |
| ledger | partyId | 302 | 0 | 0.00 | 0 | 0.00 |
| ledger | partyType | 302 | 0 | 0.00 | 0 | 0.00 |
| ledger | partyName | 302 | 0 | 0.00 | 0 | 0.00 |
| ledger | amount | 302 | 0 | 0.00 | 0 | 0.00 |
| ledger | kind | 302 | 0 | 0.00 | 0 | 0.00 |
| ledger | source | 302 | 0 | 0.00 | 0 | 0.00 |
| ledger | date | 302 | 0 | 0.00 | 0 | 0.00 |
| ledger | recordedAt | 302 | 196 | 64.90 | 0 | 64.90 |
| ledger | dueDate | 302 | 196 | 64.90 | 106 | 100.00 |
| ledger | branchId | 302 | 196 | 64.90 | 9 | 67.88 |
| ledger | notes | 302 | 0 | 0.00 | 0 | 0.00 |
| ledger | createdAt | 302 | 0 | 0.00 | 0 | 0.00 |
| ledger | createdBy | 302 | 0 | 0.00 | 0 | 0.00 |
| ledger | createdById | 302 | 1 | 0.33 | 0 | 0.33 |
| ledger | receiptNumber | 302 | 107 | 35.43 | 0 | 35.43 |
| ledger | treasuryEffect | 302 | 106 | 35.10 | 0 | 35.10 |
| ledger | method | 302 | 106 | 35.10 | 0 | 35.10 |
| ledger | updatedAt | 302 | 299 | 99.01 | 0 | 99.01 |
| ledger | updatedBy | 302 | 299 | 99.01 | 0 | 99.01 |
| ledger | sourceId | 302 | 300 | 99.34 | 0 | 99.34 |
| ledger | invoiceId | 302 | 300 | 99.34 | 0 | 99.34 |
| ledger | purchaseId | 302 | 300 | 99.34 | 2 | 100.00 |
| ledger | reference | 302 | 301 | 99.67 | 0 | 99.67 |
| expenses | id | 57 | 0 | 0.00 | 0 | 0.00 |
| expenses | amount | 57 | 0 | 0.00 | 0 | 0.00 |
| expenses | paymentMethod | 57 | 0 | 0.00 | 0 | 0.00 |
| expenses | reason | 57 | 0 | 0.00 | 0 | 0.00 |
| expenses | notes | 57 | 0 | 0.00 | 56 | 98.25 |
| expenses | admin | 57 | 0 | 0.00 | 0 | 0.00 |
| expenses | createdById | 57 | 0 | 0.00 | 0 | 0.00 |
| expenses | createdAt | 57 | 0 | 0.00 | 0 | 0.00 |
| expenses | updatedAt | 57 | 56 | 98.25 | 0 | 98.25 |
| returns | id | 1 | 0 | 0.00 | 0 | 0.00 |
| returns | invoiceId | 1 | 0 | 0.00 | 0 | 0.00 |
| returns | invoiceNumber | 1 | 0 | 0.00 | 0 | 0.00 |
| returns | customerId | 1 | 0 | 0.00 | 0 | 0.00 |
| returns | customerName | 1 | 0 | 0.00 | 0 | 0.00 |
| returns | partyType | 1 | 0 | 0.00 | 0 | 0.00 |
| returns | type | 1 | 0 | 0.00 | 0 | 0.00 |
| returns | returnedItems | 1 | 0 | 0.00 | 0 | 0.00 |
| returns | replacementItems | 1 | 0 | 0.00 | 1 | 100.00 |
| returns | returnedValue | 1 | 0 | 0.00 | 0 | 0.00 |
| returns | replacementValue | 1 | 0 | 0.00 | 0 | 0.00 |
| returns | returnedCost | 1 | 0 | 0.00 | 0 | 0.00 |
| returns | replacementCost | 1 | 0 | 0.00 | 0 | 0.00 |
| returns | difference | 1 | 0 | 0.00 | 0 | 0.00 |
| returns | cashAmount | 1 | 0 | 0.00 | 0 | 0.00 |
| returns | cashEffect | 1 | 0 | 0.00 | 0 | 0.00 |
| returns | paymentMethod | 1 | 0 | 0.00 | 0 | 0.00 |
| returns | amount | 1 | 0 | 0.00 | 0 | 0.00 |
| returns | profitEffect | 1 | 0 | 0.00 | 0 | 0.00 |
| returns | reason | 1 | 0 | 0.00 | 0 | 0.00 |
| returns | branchId | 1 | 0 | 0.00 | 1 | 100.00 |
| returns | createdAt | 1 | 0 | 0.00 | 0 | 0.00 |
| returns | date | 1 | 0 | 0.00 | 0 | 0.00 |
| returns | by | 1 | 0 | 0.00 | 0 | 0.00 |
| notifications | id | 404 | 0 | 0.00 | 0 | 0.00 |
| notifications | title | 404 | 0 | 0.00 | 0 | 0.00 |
| notifications | detail | 404 | 0 | 0.00 | 0 | 0.00 |
| notifications | tone | 404 | 0 | 0.00 | 0 | 0.00 |
| notifications | isRead | 404 | 0 | 0.00 | 0 | 0.00 |
| notifications | createdAt | 404 | 0 | 0.00 | 0 | 0.00 |
| audit | id | 1222 | 0 | 0.00 | 0 | 0.00 |
| audit | action | 1222 | 0 | 0.00 | 0 | 0.00 |
| audit | entity | 1222 | 0 | 0.00 | 0 | 0.00 |
| audit | detail | 1222 | 0 | 0.00 | 0 | 0.00 |
| audit | user | 1222 | 0 | 0.00 | 0 | 0.00 |
| audit | createdAt | 1222 | 0 | 0.00 | 0 | 0.00 |
| approvals | id | 1853 | 0 | 0.00 | 0 | 0.00 |
| approvals | type | 1853 | 0 | 0.00 | 0 | 0.00 |
| approvals | kind | 1853 | 0 | 0.00 | 0 | 0.00 |
| approvals | status | 1853 | 0 | 0.00 | 0 | 0.00 |
| approvals | title | 1853 | 0 | 0.00 | 0 | 0.00 |
| approvals | detail | 1853 | 0 | 0.00 | 0 | 0.00 |
| approvals | payload | 1853 | 0 | 0.00 | 0 | 0.00 |
| approvals | invoiceId | 1853 | 0 | 0.00 | 0 | 0.00 |
| approvals | createdAt | 1853 | 0 | 0.00 | 0 | 0.00 |
| approvals | requestedBy | 1853 | 0 | 0.00 | 0 | 0.00 |
| settings | key | 3 | 0 | 0.00 | 0 | 0.00 |
| settings | enabled | 3 | 2 | 66.67 | 0 | 66.67 |
| settings | updatedAt | 3 | 2 | 66.67 | 0 | 66.67 |
| settings | by | 3 | 2 | 66.67 | 1 | 100.00 |
| settings | name | 3 | 2 | 66.67 | 0 | 66.67 |
| settings | phone | 3 | 2 | 66.67 | 1 | 100.00 |
| settings | address | 3 | 2 | 66.67 | 1 | 100.00 |
| settings | footer | 3 | 2 | 66.67 | 0 | 66.67 |
| settings | version | 3 | 2 | 66.67 | 0 | 66.67 |
| settings | versions | 3 | 2 | 66.67 | 1 | 100.00 |
| settings | done | 3 | 2 | 66.67 | 0 | 66.67 |
| settings | disabledIn | 3 | 2 | 66.67 | 0 | 66.67 |
| settings | reason | 3 | 2 | 66.67 | 0 | 66.67 |
| settings | at | 3 | 2 | 66.67 | 0 | 66.67 |
| branches | id | 3 | 0 | 0.00 | 0 | 0.00 |
| branches | name | 3 | 0 | 0.00 | 0 | 0.00 |
| branches | phones | 3 | 0 | 0.00 | 0 | 0.00 |
| branches | address | 3 | 0 | 0.00 | 0 | 0.00 |
| branches | active | 3 | 0 | 0.00 | 0 | 0.00 |
| branches | createdAt | 3 | 0 | 0.00 | 0 | 0.00 |
| inventoryBalances | id | 181 | 0 | 0.00 | 0 | 0.00 |
| inventoryBalances | productId | 181 | 0 | 0.00 | 0 | 0.00 |
| inventoryBalances | locationId | 181 | 0 | 0.00 | 0 | 0.00 |
| inventoryBalances | qty | 181 | 0 | 0.00 | 0 | 0.00 |
| inventoryBalances | updatedAt | 181 | 0 | 0.00 | 0 | 0.00 |
| inventoryMovements | id | 256 | 0 | 0.00 | 0 | 0.00 |
| inventoryMovements | productId | 256 | 0 | 0.00 | 0 | 0.00 |
| inventoryMovements | locationId | 256 | 0 | 0.00 | 0 | 0.00 |
| inventoryMovements | delta | 256 | 0 | 0.00 | 0 | 0.00 |
| inventoryMovements | afterQty | 256 | 0 | 0.00 | 0 | 0.00 |
| inventoryMovements | type | 256 | 0 | 0.00 | 0 | 0.00 |
| inventoryMovements | reference | 256 | 0 | 0.00 | 0 | 0.00 |
| inventoryMovements | createdAt | 256 | 0 | 0.00 | 0 | 0.00 |
| inventoryMovements | branchId | 256 | 9 | 3.52 | 247 | 100.00 |
| treasuryAdditions | id | 1 | 0 | 0.00 | 0 | 0.00 |
| treasuryAdditions | kind | 1 | 0 | 0.00 | 0 | 0.00 |
| treasuryAdditions | amount | 1 | 0 | 0.00 | 0 | 0.00 |
| treasuryAdditions | paymentMethod | 1 | 0 | 0.00 | 0 | 0.00 |
| treasuryAdditions | reason | 1 | 0 | 0.00 | 0 | 0.00 |
| treasuryAdditions | branchId | 1 | 0 | 0.00 | 0 | 0.00 |
| treasuryAdditions | createdAt | 1 | 0 | 0.00 | 0 | 0.00 |
| treasuryAdditions | createdBy | 1 | 0 | 0.00 | 0 | 0.00 |
| supplierPurchases | id | 72 | 0 | 0.00 | 0 | 0.00 |
| supplierPurchases | number | 72 | 0 | 0.00 | 0 | 0.00 |
| supplierPurchases | supplierId | 72 | 0 | 0.00 | 0 | 0.00 |
| supplierPurchases | supplierName | 72 | 0 | 0.00 | 0 | 0.00 |
| supplierPurchases | date | 72 | 0 | 0.00 | 0 | 0.00 |
| supplierPurchases | invoiceDate | 72 | 0 | 0.00 | 0 | 0.00 |
| supplierPurchases | items | 72 | 0 | 0.00 | 0 | 0.00 |
| supplierPurchases | total | 72 | 0 | 0.00 | 0 | 0.00 |
| supplierPurchases | payments | 72 | 0 | 0.00 | 62 | 86.11 |
| supplierPurchases | dueDate | 72 | 72 | 100.00 | 0 | 100.00 |
| supplierPurchases | notes | 72 | 0 | 0.00 | 71 | 98.61 |
| supplierPurchases | createdAt | 72 | 0 | 0.00 | 0 | 0.00 |
| supplierPurchases | creator | 72 | 0 | 0.00 | 0 | 0.00 |
| supplierPurchases | branchId | 72 | 0 | 0.00 | 71 | 98.61 |
| supplierPurchases | updatedAt | 72 | 61 | 84.72 | 0 | 84.72 |
| supplierPurchases | status | 72 | 70 | 97.22 | 0 | 97.22 |
| supplierPurchases | archived | 72 | 70 | 97.22 | 0 | 97.22 |
| supplierPurchases | cancelledAt | 72 | 70 | 97.22 | 0 | 97.22 |
| supplierPurchases | cancelledBy | 72 | 70 | 97.22 | 0 | 97.22 |

## T1.3 Data Quality Checks

### Duplicate Rows, IDs, and Business Keys

| store | check | row_count | duplicate_groups_or_rows |
| --- | --- | --- | --- |
| users | exact_row_duplicates | 1 | 0 |
| users | duplicate_id | 1 | 0 |
| customers | exact_row_duplicates | 44 | 0 |
| customers | duplicate_id | 44 | 0 |
| products | exact_row_duplicates | 181 | 0 |
| products | duplicate_id | 181 | 0 |
| sales | exact_row_duplicates | 6 | 0 |
| sales | duplicate_id | 6 | 0 |
| suppliers | exact_row_duplicates | 106 | 0 |
| suppliers | duplicate_id | 106 | 0 |
| invoices | exact_row_duplicates | 404 | 0 |
| invoices | duplicate_id | 404 | 0 |
| ledger | exact_row_duplicates | 302 | 0 |
| ledger | duplicate_id | 302 | 0 |
| expenses | exact_row_duplicates | 57 | 0 |
| expenses | duplicate_id | 57 | 0 |
| returns | exact_row_duplicates | 1 | 0 |
| returns | duplicate_id | 1 | 0 |
| notifications | exact_row_duplicates | 404 | 0 |
| notifications | duplicate_id | 404 | 0 |
| audit | exact_row_duplicates | 1222 | 0 |
| audit | duplicate_id | 1222 | 0 |
| approvals | exact_row_duplicates | 1853 | 0 |
| approvals | duplicate_id | 1853 | 0 |
| settings | exact_row_duplicates | 3 | 0 |
| settings | duplicate_id | 3 | 0 |
| branches | exact_row_duplicates | 3 | 0 |
| branches | duplicate_id | 3 | 0 |
| inventoryBalances | exact_row_duplicates | 181 | 0 |
| inventoryBalances | duplicate_id | 181 | 0 |
| inventoryMovements | exact_row_duplicates | 256 | 0 |
| inventoryMovements | duplicate_id | 256 | 0 |
| treasuryAdditions | exact_row_duplicates | 1 | 0 |
| treasuryAdditions | duplicate_id | 1 | 0 |
| supplierPurchases | exact_row_duplicates | 72 | 0 |
| supplierPurchases | duplicate_id | 72 | 0 |
| customers | duplicate_cleaned_phone | 44 | 0 |
| customers | duplicate_normalized_name | 44 | 0 |
| suppliers | duplicate_cleaned_phone | 106 | 0 |
| suppliers | duplicate_normalized_name | 106 | 0 |
| products | duplicate_sku | 181 | 0 |
| products | duplicate_normalized_name | 181 | 0 |

### Phone Number Quality (11-Digit Starting with `01`)

| store | total_rows | valid_11_digit_01 | invalid_non_empty | empty_phone | valid_pct |
| --- | --- | --- | --- | --- | --- |
| customers | 44 | 43 | 1 | 0 | 97.73 |
| suppliers | 106 | 15 | 91 | 0 | 14.15 |
| sales | 6 | 0 | 0 | 6 | 0.00 |

### Negative Value Checks

| store | column | row_count | negative_count | negative_pct | min_value | note |
| --- | --- | --- | --- | --- | --- | --- |
| invoices | subtotal | 404 | 0 | 0.00 | 5.00 | Unexpected if < 0 |
| invoices | discount | 404 | 0 | 0.00 | 0.00 | Unexpected if < 0 |
| invoices | shippingCost | 404 | 0 | 0.00 | 0.00 | Unexpected if < 0 |
| invoices | total | 404 | 0 | 0.00 | 5.00 | Unexpected if < 0 |
| invoices.items | qty | 2010 | 0 | 0.00 | 0.23 | Unexpected if < 0 |
| invoices.items | unitPrice | 2010 | 0 | 0.00 | 0.75 | Unexpected if < 0 |
| invoices.items | costPrice | 2010 | 0 | 0.00 | 0.00 | Unexpected if < 0 |
| invoices.items | lineTotal | 2010 | 0 | 0.00 | 5.00 | Unexpected if < 0 |
| products | salePrice | 181 | 0 | 0.00 | 0.00 | Unexpected if < 0 |
| products | costPrice | 181 | 0 | 0.00 | 7.00 | Unexpected if < 0 |
| expenses | amount | 57 | 0 | 0.00 | 125.00 | Unexpected if < 0 |
| supplierPurchases | total | 72 | 0 | 0.00 | 230.00 | Unexpected if < 0 |
| inventoryBalances | qty | 181 | 0 | 0.00 | 0.00 | Unexpected if < 0 |
| inventoryMovements | delta | 256 | 8 | 3.12 | -120.00 | delta < 0 reflects stock-out |
| inventoryMovements | afterQty | 256 | 0 | 0.00 | 0.00 | delta < 0 reflects stock-out |
| ledger | amount | 302 | 96 | 31.79 | -562,130.00 | Negative amounts represent settlements/credits |

### Catalog Zero-Price, Manual Item, and Customer Default Checks

| check | count | denominator | pct | impact |
| --- | --- | --- | --- | --- |
| products.salePrice == 0 | 181 | 181 | 100.00 | Catalog has no usable selling price |
| products.costPrice == 0 | 0 | 181 | 0.00 | Product unit costs |
| products.needsSetup == True | 181 | 181 | 100.00 | Products flagged incomplete |
| items.manual == True | 2010 | 2010 | 100.00 | All line items free-typed |
| items.productId empty | 2010 | 2010 | 100.00 | No FK link to products store |
| items.costPrice == 0 | 2010 | 2010 | 100.00 | Item-level gross profit cannot use item costPrice |
| items.unitPrice == 0 | 0 | 2010 | 0.00 | Zero-priced line items |
| items qty*unitPrice != lineTotal | 0 | 2010 | 0.00 | Line-item multiplication check |
| customers.branchId empty | 3 | 44 | 6.82 | Customers unassigned to a branch |
| customers with identical default segment | 44 | 44 | 100.00 | Existing segment has zero variance; RFM required |

### Invoice Arithmetic Consistency

| identity | total_invoices | failing_count | failing_pct | worst_mismatch |
| --- | --- | --- | --- | --- |
| sum(items.lineTotal) == subtotal | 404 | 24 | 5.94 | 10,220.00 |
| subtotal - discount + shippingCost == total | 404 | 0 | 0.00 | 0.00 |

> Note: 24 of 24 invoices failing `sum(items.lineTotal) == subtotal` are `amountOnly = True` invoices with `items = []` (`sum = 0`) and `subtotal > 0`.

## T1.4 Pain Points

| priority | pain_point | count | pct | impact_on_analysis |
| --- | --- | --- | --- | --- |
| 1 | Mixed document types in invoices (importer/supplier mixed with customer sales) | 233 / 404 | 57.67 | Naive non-cancelled sum is 1,463,000.43 vs pure customer sales 266,482.00 across 171 invoices (~5.49x overstatement; customer+supplier non-cancelled is 272,032.00 across 174). All sales KPIs must filter accountPartyType == 'customer' and status != 'cancelled'. |
| 2 | 100% manual invoice line items (empty productId) and zero item costPrice | 2010 / 2010 items (costPrice=0: 2010/2010) | 100.00 | No direct FK join from invoice items to products; product analytics require Arabic name normalization, and item-level gross margin cannot rely on items.costPrice. |
| 3 | Unconfigured product catalog (salePrice = 0, needsSetup = true) and empty categories | 181 / 181 products (categories: 0 rows) | 100.00 | Products store cannot supply selling prices or categories; category dimensions must be derived from normalized item/product names or labeled Unknown. |
| 4 | Missing salesId on invoices | 399 / 404 | 98.76 | Sales-rep attribution covers only 5 of 404 invoices, making rep rankings non-viable. |
| 5 | Missing branchId on invoices | 185 / 404 | 45.79 | Branch-level sales and purchase breakdowns will carry a large Unassigned bucket. |
| 6 | amountOnly invoices with empty items array | 24 / 404 | 5.94 | 24 invoices store subtotal/total without line items; invoice-level revenue exceeds sum of flattened line_items unless handled explicitly. |
| 7 | invoiceDate differs from createdAt calendar day + short ~10-week window | 83 / 404 | 20.54 | Backdated/late entry requires using invoiceDate as official sale date; ~10 weeks (2026-10-02 to 2026-12-10) restricts forecasting to short-horizon trend/MA. |
| 8 | Cancelled invoices present in store | 11 / 404 (393 non-cancelled) | 2.72 | Must exclude status == 'cancelled' before revenue, purchase, and RFM calculations. |
| 9 | Customer segment uninformative, missing customer branchId, and invalid party phones | segment=1 val: 44/44; branchId empty: 3/44; bad phones: cust 1/44, supp 91/106 | 85.85 | Requires building RFM segmentation from scratch, handling missing customer branches, and avoiding strict phone-only joins on suppliers. |
| 10 | Documentation mismatches in PLAN.md / CLAUDE.md vs actual backup | 25 stores (7 empty) vs 27 claimed; start 2026-10-02 vs 2026-10-22 | 100.00 | Downstream ETL and forecasting must read actual schema and date bounds rather than doc assumptions. |

## T1.5 Requirement Gathering & Data Gaps

### Business Questions & Required KPIs (PLAN.md Phases 5-9)

| phase | business_question | required_kpis_outputs |
| --- | --- | --- |
| Phase 5 (KPI & BI API) | What are overall sales, order count, AOV, gross profit, return rate, and WoW growth? | Revenue, Orders, AOV, Gross Profit, Return Rate, WoW Growth (%) |
| Phase 5 (KPI & BI API) | How do sales trend daily/weekly and across branches? | Sales trend (day/week), Sales by branch, Top products (via normalized item names), Top reps (gap) |
| Phase 6 (Customer Analytics) | Who are our best, loyal, new, and at-risk customers? | RFM scores & segments (Champions/Loyal/Potential/At Risk/New), Repeat Purchase Rate, Avg Orders/Customer |
| Phase 7 (Supplier Performance) | Which suppliers/importers drive purchase volume and carry outstanding balances? | Weekly purchase trends, Vendor ranking (volume, invoice count, ledger balance), Proxy entry lag |
| Phase 8 (Forecast & Inventory) | What are expected sales over the next 14 days and which SKUs need restocking? | 7-day MA, 14-day Linear Regression forecast + MAE, Weekday seasonality, Restock list |
| Phase 9 (Alerts & Next Steps) | Which sales days, discounts, low-stock items, or balances require immediate action? | Z-score > 2 anomalies, High-discount/below-cost flags, Low-stock/At-Risk/Supplier alerts, Executive summary |

### Explicit Data Gaps (Cannot Be Answered from Current Backup)

| gap | observed_evidence | upstream_capture_needed |
| --- | --- | --- |
| Conversion rate | No foot-traffic, web session, quote, or visit store in backup | Capture POS walk-in/inquiry counts or e-commerce session/cart-start events with timestamps |
| Real supplier lead time | No purchase-order request date vs goods-received date (only invoiceDate vs createdAt entry lag) | Record PO creation/order date and warehouse receiving date per supplier purchase |
| Online vs. in-store channel split | No channel/source field on invoices; shippingRequired/shippingStatus are uninformative | Add a mandatory sales channel enum (e.g. store, online, phone, wholesale) on every invoice |
| Product category | categories store has 0 rows; products store has no category column | Populate categories taxonomy and require categoryId on every product record |
| Product-level sales & SKU linkage | 2010/2010 (100%) line items are manual=true with empty productId (2010); 24/404 invoices are amountOnly with 0 items | Enforce catalog SKU selection at POS (disable free-text manual items and require item lines on invoices) |
| Sales-rep performance | invoices.salesId is empty on 399/404 (98.76%) invoices | Make salesId a required field when creating customer sales invoices |
| Item-level gross profit / realized margin | items.costPrice is 0 on 2010/2010 (100%) invoice line items | Snapshot weighted-average or catalog costPrice onto each invoice line item at sale time |
