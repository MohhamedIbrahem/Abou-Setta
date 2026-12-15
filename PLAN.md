# AboSetta — Month 1 Final Tasks: Implementation Plan

> مشروع تدريبي: نشتغل على الـ JSON backup بتاع أبو ستة ونطلع المطلوب في الـ PDF (10 صفحات) بأبسط شكل.
> القاعدة: **Python + pandas + SQLite + FastAPI**، من غير over-engineering.
> الـ analytics كلها بتتعرض كـ REST API (JSON)، والـ Swagger UI (`/docs`) هو طريقة الاستعراض والتجربة.

---

## 1. فهم الداتا (من الـ backup)

الملف: `data/raw/abosetta_backup.json` → `stores` فيها **25** جدول (18 فيهم داتا، و7 فاضيين).
الجداول اللي هنشتغل عليها فعلًا:

| Store | Rows | هنستخدمه في |
|---|---|---|
| `invoices` (+ `items`, `payments` جواها) | 404 → **171 بيع بس** | المبيعات، KPIs، Forecast (لازم فلتر `accountPartyType`) |
| `customers` | 44 | Segmentation / RFM |
| `products` | 181 | المخزون بس — **مش بينفع كـ Dim_Product للمبيعات** (مفيش ربط بالفواتير) |
| `branches` | 3 | Dim_Store |
| `sales` (مندوبين) | 6 | ~~أداء المبيعات~~ **مش قابل للتحليل** (`salesId` فاضي في 399/404) |
| `suppliers` | 106 | Supplier performance |
| `supplierPurchases` | 72 | Purchase trends (+ 229 فاتورة `importer` جوه `invoices`) |
| `ledger` | 302 | أرصدة وتسويات العملاء/الموردين |
| `expenses` | 57 | المصروفات / الربح |
| `returns` | 1 | Return rate |
| `inventoryBalances` / `inventoryMovements` | 181 / 256 | Restock planning |

هنتجاهل: `audit`, `approvals`, `notifications`, `settings`, `users` والجداول الفاضية (`categories`, `partners`, `stockTransfers`, ...).

**نتائج جودة الداتا** (مقاسة فعليًا في Phase 1 — التفاصيل في `reports/data_audit.md`):

> ⚠️ **أهم حاجة: جدول `invoices` مش جدول مبيعات.** فيه 3 أنواع مستندات بيفرق بينها `accountPartyType`:
> - `customer` = **171** فاتورة → دي المبيعات الحقيقية.
> - `importer` = **229** فاتورة → **مشتريات** من مستوردين، و`customerId` فيها بيشاور على **supplier** مش customer.
> - `supplier` = **4** فواتير.
>
> جمع `total` لكل الفواتير غير الملغية = **1,463,000.43** بينما المبيعات الحقيقية = **266,482.00** على 171 فاتورة → **تضخيم 5.49 مرة**.
> أي حساب مبيعات لازم يفلتر `accountPartyType == "customer"` و `status != "cancelled"`.

- الفترة: الفواتير من **2026-10-02 لـ 2026-12-10** (~10 أسابيع) → الـ forecasting يفضل بسيط.
- `invoiceDate` بيختلف عن `createdAt` في **83** فاتورة → `invoiceDate` هو تاريخ البيع.
- **11** فاتورة `cancelled` لازم تتشال من المبيعات (الباقي كله `new`).
- **كل** الـ items (2010 من 2010 = **100%**) `manual: true` و`productId` فاضي → **مفيش ربط بين الفواتير والمنتجات خالص**.
- **كل** الـ items `costPrice = 0` → **الـ Gross Profit مش قابل للحساب** (راجع Phase 5).
- **كل** الـ 181 منتج `salePrice = 0` و `needsSetup = true`؛ `categories` فاضي → مفيش Category خالص.
- مطابقة اسم الصنف بالاسم المنظّم مع `products` بتغطي **12.7% بس** من سطور البيع (72/566، و11 منتج من 181).
- `segment` كله "عادي" (44/44) → الـ segmentation هنبنيها إحنا (RFM).
- `branchId` فاضي في **3** عملاء من 44.
- `branchId` فاضي في **27** فاتورة بيع من 171 (16%) بقيمة **105,895.00** = **39.7%** من الإيرادات (الرقم 106,000.00 هو الـ subtotal / الـ line grain) → تحليلات الفروع لازم تعرض خانة `Unassigned` بدل ما توحي بتغطية كاملة.
- `salesId` فاضي في **399** فاتورة من 404 → تحليل المندوبين مش ممكن.
- **مفيش duplicates خالص**: لا في العملاء ولا الموردين ولا المنتجات (بالاسم أو التليفون أو الـ SKU).
- **24** فاتورة `sum(items.lineTotal) != subtotal` — كلها فواتير `amountOnly = True` بـ `items` فاضية.
- `subtotal - discount + shippingCost == total` صحيحة في **404/404**.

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
- [x] T0.2 عمل virtual env وتسطيب المكتبات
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
- [x] T2.1 تحويل كل التواريخ لـ datetime واختيار `invoiceDate` كتاريخ البيع الرسمي
- [x] T2.2 **Document Classification (الأهم)**: تقسيم `invoices` بـ `accountPartyType` لـ 3 جداول منفصلة:
      `sales_invoices` (customer) و `importer_invoices` و `supplier_invoices`، واستبعاد الـ `cancelled`.
      الدالة `filter_sales_invoices` موجودة خلاص في `src/audit.py` → تنتقل لـ `clean.py`.
