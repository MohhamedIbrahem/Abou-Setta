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

All Month 1 phases (0-9) are done: data audit, cleaning, ETL pipeline, star-schema warehouse, the
FastAPI analytics service, customer and supplier analytics, forecasting and alerts. `pytest -q` runs
107 tests. Final deliverable: [reports/month1_executive_summary.md](reports/month1_executive_summary.md).

Notebooks: `notebooks/01_data_audit.ipynb` (Phase 1) and `notebooks/02_analytics_walkthrough.ipynb`
(Phases 2-9, run after the pipeline; committed without outputs so no customer records are stored in git).

The audit changed the plan in three material ways, so read it before touching Phases 2–5:

- `invoices` is not a sales table. `accountPartyType` splits it into 171 customer sales, 229 importer
  purchases and 4 supplier invoices. Summing all non-cancelled totals overstates revenue 5.49×
  (1,463,000 vs the real 266,482).
- Gross Profit is not computable — every line item has `costPrice = 0` and there is no item-to-product
  join, so the KPI was replaced with Revenue − Expenses.
- Sales-rep analytics were dropped: `salesId` is empty on 399 of 404 invoices.

## Warehouse schema

```mermaid
erDiagram
    Dim_Date ||--o{ Fact_Sales : date_key
    Dim_Product ||--o{ Fact_Sales : product_key
    Dim_Customer ||--o{ Fact_Sales : customer_key
    Dim_Store ||--o{ Fact_Sales : store_key
    Dim_Date ||--o{ Fact_Sales_Invoice : date_key
    Dim_Customer ||--o{ Fact_Sales_Invoice : customer_key
    Dim_Store ||--o{ Fact_Sales_Invoice : store_key
    Fact_Sales_Invoice ||--o{ Fact_Sales : invoice_key
    Dim_Date ||--o{ Fact_Purchases : date_key
    Dim_Product ||--o{ Fact_Purchases : product_key
    Dim_Supplier ||--o{ Fact_Purchases : supplier_key

    Dim_Date {
        int date_key PK
        text date
        int day
        int week
        int month
        int quarter
        int year
        text weekday
    }

    Dim_Product {
        text product_key PK
        text product_name
        text source
        text sku
        real cost_price
        real sale_price
        int catalog_match
    }

    Dim_Customer {
        text customer_key PK
        text customer_name
        text phone
        text branch
    }

    Dim_Store {
        text store_key PK
        text store_name
        text address
    }

    Dim_Supplier {
        text supplier_key PK
        text supplier_name
        text phone
        text type
    }

    Fact_Sales {
        text sales_key PK
        text invoice_key FK
        int date_key FK
        text product_key FK
        text customer_key FK
        text store_key FK
        real quantity
        real unit_price
        real sales_amount
    }

    Fact_Sales_Invoice {
        text invoice_key PK
        text invoice_number
        int date_key FK
        text customer_key FK
        text store_key FK
        real subtotal
        real discount
        real shipping_cost
        real total
        int line_count
        int amount_only
    }

    Fact_Purchases {
        int date_key FK
        text product_key FK
        text supplier_key FK
        real quantity
        real unit_cost
        real amount
        text source
    }
```

## Running the API

Build the SQLite warehouse first, then start the FastAPI server and browse `/docs`:

```powershell
.venv\Scripts\python.exe -m src.pipeline
.venv\Scripts\python.exe -m uvicorn src.api.main:app --reload
```

## Dashboard

With the server running, open **http://127.0.0.1:8000/** (it redirects to `/ui/`). The dashboard is plain
HTML, CSS and JavaScript in `ui/`, served by the same FastAPI app. There's no build step and no extra
dependencies. Its warm teal, coral and gold identity is designed for Abou Setta, a baby-celebration
(sebou) supplies store, with a light/dark theme toggle that remembers the visitor's choice. It reads
the endpoints below and has six views:

- **Sales**: date and branch filters, revenue, a calendar of every sales day, KPIs, weekly and per-branch revenue, best-selling items
- **Assistant**: Arabic/English business questions, grounded charts/tables and proactive insights
- **Customers**: RFM segments, top customers (select one for their purchases)
- **Suppliers**: weekly purchases by channel, supplier ranking (select one for documents and ledger)
- **Forecast**: daily sales with the trend projection and its reliability warning, weekday pattern, restock plan
- **Alerts**: alerts filtered by type and severity, what each check found, recommendations

Each chart has a "Show as table" view. Light and dark mode start from the system setting and can be switched in the header.

## AI assistant (Gemini)

The **Assistant** tab answers questions about the business in English or Arabic, keeps the conversation
context for follow-ups, and lists proactive **insights**. Each insight says what was found, why it matters, the
evidence, the action, how urgent it is, how confident the data allows us to be, and whether it is a fact, a
forecast or a data gap.

How it stays grounded: Gemini only understands the question and explains results. Every number comes from the
existing analytics through read-only tools (`src/ai/tools.py`). The tables and charts under an answer are built
from that tool output, not from the model's text, and each answer lists the data it was **based on**. Forecasts
and anomalies come from the statistical code in `src/analytics/`, and insights come from `src/ai/insights.py`,
which uses no LLM. The assistant has no write tools, so it can't change records.

Setup:

```powershell
copy .env.example .env      # then put your key in .env: GEMINI_API_KEY=...
```

Get a key at https://aistudio.google.com/apikey. `GEMINI_MODEL` defaults to `gemini-3.1-flash-lite`. The
key is read from `.env` on each request and is never sent to the browser. Without a key, the insights and the
rest of the dashboard still work; only chat and the AI summary are disabled.

Privacy: questions and the analytics results needed to answer them, including customer and supplier names,
are sent to Google's Gemini API.

AI endpoints: `GET /ai/status`, `GET /ai/insights`, `POST /ai/insights/summary`, `POST /ai/chat`
(send the whole conversation each time; the server keeps no state).

If you edit Python files while the server runs, use `uvicorn src.api.main:app --reload --reload-dir src`
so the reloader doesn't watch `.venv`.

Endpoints:

- Phase 5: `GET /health`, `GET /kpis/summary`, `GET /sales/trend`, `GET /sales/by-branch`, `GET /sales/top-products`
- Phase 6: `GET /customers/segments`, `GET /customers/top`, `GET /customers/{customer_id}`
- Phase 7: `GET /suppliers/ranking`, `GET /suppliers/purchase-trend`, `GET /suppliers/{supplier_id}`
- Phases 8-9: see below

Run the tests with `.venv\Scripts\python.exe -m pytest -q`.

## Forecast, alerts and the final report (Phases 8–9)

- `GET /forecast/sales?days=14`: daily history + 7-day MA and a linear trend projection. Every response
  carries `model_quality.reliable = false`. 26 active days in 10 weeks cannot support a dependable forecast.
- `GET /forecast/weekday-pattern`: mean and total revenue per weekday.
- `GET /inventory/restock?cover_days=14`: reorder need for the 11 of 181 products with name-matched sales.
- `GET /alerts?type=&severity=`: sales anomalies (z > 2), large discounts, stock depletion, vendor balances,
  revenue concentration, plus checks that found nothing (at-risk customers) or cannot be computed (below cost).
- `GET /recommendations`: 7 recommendations, each with live-measured evidence.

The project's final deliverable is [reports/month1_executive_summary.md](reports/month1_executive_summary.md).
Read its **open question on importer invoices** before using any figure.
