# AboSetta — Month 1 Final Tasks: Implementation Plan

> مشروع تدريبي: نشتغل على الـ JSON backup بتاع أبو ستة ونطلع المطلوب في الـ PDF (10 صفحات) بأبسط شكل.
> القاعدة: **Python + pandas + SQLite + FastAPI**، من غير over-engineering.
> الـ analytics كلها بتتعرض كـ REST API (JSON)، والـ Swagger UI (`/docs`) هو طريقة الاستعراض والتجربة.

---

## 1. فهم الداتا (من الـ backup)

الملف: `data/raw/abosetta_backup.json` → `stores` فيها 27 جدول.
الجداول اللي هنشتغل عليها فعلًا:

| Store | Rows | هنستخدمه في |
|---|---|---|
| `invoices` (+ `items`, `payments` جواها) | 404 | المبيعات، KPIs، Forecast |
| `customers` | 44 | Segmentation / RFM |
| `products` | 181 | Dim_Product، المخزون |
| `branches` | 3 | Dim_Store |
| `sales` (مندوبين) | 6 | أداء المبيعات |
| `suppliers` | 106 | Supplier performance |
| `supplierPurchases` | 72 | Purchase trends |
| `ledger` | 302 | أرصدة وتسويات العملاء/الموردين |
| `expenses` | 57 | المصروفات / الربح |
| `returns` | 1 | Return rate |
| `inventoryBalances` / `inventoryMovements` | 181 / 256 | Restock planning |

هنتجاهل: `audit`, `approvals`, `notifications`, `settings`, `users` والجداول الفاضية (`categories`, `partners`, `stockTransfers`, ...).

**ملاحظات أولية على جودة الداتا** (هتتأكد في Phase 1):
- الفترة قصيرة: الفواتير من **2026-10 لـ 2026-12-10** (~6 أسابيع) → الـ forecasting هيكون بسيط.
- `invoiceDate` ممكن يختلف عن `createdAt` (فواتير اتسجلت متأخر).
- 11 فاتورة `cancelled` لازم تتشال من المبيعات.
- items كتير `manual: true` من غير `productId` (أصناف مكتوبة باليد).
- products كتير `salePrice = 0` و `needsSetup = true`؛ `categories` فاضي → مفيش Category جاهزة.
- `segment` كله "عادي" → الـ segmentation هنبنيها إحنا (RFM).
- `branchId` فاضي في بعض العملاء.

---

## 2. هيكل المشروع (المستهدف)

```
abosetta_project/
├── docs/               # الـ PDF بتاع التاسكات
├── data/
│   ├── raw/            # الـ JSON الأصلي (مش بيتعدل)
│   └── processed/      # CSV/Parquet بعد التنضيف + abosetta.db (SQLite)
├── notebooks/          # استكشاف وتحليل لكل phase
├── src/
│   ├── extract.py      # قراءة JSON → DataFrames
│   ├── clean.py        # قواعد التنضيف والجودة
│   ├── model.py        # بناء Star Schema
│   ├── pipeline.py     # تشغيل ETL كامل بأمر واحد
│   ├── analytics/      # kpis.py, rfm.py, suppliers.py, forecast.py, alerts.py
│   └── api/
│       ├── main.py     # FastAPI app
│       ├── db.py       # اتصال SQLite
│       ├── schemas.py  # Pydantic response models
│       └── routers/    # kpis.py, customers.py, suppliers.py, forecast.py, alerts.py
├── tests/              # pytest
├── reports/            # Data audit report، Executive summary
├── PLAN.md
├── requirements.txt
└── README.md
```

---

## 3. Phases & Tasks

كل Phase = صفحة من الـ PDF تقريبًا. كل Task ليها **Deliverable** و**Done when**.

### Phase 0 — Setup
- [x] T0.1 إنشاء الريبو + `.gitignore` + `requirements.txt` + `PLAN.md`
- [ ] T0.2 عمل virtual env وتسطيب المكتبات
- [x] T0.3 نقل الـ JSON لـ `data/raw/abosetta_backup.json` والـ PDF لـ `docs/`

