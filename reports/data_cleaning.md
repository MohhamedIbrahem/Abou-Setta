# AboSetta Data Cleaning Report (Phase 2)

> Generated automatically by `python -m src.clean` from `data/raw/abosetta_backup.json` (read-only, UTF-8).

## T2.8 Before / After Data Quality Summary

| metric | before | after | change_or_note |
| --- | --- | --- | --- |
| Sales revenue (non-cancelled) | 1,463,000.43 (393 mixed invoices) | 266,482.00 (171 customer invoices) | 5.49x overstatement corrected by accountPartyType=='customer' |
| Invoice document split (active / cancelled) | 404 mixed rows | 171 sales, 219 importer, 3 supplier (11 cancelled dropped) | 10 importer + 1 supplier cancelled; 0 customer cancelled |
| Flattened invoice_items rows | 0 table (nested inside invoices) | 2010 rows | 566 on customer invoices |
| Flattened payments rows | 0 table (nested inside invoices) | 265 rows | Extracted from invoices.payments |
| Invoice validation pass rate | 94.06% (380/404) | 100.00% (404/404) | 24 amountOnly false failures fixed |
| customers row count | 44 | 44 | 0 duplicates removed (verified zero in audit) |
| customers non-empty cleaned names | 100.00% (44/44) | 100.00% (44/44) | Arabic variants & whitespace normalized; *_raw kept |
| customers valid phones (11 digits starting with 01) | 100.00% (44/44 non-empty) | 97.73% (43/44 valid) | 1 invalid cleared to ''; phone_raw kept |
| suppliers row count | 106 | 106 | 0 duplicates removed (verified zero in audit) |
| suppliers non-empty cleaned names | 100.00% (106/106) | 100.00% (106/106) | Arabic variants & whitespace normalized; *_raw kept |
| suppliers valid phones (11 digits starting with 01) | 100.00% (106/106 non-empty) | 14.15% (15/106 valid) | 91 invalid cleared to ''; phone_raw kept |
| products row count | 181 | 181 | 0 duplicates removed (verified zero in audit) |
| products non-empty cleaned names | 100.00% (181/181) | 100.00% (181/181) | Arabic variants & whitespace normalized; *_raw kept |
| invoice_items non-empty name_clean | 100.00% (2010/2010) | 100.00% (2010/2010) | Normalized for catalog matching |

## T2.2 Invoice Split & Cancellation Breakdown

| split_table | accountPartyType | raw_rows | cancelled_dropped | active_rows | active_total | active_line_items | active_payments |
| --- | --- | --- | --- | --- | --- | --- | --- |
| sales_invoices | customer | 171 | 0 | 171 | 266,482.00 | 566 | 139 |
| importer_invoices | importer | 229 | 10 | 219 | 1,190,968.43 | 1401 | 125 |
| supplier_invoices | supplier | 4 | 1 | 3 | 5,550.00 | 8 | 0 |

> Note: All 11 cancelled invoices are `importer` (10) and `supplier` (1). Zero `customer` sales invoices are cancelled, so the cancelled filter leaves all 171 customer sales invoices intact.

## Rules Applied

- **T2.1 Date parsing**: Converted all date-bearing columns (`invoiceDate`, `date`, `createdAt`, `dueDate`, `updatedAt`, `cancelledAt`) to tz-naive UTC `datetime64`. `invoiceDate` is used as the official sale date (not `createdAt`, which differs on 83/404 invoices).
- **T2.2 Document classification**: Built `split_invoices_by_party` on top of `filter_sales_invoices` to separate `customer` (`sales_invoices`), `importer` (`importer_invoices`), and `supplier` (`supplier_invoices`), dropping `status == 'cancelled'` rows.
- **T2.3 Standardized Arabic names**: Applied `normalize_arabic` (collapse whitespace, `أ/إ/آ -> ا`, `ة -> ه`, `ى -> ي`) to `customers.name`, `suppliers.name`, `products.name`, and invoice party names while preserving originals in `*_raw` columns.
- **T2.4 Duplicate removal (not needed)**: Audit verified zero duplicates across customers, suppliers, and products by normalized name, phone, and SKU. No deduplication logic is applied; enforced as a test guard instead.
- **T2.5 Phone cleaning**: Applied `clean_phone` (digits only, 11 digits starting with `01`; else `""`) while keeping originals in `phone_raw` / `customerPhone_raw`. Duplicate checks ignore empty strings so collapsed invalid numbers do not falsely match.
- **T2.6 Invoice validation**: Checked `abs((subtotal - discount + shippingCost) - total) <= 0.01` (`404/404` pass) and `abs(sum(items.lineTotal) - subtotal) <= 0.01` for non-`amountOnly` invoices, marking the 24 `amountOnly=True` invoices with `amount_only=True` and `items_ok=True` (`404/404` overall valid).
- **T2.7 Nested array flattening**: Flattened `invoices.items` into `invoice_items.csv` (2010 rows, with `name_clean`) and `invoices.payments` into `payments.csv` (265 rows).
