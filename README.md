# AboSetta — Data, BI & AI (Month 1 Training Project)

Training project: turn the AboSetta retail backup (JSON) into clean data, a small star-schema warehouse (SQLite), and a FastAPI service exposing KPIs, customer/supplier analytics, a simple forecast and alerts.

- Tasks brief: `docs/HVIA_AboSetta_Month1_Final_Tasks.pdf`
- Raw data: `data/raw/abosetta_backup.json` (fictional names)

> The PDF and the raw JSON are git-ignored: put them in those paths locally before running anything.
- Plan, phases, tasks and tests: [PLAN.md](PLAN.md)

## Setup

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

## Status

Phase 1 (Business Understanding & Data Audit) is done — see [reports/data_audit.md](reports/data_audit.md)
and `notebooks/01_data_audit.ipynb`. Next up is Phase 2 (Data Cleaning).

The audit changed the plan in three material ways, so read it before touching Phases 2–5:

- `invoices` is not a sales table. `accountPartyType` splits it into 171 customer sales, 229 importer
  purchases and 4 supplier invoices. Summing all non-cancelled totals overstates revenue 5.49×
  (1,463,000 vs the real 266,482).
- Gross Profit is not computable — every line item has `costPrice = 0` and there is no item-to-product
  join, so the KPI was replaced with Revenue − Expenses.
- Sales-rep analytics were dropped: `salesId` is empty on 399 of 404 invoices.