- [x] T2.3 **Standardized Names**: تنضيف الأسماء العربي (مسافات زيادة، أ/إ/آ → ا، ة/ه، ى/ي) للعملاء والمنتجات والموردين
      — الدوال `normalize_arabic` و `clean_phone` موجودة في `src/audit.py` → تنتقل لـ `clean.py`.
- [x] ~~T2.4 **Duplicates Removal**~~ — **التاسك دي مش محتاجة شغل**: الـ audit أثبت **صفر duplicates**
      في العملاء والموردين والمنتجات (بالاسم المنظّم، التليفون، والـ SKU). نسيب الـ check كـ guard في
      الـ tests بس، ومنكتبش منطق حذف.
- [x] T2.5 تنضيف أرقام التليفون (أرقام بس، 11 رقم، يبدأ بـ 01).
      ⚠️ ملاحظة: `clean_phone` الحالية بترجّع `""` لأي رقم غلط، فالأرقام الغلط بتختفي من فحص التكرار —
      لو عايزين نكشف عميلين بنفس الرقم الغلط لازم نحتفظ بالأرقام الأصلية جانب الأرقام المنضفة.
- [x] T2.6 **Validated Transactions**: `subtotal - discount + shippingCost == total` (صحيحة 404/404).
      أما `sum(items.lineTotal) == subtotal` فبتفشل في 24 فاتورة كلها `amountOnly = True` بـ `items` فاضية
      → القاعدة: **نطبّق الفحص ده بس على الفواتير اللي `amountOnly != True`**، والباقي نعلّمه `amount_only`
      ونعتمد على `subtotal` مباشرة.
- [x] T2.7 Flatten لـ `invoice.items` → جدول `invoice_items` و`invoice.payments` → `payments`
- [x] T2.8 Data Quality score (% صفوف سليمة) قبل وبعد

**Deliverable:** `src/clean.py` + `data/processed/*.csv` + قسم "Before/After" في الريبورت

---

### Phase 3 — ETL Pipeline & Automation (صفحة 04)
- [x] T3.1 `extract.py`: قراءة الـ JSON وإرجاع dict من DataFrames
- [x] T3.2 `transform`: استدعاء قواعد Phase 2
- [x] T3.3 `load`: حفظ في SQLite (`data/processed/abosetta.db`) + CSV
- [x] T3.4 `pipeline.py`: أمر واحد `python -m src.pipeline` يعمل كله، مع logging لعدد الصفوف في كل خطوة
- [x] T3.5 (اختياري) تشغيل الـ pipeline على أي backup جديد بإسم مختلف (argument)

**Deliverable:** pipeline شغال end-to-end في < دقيقة

---

### Phase 4 — Unified Data Model & Warehouse (صفحة 05)
Star schema بسيط في SQLite:

> ⚠️ الـ schema اتعدّل بعد الـ audit: الأعمدة اللي مفيش لها داتا اتشالت بدل ما نسيبها فاضية.

- **Fact_Sales** (grain = سطر في فاتورة بيع، من `sales_invoices` بس): `sales_key, date_key, product_key, customer_key, store_key, quantity, unit_price, sales_amount`
  - ❌ `cost_amount` **اتشال** — كل الـ items `costPrice = 0`، مفيش تكلفة على مستوى السطر.
  - ❌ `salesrep_key` **اتشال** — `salesId` فاضي في 399/404.
- **Fact_Purchases** (grain = سطر في فاتورة مشتريات): `date_key, product_key, supplier_key, quantity, unit_cost, amount`
  - **مصدرين**: `supplierPurchases` (72) **+** فواتير `importer` جوه `invoices` (229). لازم الاتنين.