**Done when:** `pip install -r requirements.txt` يشتغل و`pytest` يرن (حتى لو مفيش tests).

---

### Phase 1 — Business Understanding & Data Audit (صفحة 02)
- [x] T1.1 **Source Mapping**: جدول لكل store (الأعمدة، النوع، العلاقات بين الـ IDs)
- [x] T1.2 **Data Availability**: عدد الصفوف، الفترة الزمنية، نسبة الـ nulls لكل عمود
- [x] T1.3 **Data Quality checks**: duplicates، قيم سالبة، IDs مش موجودة (orphans)، أسعار = 0
- [x] T1.4 **Pain Points**: قايمة بالمشاكل اللي لقيناها وتأثيرها على التحليل
- [x] T1.5 **Requirement Gathering**: قايمة الأسئلة اللي البيزنس عايز يجاوب عليها (KPIs المطلوبة)

**Deliverable:** `notebooks/01_data_audit.ipynb` + `reports/data_audit.md`

---

### Phase 2 — Data Cleaning & Quality Rules (صفحة 03)
- [ ] T2.1 تحويل كل التواريخ لـ datetime واختيار `invoiceDate` كتاريخ البيع الرسمي
- [ ] T2.2 استبعاد الفواتير الـ `cancelled`
- [ ] T2.3 **Standardized Names**: تنضيف الأسماء العربي (مسافات زيادة، أ/إ/آ → ا، ة/ه، ى/ي) للعملاء والمنتجات والموردين
- [ ] T2.4 **Duplicates Removal**: عملاء مكررين (نفس التليفون/الاسم بعد التنضيف)، موردين مكررين
- [ ] T2.5 تنضيف أرقام التليفون (أرقام بس، 11 رقم، يبدأ بـ 01)
- [ ] T2.6 **Validated Transactions**: `sum(lineTotal) == subtotal` و `subtotal - discount + shipping == total`
- [ ] T2.7 Flatten لـ `invoice.items` → جدول `invoice_items` و`invoice.payments` → `payments`
- [ ] T2.8 Data Quality score (% صفوف سليمة) قبل وبعد

**Deliverable:** `src/clean.py` + `data/processed/*.csv` + قسم "Before/After" في الريبورت

---

### Phase 3 — ETL Pipeline & Automation (صفحة 04)
- [ ] T3.1 `extract.py`: قراءة الـ JSON وإرجاع dict من DataFrames
- [ ] T3.2 `transform`: استدعاء قواعد Phase 2
- [ ] T3.3 `load`: حفظ في SQLite (`data/processed/abosetta.db`) + CSV
- [ ] T3.4 `pipeline.py`: أمر واحد `python -m src.pipeline` يعمل كله، مع logging لعدد الصفوف في كل خطوة
- [ ] T3.5 (اختياري) تشغيل الـ pipeline على أي backup جديد بإسم مختلف (argument)

**Deliverable:** pipeline شغال end-to-end في < دقيقة

---

### Phase 4 — Unified Data Model & Warehouse (صفحة 05)
Star schema بسيط في SQLite:

- **Fact_Sales** (grain = سطر في فاتورة): `sales_key, date_key, product_key, customer_key, store_key, salesrep_key, quantity, unit_price, sales_amount, cost_amount`
- **Fact_Purchases** (grain = سطر في فاتورة مشتريات): `date_key, product_key, supplier_key, quantity, unit_cost, amount`
- **Dim_Date**: `date_key, date, day, week, month, quarter, year, weekday`
- **Dim_Product**: `product_key, sku, product_name, category (مستنتجة من الاسم لو أمكن، وإلا "Unknown"), cost_price, sale_price`
- **Dim_Customer**: `customer_key, customer_name, phone, segment (من RFM), branch`
- **Dim_Store**: `store_key, store_name, address`
- **Dim_Supplier**, **Dim_SalesRep**

