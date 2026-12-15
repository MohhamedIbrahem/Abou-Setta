# AboSetta: Month 1 Executive Summary

**Scope:** one JSON backup of the AboSetta retail system (25 stores, 5,097 rows), covering
**2026-10-02 → 2026-12-10** (70 days). Built: an audited and cleaned dataset, a SQLite star-schema
warehouse, and a read-only FastAPI service with KPI, customer, supplier, forecast and alert endpoints
(browse at `/docs`).

> **Read the open question first.** Every figure below assumes that the **171 customer invoices are
> the only sales**. A second group of 229 "importer" invoices could be either purchases or wholesale
> sales, and the data does not settle which. If they are sales, revenue is about **5.5x** higher than
> reported here. See [Open question: what are the importer invoices?](#open-question-what-are-the-importer-invoices).

---

## 1. Headline numbers (current model)

| KPI | Value | Note |
|---|---:|---|
| Revenue | **266,482.00** | 171 non-cancelled invoices with `accountPartyType = "customer"` |
| Orders | **171** | |
| Average order value | **1,558.37** | |
| Expenses | 90,445.00 | 57 rows; no business date, no branch |
| Net after expenses | **176,037.00** | 266,482.00 − 90,445.00. This is **not** gross profit (see section 3) |
| Return rate | **0.0%** | No customer return is recorded. The only `returns` row (1,100.00) is an importer refund and is excluded |
| Week-over-week growth (last two ISO weeks) | 57.08% | Reflects the late onboarding burst, not steady growth |

**How the sales are shaped:**

- **Short and back-loaded.** Only 26 of the 70 days have any sales; 44 days (63%) are zero. 121 of the
  171 invoices fall in December. The biggest day is 2026-12-06 at 32,110.00.
- **One customer dominates.** Customer `CUS-1793648978153-3cigh` accounts for **159,675.00 = 59.92%**
  of revenue over 52 invoices and is the only "Champion". The other 42 buying customers share 40%.
  39 of the 43 buying customers made their first purchase in the final 5 days.
- **Branch is often missing.** 27 of the 171 invoices (105,895.00 = 39.74% of revenue) have no branch.
  Branch figures always show this as an `Unassigned` row.
- **Discounts.** 83 invoices carry a discount totalling 4,074.00. On 19 of them the discount is over
  20% of the subtotal; the highest is 83.33% (`INV-1796751083515-rl900`).
- **Supplier payables.** The ledger shows **3,601,824.17** owed to 30 vendor accounts. The five
  largest single balances are between 275,205.00 and 401,349.00.

## 2. What was built

| Phase | Deliverable |
|---|---|
| 1 Audit | `reports/data_audit.md`: found that `invoices` mixes three document types |
| 2 Cleaning | Arabic normalization, phone cleaning, invoice split by `accountPartyType`, validation rules |
| 3–4 ETL + warehouse | `python -m src.pipeline` builds `data/processed/abosetta.db`: 5 dimensions, 3 facts, 4 views. Reconciles to 266,482.00 / 171 invoices |
| 5 KPI API | `/kpis/summary`, `/sales/trend`, `/sales/by-branch`, `/sales/top-products` |
| 6 Customers | Rule-based RFM: `/customers/segments`, `/customers/top`, `/customers/{id}` |
| 7 Suppliers | `/suppliers/ranking`, `/suppliers/purchase-trend`, `/suppliers/{id}` |
| 8 Forecast | `/forecast/sales?days=14`, `/forecast/weekday-pattern`, `/inventory/restock?cover_days=14` |
| 9 Alerts | `/alerts?type=&severity=`, `/recommendations` |

There are 107 automated tests (pytest + FastAPI `TestClient`).

### Forecast (Phase 8): built, but not dependable

- **Method.** A linear trend on the day index, fitted to **all 70 calendar days**, with 0.0 on days
  that had no sales. The zero days are kept: dropping them would raise the daily level from 3,806.89
  to 10,249.31 and hide that most days have no sales. Predictions are clamped at 0.
- **Fit.** The trend rises 114.86 per day, but R² is only **0.118**: it explains almost none of the
  day-to-day variation.
- **Hold-out test.** Fitted on the first 63 days and scored on the last 7: MAE **12,329.37** per day.
  Simply predicting the average day gives 12,892.33, so the trend is barely better. On those 7 days
  the model predicted 27,087.02 in total against 98,257.00 actual.
- **What the API says.** Every forecast response carries a `model_quality` block with
  `reliable: false`. With 26 active days over 10 weeks and a 5-day onboarding burst at the end, a
  14-day projection cannot be relied on.
- **Weekdays.** There are exactly 10 of each weekday in the range. Average revenue per day:
  Monday 5,180.50 (highest) · Thursday 4,574.50 · Wednesday 4,069.70 · Sunday 4,044.00 ·
  Tuesday 3,463.00 · Friday 3,114.00 · Saturday 2,202.50 (lowest). Each weekday has only about 10
  observations, so one big day can move its average by thousands. This is not a stable seasonal pattern.
- **Restock.** Only **11 of 181** catalog products can be matched to any sale (by item name), so
  restock advice covers those 11 at most. At a 14-day cover, none needs reordering. Four products are
  at zero stock, but none of them matches a sale, so their demand is unknown. `lowStock` is 0 on all
  181 products (never set), so the endpoint takes `cover_days` as an input instead. Stock levels are
  also probably overstated: `inventoryMovements` holds no sale movements at all (247
  `supplier_purchase`, 4 `edit_purchase`, 5 `delete_party_reversal`), so no sale has ever reduced stock.

### Alerts (Phase 9)

`/alerts` returns 33 alerts (11 high, 22 medium). It also reports every rule, including rules that
found nothing and rules that cannot be calculated.

| Alert type | Count | Rule |
|---|---:|---|
| `sales_anomaly` | 4 | Daily revenue more than 2 standard deviations above the mean (z > 2), using the population sd of 6,744.01 (ddof=0) over all 70 days. Days: 2026-11-06 (18,470.00, z 2.17) · 2026-11-09 (22,280.00, z 2.74) · **2026-12-06 (32,110.00, z 4.20)** · 2026-12-08 (21,405.00, z 2.61). The sample sd (ddof=1) flags the same 4 days |
| `large_discount` | 19 | Discount over 20% of the subtotal; 50% or more is high severity (6 invoices) |
| `stock_depletion` | 4 | The 4 products at zero stock (demand unknown) |
| `vendor_balance` | 5 | The 5 largest ledger balances, one per vendor and party type: qliur −401,349.00 · av2i4 −401,130.00 · 0tywr −329,786.00 · kqn70 −276,165.00 · rqv5u −275,205.00 (negative = we owe) |
| `revenue_concentration` | 1 | High: one customer is 59.92% of revenue |
| `at_risk_customer` | **0** | Every customer bought within 0–4 days of the last date in the data, so nobody has lapsed. The rule (no purchase in 30 days) was not loosened to create alerts |
| `below_cost_sale` | not computable | No line item has a cost and none is linked to a product. The catalog cost was not used as a stand-in |

## 3. What the data could not answer

| Question | Why not |
|---|---|
| **Gross profit / COGS** | All 2,010 invoice lines have `costPrice = 0` and no `productId`, so there is no cost of goods. Only revenue minus expenses is reported |
| **Below-cost sales** | Same reason: there is no cost to compare the price against |
| **Conversion rate** | There is no visitor or traffic data |
| **Product-level sales** | All 2,010 lines are free-text entries. Only ~12.7% of sales lines (72 of 566, 11 products) match the catalog by name. Product rankings, restock and stock-out risk are partial |
| **Product category** | The `categories` store is empty |
| **Sales-rep performance** | `salesId` is empty on 399 of 404 invoices |
| **Real supplier lead time** | There are no purchase-order or goods-receipt dates. The time between `invoiceDate` and `createdAt` measures data-entry delay, not delivery time |
| **Customer balances / credit** | The ledger has no customer rows, only `supplier` and `importer` |
| **Online vs in-store channel** | No field records it |
| **Reliable forecast or seasonality** | 26 active days, mostly in the last week (see section 2) |
| **Reorder thresholds** | `lowStock` is 0 on all 181 products |

## Open question: what are the importer invoices?

> **Status: UNRESOLVED. It needs an answer from the business before any figure in this report is
> used for a decision.**

`invoices` contains **229** documents with `accountPartyType = "importer"`. 219 are not cancelled,
totalling **1,190,968.43**. The current model treats them as **purchases**: they are left out of
revenue and loaded into `Fact_Purchases`. The evidence points both ways.

**Evidence they are purchases (the current model):**

- `accountPartyType` is `"importer"` on all of them, and `isSupplierImporter` is `true` on all 229.
- `supplierId` is filled on all 219 active documents and every value matches a record in the
  `suppliers` store. The `customerId` field also holds a supplier id.

**Evidence they may be wholesale sales to importers:**

- **Document numbering.** They use the same `INV-` prefix as customer sales. Real purchases
  (`supplierPurchases`) use `PUR-`.
- **Payment receipts.** 120 of the 126 importer payments are `COL-` receipts ("collections"). Customer
  invoices use `RCPT` receipts (137 of 139), and supplier purchases use `SPAY`.
- **Cash direction in the ledger.** Importer ledger rows sum to **+1,326,450.00** and record cash
  coming in (positive `treasuryEffect`). Supplier rows sum to **−3,306,807.17** and record cash going
  out (negative `treasuryEffect`).
- **Stock movements.** `inventoryMovements` only records purchase-side events (247 `supplier_purchase`,
  4 `edit_purchase` and 5 `delete_party_reversal` rows), referencing `PUR-` purchases or parties. No
  invoice of either kind moves stock, so stock movements cannot settle the question.

**What changes if they are sales:**

- Total sales become about **1,457,450.43** (266,482.00 + 1,190,968.43) instead of **266,482.00**,
  roughly 5.5x higher.
- `Fact_Purchases` would overstate purchases by **1,190,968.43** (the document totals; the line items
  in `Fact_Purchases` sum to 1,197,733.43).
- AOV, customer concentration, branch shares, the forecast and the alerts would all need to be recalculated.

**Every number in this report assumes the current model** (sales = the 171 customer invoices). The
model has deliberately not been changed: this needs a business answer, not a technical one.

A related ledger issue: two parties (`SUP-1793739483491-cw9ac`, `SUP-1793739795954-6k2oj`) have
an opening balance and settlements recorded under **both** `supplier` and `importer` on the same dates.
For `cw9ac` the opening balance (−241,472.00) and six settlements match exactly, with one extra
10,000.00 settlement on the supplier side. That looks like a duplicated account. `/alerts` keeps the two
balances separate. The Phase 7 `/suppliers/ranking` adds them together (giving −283,944.00 for
`cw9ac`), which probably double-counts.

## 4. Recommendations

Each recommendation is backed by a figure measured in this project. `/recommendations` returns
them with the evidence calculated live.

1. **Link every invoice line to a catalog product.** 2,010 of 2,010 lines (100%) are free-text
   entries with no `productId`. This blocks product analytics, stock reduction on sale and restock
   planning beyond 11 products.
2. **Record the cost on each sold line.** All 2,010 lines have `costPrice = 0`, so gross profit and
   below-cost checks are impossible.
3. **Reduce dependence on one customer.** One account is 59.92% of revenue (159,675.00 of 266,482.00).
4. **Require a branch on every sales invoice.** 27 of 171 invoices (105,895.00, 39.74% of revenue)
   have no branch.
5. **Record the sales rep.** `salesId` is empty on all 171 customer sales invoices (100%; 399 of 404 across all invoice types).
6. **Set real reorder thresholds.** `lowStock` is 0 on 181 of 181 products.
7. **Fix supplier contact data.** Only 15 of 106 supplier phone numbers are valid; the rest are
   placeholders such as `010000`. Start with the vendors that hold the largest balances.

## 5. Month 2 roadmap

1. **Settle the importer question** with the business owner: are the 229 importer invoices purchases
   or wholesale sales? Then update the warehouse and rerun every KPI. Everything else depends on this.
2. **Resolve the duplicated ledger accounts** (`cw9ac`, `6k2oj`) and decide whether ledger balances are
   kept per party or per party type.
3. **Fix the source system's data entry:** required `productId`, cost captured on each sold line,
   required `branchId` and `salesId` on invoices. These unlock gross profit, product sales and rep
   analytics.
4. **Make sales reduce stock** (record a stock movement for each sale), and set `lowStock` for at least the
   products that have demand data.
5. **Get a fresh, longer data extract** (at least 6 months) and add incremental loading to the
   pipeline, so the forecast and RFM recency have a real history to work with.
6. **Re-evaluate the forecast** on the longer history: weekday effect, a rolling hold-out test, and a
   naive baseline it must beat before it is called reliable.
7. **Clean up the supplier master data** (valid phones, supplier type) and add true lead-time fields
   (order date and receipt date) to purchases.
8. **Schedule the pipeline** and expose alerts as a daily digest (still local, no new infrastructure).

---
*Generated from the Month 1 codebase and the warehouse built by `python -m src.pipeline`. Unknown values
are reported as unknown, not as zero.*