- **Dim_Date**: `date_key, date, day, week, month, quarter, year, weekday`
- **Dim_Product**: `product_key, product_name, source (`catalog` أو `manual`), sku, cost_price, sale_price`
  - ❌ `category` **اتشال** — `categories` فاضي ومفيش عمود category في `products`.
  - الـ dimension بتتبني من **أسماء الأصناف في الفواتير** (152 اسم مختلف)، مش من `products`.
    اللي بيطابق اسم منتج (12.7% من السطور) يأخذ `sku`/`cost_price` من الكتالوج، والباقي `NULL`.
- **Dim_Customer**: `customer_key, customer_name, phone, segment (من RFM), branch`
- **Dim_Store**: `store_key, store_name, address`
- **Dim_Supplier** · ~~**Dim_SalesRep**~~ (اتشالت — مفيش داتا)

- [x] T4.1 تصميم الـ schema (رسمة ER في الـ README أو mermaid)
- [x] T4.2 بناء الـ dims والـ facts من الـ processed data
- [x] T4.3 **كل** الأصناف يدوية → `product_key = "MANUAL-<normalized name>"` لكل السطور،
      مع عمود `source` يوضّح إذا الاسم طابق الكتالوج ولا لأ
- [x] T4.4 SQL views جاهزة للـ API (sales_daily, sales_by_branch, ...)
- [x] T4.5 **Reconciliation test**: مجموع `Fact_Sales.sales_amount` = مجموع `total` للـ 171 فاتورة بيع
      (± الخصم 4,074) = **266,482.00**. أي رقم قريب من 1,463,000 معناه إن الفلتر غلط.

**Deliverable:** `src/model.py` + جداول في `abosetta.db`

---

### Phase 5 — FastAPI Setup + KPI & BI Reporting API (صفحة 06)
KPIs: **Revenue, Orders, AOV, Return Rate, Net After Expenses**.

> ⚠️ تعديل بعد الـ audit:
> - ❌ **Gross Profit مش قابل للحساب** — مفيش COGS خالص (كل `items.costPrice = 0`، ومفيش ربط
>   بالمنتجات يجيب التكلفة). بدالها نحسب **`net_after_expenses` = Revenue − Expenses**
>   (266,482 − 90,445 = **176,037**) ونسمّيها باسمها الصح، ومنقولهاش gross profit.
> - ⚠️ **Return Rate** = 1,100 / 266,482 = **0.41%** بس مبنية على **صف واحد** في `returns` →
>   نعرضها مع تحذير إن العدد مش كافي لأي استنتاج.
> - ❌ **Conversion Rate** مش متاحة (مفيش داتا زيارات) → gap.
> - ⚠️ **Expenses** مالهاش تاريخ بيزنس، `createdAt` بس → الفلترة بالتاريخ عليها تقريبية.

- [x] T5.1 هيكل الـ API: `src/api/main.py` + اتصال SQLite (`db.py`) + `GET /health`
- [x] T5.2 `kpis.py`: دوال حساب الـ KPIs مع فلتر تاريخ/فرع
- [x] T5.3 Endpoints (كلها بتقبل `start_date`, `end_date`, `branch_id` كـ query params):
  - `GET /kpis/summary` → revenue, orders, aov, return_rate, net_after_expenses
  - `GET /sales/trend?freq=day|week`
  - `GET /sales/by-branch`
    > ⚠️ لازم يعرض خانة `Unassigned` (27 فاتورة / 105,895.00 = 39.7% من المبيعات) وميوحيش بتغطية كاملة للفروع.
  - `GET /sales/top-products?limit=10` — بالاسم المنظّم (`MANUAL-*`)، مع عمود يوضّح
    إذا الاسم مطابق للكتالوج؛ الـ response يحتوي تحذير إن التغطية بالكتالوج 12.7% بس
  - ~~`GET /sales/top-reps`~~ ❌ **اتشال** — `salesId` فاضي في 399/404، الـ endpoint هترجع
    داتا من 5 فواتير بس. بدالها نذكرها كـ gap في `/kpis/summary`.
- [x] T5.4 Week-over-Week growth جوه `/kpis/summary`
- [x] T5.5 Pydantic response models لكل endpoint (`schemas.py`)

**Deliverable:** `uvicorn src.api.main:app --reload` → كل الـ endpoints شغالة من `/docs`

---

### Phase 6 — Customer Segmentation & Behavior (صفحة 07)
- [x] T6.1 حساب **RFM** لكل عميل (Recency, Frequency, Monetary)
- [x] T6.2 تقسيم لـ segments بقواعد بسيطة (Champions / Loyal / Potential / At Risk / New) — وKMeans كتجربة إضافية لو حبينا
- [x] T6.3 Top customers + repeat purchase rate + متوسط عدد المشتريات للعميل
- [x] T6.4 Endpoints: `GET /customers/segments` (عدد ونسبة كل segment)، `GET /customers/top?limit=10`، `GET /customers/{customer_id}` (RFM + تاريخ الشراء)