- [ ] T4.1 تصميم الـ schema (رسمة ER في الـ README أو mermaid)
- [ ] T4.2 بناء الـ dims والـ facts من الـ processed data
- [ ] T4.3 معالجة الأصناف اليدوية (بدون productId) → product_key = "MANUAL-<normalized name>"
- [ ] T4.4 SQL views جاهزة للـ API (sales_daily, sales_by_branch, ...)

**Deliverable:** `src/model.py` + جداول في `abosetta.db`

---

### Phase 5 — FastAPI Setup + KPI & BI Reporting API (صفحة 06)
KPIs: **Revenue, Orders, AOV, Gross Profit, Return Rate**, (Conversion مش متاحة في الداتا → نذكرها كـ gap).

- [ ] T5.1 هيكل الـ API: `src/api/main.py` + اتصال SQLite (`db.py`) + `GET /health`
- [ ] T5.2 `kpis.py`: دوال حساب الـ KPIs مع فلتر تاريخ/فرع
- [ ] T5.3 Endpoints (كلها بتقبل `start_date`, `end_date`, `branch_id` كـ query params):
  - `GET /kpis/summary` → revenue, orders, aov, gross_profit, return_rate
  - `GET /sales/trend?freq=day|week`
  - `GET /sales/by-branch`
  - `GET /sales/top-products?limit=10`
  - `GET /sales/top-reps`
- [ ] T5.4 Week-over-Week growth جوه `/kpis/summary`
- [ ] T5.5 Pydantic response models لكل endpoint (`schemas.py`)

**Deliverable:** `uvicorn src.api.main:app --reload` → كل الـ endpoints شغالة من `/docs`

---

### Phase 6 — Customer Segmentation & Behavior (صفحة 07)
- [ ] T6.1 حساب **RFM** لكل عميل (Recency, Frequency, Monetary)
- [ ] T6.2 تقسيم لـ segments بقواعد بسيطة (Champions / Loyal / Potential / At Risk / New) — وKMeans كتجربة إضافية لو حبينا
- [ ] T6.3 Top customers + repeat purchase rate + متوسط عدد المشتريات للعميل
- [ ] T6.4 Endpoints: `GET /customers/segments` (عدد ونسبة كل segment)، `GET /customers/top?limit=10`، `GET /customers/{customer_id}` (RFM + تاريخ الشراء)

**Deliverable:** `src/analytics/rfm.py` + `routers/customers.py`

---

### Phase 7 — Supplier & Importer Performance (صفحة 08)
- [ ] T7.1 Purchase trends (مشتريات بالأسبوع/المورد)
- [ ] T7.2 Vendor ranking (حجم المشتريات، عدد الفواتير، الرصيد المستحق من الـ ledger)
- [ ] T7.3 Lead time: **مش متاح مباشرة** — نستخدم الفرق بين `invoiceDate` و`createdAt` كـ proxy ونوضح القيد
- [ ] T7.4 Endpoints: `GET /suppliers/ranking`، `GET /suppliers/purchase-trend`، `GET /suppliers/{supplier_id}`

**Deliverable:** `src/analytics/suppliers.py` + `routers/suppliers.py`

---

### Phase 8 — Sales Forecasting & Demand Planning (صفحة 09)
الداتا ~6 أسابيع بس، فهنعمل حاجة بسيطة وصريحة:
- [ ] T8.1 Daily sales series + moving average (7 أيام)
- [ ] T8.2 Trend projection بسيط (Linear Regression على الأيام) لأسبوعين قدام
- [ ] T8.3 Seasonality: نمط أيام الأسبوع (أنهي يوم أعلى مبيعات)
- [ ] T8.4 Restock planning: لكل منتج = متوسط البيع اليومي × أيام التغطية مقارنة بالرصيد الحالي (`inventoryBalances`) → قايمة "محتاج يتطلب"
- [ ] T8.5 تقييم بسيط للموديل (MAE على آخر أسبوع)
- [ ] T8.6 Endpoints: `GET /forecast/sales?days=14`، `GET /forecast/weekday-pattern`، `GET /inventory/restock`