**Deliverable:** `src/analytics/rfm.py` + `routers/customers.py`

---

### Phase 7 — Supplier & Importer Performance (صفحة 08)
- [x] T7.1 Purchase trends (مشتريات بالأسبوع/المورد)
- [x] T7.2 Vendor ranking (حجم المشتريات، عدد الفواتير، الرصيد المستحق من الـ ledger)
- [x] T7.3 Lead time: **مش متاح مباشرة** — نستخدم الفرق بين `invoiceDate` و`createdAt` كـ proxy ونوضح القيد
- [x] T7.4 Endpoints: `GET /suppliers/ranking`، `GET /suppliers/purchase-trend`، `GET /suppliers/{supplier_id}`

**Deliverable:** `src/analytics/suppliers.py` + `routers/suppliers.py`

---

### Phase 8 — Sales Forecasting & Demand Planning (صفحة 09)
الداتا ~10 أسابيع (171 فاتورة بيع بس)، فهنعمل حاجة بسيطة وصريحة:
- [x] T8.1 Daily sales series + moving average (7 أيام) — على الـ 171 فاتورة بيع بس
- [x] T8.2 Trend projection بسيط (Linear Regression على الأيام) لأسبوعين قدام
- [x] T8.3 Seasonality: نمط أيام الأسبوع (أنهي يوم أعلى مبيعات)
- [x] T8.4 Restock planning: لكل منتج = متوسط البيع اليومي × أيام التغطية مقارنة بالرصيد الحالي (`inventoryBalances`) → قايمة "محتاج يتطلب"
      > ⚠️ قيد مهم: `inventoryBalances` مفتاحها `productId`، لكن سطور البيع مفيهاش `productId` خالص.
      > فالـ restock مش هيغطي غير المنتجات اللي اسمها طابق الكتالوج (**11 منتج من 181**). لازم
      > الـ endpoint يوضّح التغطية دي صريح، وميدّيش انطباع إنه بيغطي الكتالوج كله.
- [x] T8.5 تقييم بسيط للموديل (MAE على آخر أسبوع)
- [x] T8.6 Endpoints: `GET /forecast/sales?days=14`، `GET /forecast/weekday-pattern`، `GET /inventory/restock`

**Deliverable:** `src/analytics/forecast.py` + `routers/forecast.py`

---

### Phase 9 — AI Alerts, Recommendations & Next Steps (صفحة 10)
- [x] T9.1 Anomaly detection: أيام مبيعات شاذة (z-score > 2)، فواتير خصمها كبير، أسعار بيع أقل من التكلفة
- [x] T9.2 Smart alerts: منتجات قربت تخلص، عملاء At Risk، موردين رصيدهم كبير
- [x] T9.3 Recommendations: 5–7 توصيات مكتوبة مبنية على الأرقام
- [x] T9.4 Endpoints: `GET /alerts` (فلتر بـ `type`/`severity`)، `GET /recommendations`
- [x] T9.5 `reports/month1_executive_summary.md` + Month 2 roadmap

**Deliverable:** `routers/alerts.py` + الريبورت النهائي

---

### Phase 10 — Dashboard UI (إضافة بعد Month 1)
- [x] T10.1 Dashboard static (HTML + CSS + JS من غير build step ولا مكتبات) في `ui/`، الـ FastAPI بيقدمه على `/ui/` و`/` بيحول عليه
- [x] T10.2 خمس صفحات: Sales (فلتر تاريخ/فرع + KPIs + calendar للمبيعات اليومية)، Customers، Suppliers، Forecast، Alerts
- [x] T10.3 الـ charts معمولة SVG باليد، ألوانها متراجعة بالـ validator (light + dark)، وكل chart ليه "Show as table"
- [x] T10.4 تفاصيل العميل/المورد في dialog، والأسماء العربي بـ `dir="auto"`
- [x] T10.5 `tests/test_ui.py`: الصفحة والـ assets بيرجعوا 200، ومش ظاهرين في الـ OpenAPI schema

**Deliverable:** `ui/` + `tests/test_ui.py`

---

### Phase 11 — AI Business Intelligence Assistant (Gemini)
القاعدة الأساسية: الأرقام كلها من الكود الإحصائي الموجود، و Gemini بيفهم السؤال ويشرح النتايج بس — مش بيطلع أرقام من عنده.
- [x] T11.1 إعدادات Gemini: `.env` (git-ignored) و `.env.example` — `GEMINI_API_KEY` و `GEMINI_MODEL=gemini-3.1-flash-lite`
- [x] T11.2 `src/ai/insights.py`: insights استباقية من غير LLM — مقارنة الأسبوع والشهر (like-for-like)، اتجاه الطلب على الأصناف، المخزون الزيادة/الناقص، سلوك العملاء (مين متأخر، مين بيزود)، الشذوذ، الخصومات، والـ gaps. كل insight فيه: اللي اتلاقى، ليه مهم، الدليل، الإجراء، الأولوية، الثقة، ونوعه (fact / forecast / gap)
- [x] T11.3 `src/ai/tools.py`: ‏23 أداة read-only فوق الـ analytics الموجودة (مفيش أي أداة بتكتب) + الجداول والـ charts بتتبني من ناتج الأدوات
- [x] T11.4 `src/ai/assistant.py`: الـ chat بـ function calling، بيحافظ على سياق المحادثة، بيرد بنفس لغة السؤال (عربي/إنجليزي)، وبيقول صراحة لما الداتا مش كفاية
- [x] T11.5 Endpoints: `GET /ai/status`، `GET /ai/insights`، `POST /ai/insights/summary`، `POST /ai/chat`
- [x] T11.6 التوصيات الموجودة اتزود عليها `detected` و `why_it_matters` (من غير ما نعمل نظام توصيات جديد)
- [x] T11.7 UI: صفحة Assistant (محادثة + أسئلة مقترحة + insights + ملخص AI) بنفس الـ design
- [x] T11.8 `tests/test_ai.py`: الـ insights والأدوات والـ chat بـ fake client (من غير network ولا key)

**Deliverable:** `src/ai/` + `routers/ai.py` + صفحة Assistant + `tests/test_ai.py`

---

## 4. Testing Plan (pytest)

Tests صغيرة وعملية — على fixtures صغيرة مكتوبة باليد، مش على الـ JSON كله (ما عدا smoke test).

| File | بيختبر |
|---|---|
| `tests/test_extract.py` | الـ JSON بيتقري، كل الـ stores المطلوبة موجودة، عدد الصفوف > 0 |
| `tests/test_clean.py` | توحيد الأسماء العربي (`"أحمد  "` → `"احمد"`)، تنضيف التليفون، تقسيم `accountPartyType` لـ 3 جداول، استبعاد cancelled، و guard إن مفيش duplicates |
| `tests/test_validation.py` | فاتورة `lineTotal` غلط بتتعلم كـ invalid، الإجمالي = subtotal − discount + shippingCost، وفواتير `amountOnly` مستثناة من فحص الـ lineTotal |
| `tests/test_model.py` | مفيش orphan keys في Fact_Sales، كل `date_key` موجود في Dim_Date، الـ PKs unique |
| `tests/test_kpis.py` | AOV = Revenue / Orders على داتا صغيرة معروفة النتيجة، الفلترة بالفرع، وإن فواتير `importer` مستبعدة من الـ Revenue |
| `tests/test_rfm.py` | عميل اشترى امبارح كتير → Champion، عميل مشتراش من زمان → At Risk |
| `tests/test_forecast.py` | الـ forecast بيرجع عدد الأيام المطلوب، قيم مش سالبة |
| `tests/test_pipeline.py` | smoke test: الـ pipeline كله يشتغل على الـ backup ويطلع `abosetta.db` فيه الجداول |
| `tests/test_api.py` | بـ FastAPI `TestClient`: كل endpoint بيرجع 200 وشكل الـ JSON مطابق للـ schema، فلتر `branch_id` غلط → 404، تاريخ غلط → 422، `/kpis/summary` أرقامه = نتيجة `kpis.py` |

**Reconciliation test مهم:** مجموع `sales_amount` في Fact_Sales = مجموع `total` للفواتير اللي
`accountPartyType == "customer"` و `status != "cancelled"` (± الخصم) = **266,482.00** على **171** فاتورة.

> ⚠️ الصيغة القديمة ("كل الفواتير غير الملغية") كانت **غلط** — دي بتطلع 1,463,000.43 لأنها بتضم
> 229 فاتورة مشتريات `importer`. لازم التست يتأكد إن الرقم **مش** 1,463,000.43.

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
- الـ frontend = dashboard static واحد بس (Phase 10) — مفيش React ولا Streamlit ولا build tooling.
- مفيش authentication ولا Docker ولا deployment — الـ API بيشتغل local بس.
- مفيش deep learning — الـ "AI" هنا = قواعد إحصائية بسيطة + clustering.