**Deliverable:** `src/analytics/forecast.py` + `routers/forecast.py`

---

### Phase 9 — AI Alerts, Recommendations & Next Steps (صفحة 10)
- [ ] T9.1 Anomaly detection: أيام مبيعات شاذة (z-score > 2)، فواتير خصمها كبير، أسعار بيع أقل من التكلفة
- [ ] T9.2 Smart alerts: منتجات قربت تخلص، عملاء At Risk، موردين رصيدهم كبير
- [ ] T9.3 Recommendations: 5–7 توصيات مكتوبة مبنية على الأرقام
- [ ] T9.4 Endpoints: `GET /alerts` (فلتر بـ `type`/`severity`)، `GET /recommendations`
- [ ] T9.5 `reports/month1_executive_summary.md` + Month 2 roadmap

**Deliverable:** `routers/alerts.py` + الريبورت النهائي

---

## 4. Testing Plan (pytest)

Tests صغيرة وعملية — على fixtures صغيرة مكتوبة باليد، مش على الـ JSON كله (ما عدا smoke test).

| File | بيختبر |
|---|---|
| `tests/test_extract.py` | الـ JSON بيتقري، كل الـ stores المطلوبة موجودة، عدد الصفوف > 0 |
| `tests/test_clean.py` | توحيد الأسماء العربي (`"أحمد  "` → `"احمد"`)، تنضيف التليفون، حذف duplicates، استبعاد cancelled |
| `tests/test_validation.py` | فاتورة `lineTotal` غلط بتتعلم كـ invalid، الإجمالي = subtotal − discount + shipping |
| `tests/test_model.py` | مفيش orphan keys في Fact_Sales، كل `date_key` موجود في Dim_Date، الـ PKs unique |
| `tests/test_kpis.py` | AOV = Revenue / Orders على داتا صغيرة معروفة النتيجة، الفلترة بالفرع |
| `tests/test_rfm.py` | عميل اشترى امبارح كتير → Champion، عميل مشتراش من زمان → At Risk |
| `tests/test_forecast.py` | الـ forecast بيرجع عدد الأيام المطلوب، قيم مش سالبة |
| `tests/test_pipeline.py` | smoke test: الـ pipeline كله يشتغل على الـ backup ويطلع `abosetta.db` فيه الجداول |
| `tests/test_api.py` | بـ FastAPI `TestClient`: كل endpoint بيرجع 200 وشكل الـ JSON مطابق للـ schema، فلتر `branch_id` غلط → 404، تاريخ غلط → 422، `/kpis/summary` أرقامه = نتيجة `kpis.py` |

**Reconciliation test مهم:** مجموع `sales_amount` في Fact_Sales = مجموع `total` للفواتير غير الملغية (± الشحن/الخصم).

تشغيل: `pytest -q`

---

## 5. ترتيب الشغل المقترح

| أسبوع | Phases |
|---|---|
| 1 | Phase 0, 1, 2 |
| 2 | Phase 3, 4 |
| 3 | Phase 5, 6 |
| 4 | Phase 7, 8, 9 + الريبورت النهائي |

كل Phase في branch لوحده → PR → merge على `main`.

---

## 6. Out of scope (عشان ما نكبرش المشروع)
- مفيش cloud / data lake / Airflow — الـ "automation" = سكريبت pipeline واحد.
- مفيش frontend — الـ API + Swagger UI كفاية (أي frontend أو Power BI ممكن يستهلك الـ API بعدين).
- مفيش authentication ولا Docker ولا deployment — الـ API بيشتغل local بس.
- مفيش deep learning — الـ "AI" هنا = قواعد إحصائية بسيطة + clustering.
