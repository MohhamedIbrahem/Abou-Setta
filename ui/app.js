/* AboSetta sales desk: a plain-JS client for the FastAPI analytics endpoints. No build step. */
"use strict";

const $ = (sel, root = document) => root.querySelector(sel);
const NUM = new Intl.NumberFormat("en-US", { maximumFractionDigits: 0 });
const DEC = new Intl.NumberFormat("en-US", { maximumFractionDigits: 2 });
const fmt = (v) => (v == null ? "\u2013" : NUM.format(v));
const fmt2 = (v) => (v == null ? "\u2013" : DEC.format(v));
const pct = (v, d = 1) => (v == null ? "\u2013" : `${Number(v).toFixed(d)}%`);
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const day = (iso) => { const [, m, d] = String(iso).slice(0, 10).split("-").map(Number); return `${d} ${MONTHS[m - 1]}`; };
const dayYear = (iso) => `${day(iso)} ${iso.slice(0, 4)}`;
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

/* ------------------------------------------------------------------ API */

class ApiError extends Error {
  constructor(status, detail) { super(detail); this.status = status; }
}

const KEY_STORE = "abou-setta-api-key";

async function api(path, params = {}, payload, retried = false) {
  const q = new URLSearchParams(Object.entries(params).filter(([, v]) => v !== "" && v != null));
  const url = q.toString() ? `${path}?${q}` : path;
  const headers = {};
  const key = localStorage.getItem(KEY_STORE);
  if (key) headers["X-API-Key"] = key;
  if (payload !== undefined) headers["Content-Type"] = "application/json";
  let res;
  try {
    res = await fetch(url, payload === undefined ? { headers }
      : { method: "POST", headers, body: JSON.stringify(payload) });
  } catch {
    throw new ApiError(0, "The API is not reachable. Start it with: uvicorn src.api.main:app --reload, then reload this page.");
  }
  if (res.status === 401 && !retried) {
    // The server was started with ABOSETTA_API_KEY: ask for it once and keep it in this browser.
    const entered = prompt("This dashboard is protected. Enter the API key:");
    if (entered) { localStorage.setItem(KEY_STORE, entered.trim()); return api(path, params, payload, true); }
  }
  const body = await res.json().catch(() => ({}));
  if (!res.ok) {
    const d = body.detail;
    throw new ApiError(res.status, Array.isArray(d) ? d.map((e) => e.msg).join("; ") : d || `Request failed (${res.status})`);
  }
  return body;
}

function showBanner(html) {
  const b = $("#banner");
  b.innerHTML = html;
  b.hidden = false;
}

/* ------------------------------------------------------------------ tooltip */

const tip = $("#tooltip");
function showTip(evt, html) {
  tip.innerHTML = html;
  tip.hidden = false;
  const pad = 14, r = tip.getBoundingClientRect();
  let x = evt.clientX + pad, y = evt.clientY + pad;
  if (x + r.width > innerWidth - 8) x = evt.clientX - r.width - pad;
  if (y + r.height > innerHeight - 8) y = evt.clientY - r.height - pad;
  tip.style.left = `${x}px`;
  tip.style.top = `${y}px`;
}
const hideTip = () => { tip.hidden = true; };

/* ------------------------------------------------------------------ tables */

/**
 * cols: [{ key, label, num?, ar?, fmt?(value,row) }]. onRow(row) makes rows clickable (Enter/Space too).
 */
function table(el, cols, rows, opts = {}) {
  const { onRow, empty = "Nothing to show." } = opts;
  el._rows = rows;  // kept so a header click can re-sort the same rows
  if (!rows.length) { el.innerHTML = `<p class="empty-state">${esc(empty)}</p>`; return; }
  const st = el._sort;
  if (st && cols[st.col]) {
    const c = cols[st.col];
    const val = (r) => (c.sort ? c.sort(r[c.key], r) : r[c.key]);
    rows = [...rows].sort((a, b) => {
      const x = val(a), y = val(b);
      if (x == null && y == null) return 0;
      if (x == null) return 1;
      if (y == null) return -1;
      const d = typeof x === "number" && typeof y === "number" ? x - y : String(x).localeCompare(String(y), "ar");
      return st.dir * d;
    });
  }
  const head = cols.map((c, i) => {
    const sorted = st && st.col === i ? (st.dir > 0 ? "ascending" : "descending") : "none";
    const arrow = sorted === "ascending" ? " \u25b2" : sorted === "descending" ? " \u25bc" : "";
    return `<th scope="col" class="${c.num ? "num" : ""}" aria-sort="${sorted}"><button type="button" class="th-sort" data-col="${i}">${esc(c.label)}<span aria-hidden="true">${arrow}</span></button></th>`;
  }).join("");
  const body = rows.map((r, i) => {
    const cells = cols.map((c) => {
      const raw = r[c.key];
      const val = c.fmt ? c.fmt(raw, r) : esc(raw ?? "\u2013");
      return `<td class="${c.num ? "num" : ""}"${c.ar ? ' dir="auto" lang="ar"' : ""}>${val}</td>`;
    }).join("");
    return onRow ? `<tr class="clickable" tabindex="0" data-i="${i}">${cells}</tr>` : `<tr>${cells}</tr>`;
  }).join("");
  el.innerHTML = `<table><thead><tr>${head}</tr></thead><tbody>${body}</tbody></table>`;
  el.querySelectorAll(".th-sort").forEach((b) => b.addEventListener("click", () => {
    const col = Number(b.dataset.col);
    const c = cols[col];
    // Numbers start largest-first, text starts A-Z; a second click reverses.
    const first = c.num ? -1 : 1;
    el._sort = el._sort && el._sort.col === col ? { col, dir: -el._sort.dir } : { col, dir: first };
    table(el, cols, el._rows, opts);
  }));
  if (onRow) {
    el.querySelectorAll("tr.clickable").forEach((tr) => {
      const go = () => onRow(rows[Number(tr.dataset.i)]);
      tr.addEventListener("click", go);
      tr.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); go(); } });
    });
  }
}

/** A collapsed table view under a chart, so no value depends on colour or hover alone. */
function dataTable(el, cols, rows) {
  const d = document.createElement("details");
  d.className = "data";
  d.innerHTML = "<summary>Show as table</summary><div class=\"table-wrap\"></div>";
  el.after(d);
  table(d.querySelector(".table-wrap"), cols, rows);
  return d;
}

/* ------------------------------------------------------------------ charts (SVG, hand-built) */

const SVGNS = "http://www.w3.org/2000/svg";
function s(tag, attrs = {}, parent) {
  const n = document.createElementNS(SVGNS, tag);
  for (const [k, v] of Object.entries(attrs)) {
    // CSS variables only work through style, and painting with them makes charts follow the theme live.
    if ((k === "fill" || k === "stroke") && String(v).startsWith("var(")) n.style[k] = v;
    else n.setAttribute(k, v);
  }
  if (parent) parent.appendChild(n);
  return n;
}

function niceTicks(max, count = 4) {
  if (!(max > 0)) return { max: 1, ticks: [0, 1] };
  const raw = max / count, mag = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((st) => st >= raw);
  const top = Math.ceil(max / step) * step;
  const ticks = [];
  for (let t = 0; t <= top + 1e-9; t += step) ticks.push(t);
  return { max: top, ticks };
}
const compact = (v) => (v >= 1000 ? `${DEC.format(v / 1000)}k` : NUM.format(v));

/** Bar with a 4px rounded data-end, square at the baseline. */
function barPath(x, y, w, h, r = 4) {
  if (h <= 0) return "";
  r = Math.min(r, w / 2, h);
  return `M${x},${y + h}V${y + r}Q${x},${y} ${x + r},${y}H${x + w - r}Q${x + w},${y} ${x + w},${y + r}V${y + h}Z`;
}

const charts = new Set();
let resizeTimer;
addEventListener("resize", () => {
  clearTimeout(resizeTimer);
  resizeTimer = setTimeout(() => charts.forEach((el) => el._draw()), 120);
});
function mount(el, draw) {
  el._draw = () => { if (el.offsetParent !== null) { el.innerHTML = ""; draw(el.clientWidth || 600); } };
  charts.add(el);
  el._draw();
}

function frame(el, w, h, m) {
  const svg = s("svg", { viewBox: `0 0 ${w} ${h}`, height: h, role: "img" }, el);
  return { svg, iw: w - m.l - m.r, ih: h - m.t - m.b, g: s("g", { transform: `translate(${m.l},${m.t})` }, svg) };
}

function yAxis(g, ticks, y, iw) {
  const ax = s("g", { class: "axis" }, g);
  for (const t of ticks) {
    if (t > 0) s("line", { class: "gridline", x1: 0, x2: iw, y1: y(t), y2: y(t) }, ax);
    const tx = s("text", { x: -8, y: y(t) + 4, "text-anchor": "end" }, ax);
    tx.textContent = compact(t);
  }
}

/**
 * Vertical bars, optionally stacked. series: [{ key, label, color }]. Bars touch the baseline;
 * stacked segments get a 2px surface gap; only the top segment gets the rounded end.
 */
function barChart(el, rows, { label, series, height = 240, tipHtml, ariaLabel }) {
  mount(el, (w) => {
    const m = { t: 10, r: 4, b: 28, l: 44 };
    const { svg, g, iw, ih } = frame(el, w, height, m);
    svg.setAttribute("aria-label", ariaLabel);
    const totals = rows.map((r) => series.reduce((a, sr) => a + (r[sr.key] || 0), 0));
    const { max, ticks } = niceTicks(Math.max(...totals));
    const y = (v) => ih - (v / max) * ih;
    yAxis(g, ticks, y, iw);
    const band = iw / rows.length, bw = Math.max(2, Math.min(36, band * 0.68));
    const every = Math.ceil(rows.length / Math.max(1, Math.floor(iw / 64)));
    rows.forEach((r, i) => {
      const x = i * band + (band - bw) / 2;
      let base = 0;
      const visible = series.filter((sr) => (r[sr.key] || 0) > 0);
      visible.forEach((sr, k) => {
        const v = r[sr.key];
        const top = k === visible.length - 1;
        const y0 = y(base), y1 = y(base + v);
        const gap = k > 0 ? 2 : 0;
        const hgt = Math.max(0, y0 - y1 - gap);
        s("path", { d: top ? barPath(x, y1, bw, hgt) : `M${x},${y1}h${bw}v${hgt}h${-bw}Z`, fill: sr.color }, g);
        base += v;
      });
      if (i % every === 0) {
        const t = s("text", { x: x + bw / 2, y: ih + 18, "text-anchor": "middle" }, g);
        t.textContent = label(r);
      }
      const hit = s("rect", { class: "hit", x: i * band, y: 0, width: band, height: ih }, g);
      hit.addEventListener("pointermove", (e) => showTip(e, tipHtml(r)));
      hit.addEventListener("pointerleave", hideTip);
    });
    s("line", { class: "baseline", x1: 0, x2: iw, y1: ih, y2: ih }, g);
  });
}

/** Horizontal bars as HTML rows: name, bar, value (direct labels, no hover needed). */
function hbars(el, rows, { name, value, fmtValue, extra, ar = false, mutedIf }) {
  const max = Math.max(...rows.map(value), 1);
  el.innerHTML = `<div class="hbars">${rows.map((r) => `
    <div class="hbar">
      <span${ar ? ' dir="auto" lang="ar"' : ""}>${esc(name(r))}</span>
      <span class="track"><span class="fill${mutedIf && mutedIf(r) ? " muted-fill" : ""}" style="width:${(value(r) / max) * 100}%"></span></span>
      <span class="val">${fmtValue(r)}${extra ? `<small>${extra(r)}</small>` : ""}</span>
    </div>`).join("")}</div>`;
}

function legend(el, items) {
  const d = document.createElement("div");
  d.className = "legend";
  d.innerHTML = items.map((it) => `<span><i class="${it.kind || ""}" style="background:${it.color}"></i>${esc(it.label)}</span>`).join("");
  el.before(d);
}

/* ------------------------------------------------------------------ router */

const VIEWS = ["sales", "assistant", "customers", "suppliers", "forecast", "alerts"];
const loaded = new Set();
const loaders = {};

function setProgress(state) {
  const bar = $("#page-progress");
  if (!bar) return;
  bar.className = `page-progress ${state}`;
  if (state === "done") setTimeout(() => { bar.className = "page-progress"; }, 350);
}

function route() {
  const name = VIEWS.includes(location.hash.slice(1)) ? location.hash.slice(1) : "sales";
  document.body.dataset.view = name;
  for (const v of VIEWS) $(`#view-${v}`).hidden = v !== name;
  document.querySelectorAll("nav a").forEach((a) => {
    if (a.getAttribute("href") === `#${name}`) a.setAttribute("aria-current", "page");
    else a.removeAttribute("aria-current");
  });
  document.title = `${name[0].toUpperCase()}${name.slice(1)} \u00b7 Abou Setta`;
  window.scrollTo({ top: 0, behavior: "smooth" });
  if (!loaded.has(name)) {
    loaded.add(name);
    setProgress("loading");
    loaders[name]()
      .then(() => setProgress("done"))
      .catch((err) => { setProgress("done"); loaded.delete(name); fail(err); });
  } else {
    // Charts drawn while hidden have no width; redraw now that the view is visible.
    document.querySelectorAll(`#view-${name} .chart`).forEach((c) => c._draw && c._draw());
  }
}

function fail(err) {
  showBanner(`<b>Could not load data.</b> ${esc(err.message)}`);
  console.error(err);
}

/* ------------------------------------------------------------------ Sales */

const filters = $("#filters");
const filterValues = () => Object.fromEntries(new FormData(filters));

const DATA_RANGE = { first: null, last: null };

/** Remember the sales date range and show the last data date in the header pill. */
function setDataRange(fc) {
  DATA_RANGE.first = fc.history_start;
  DATA_RANGE.last = fc.history_end;
  const badge = $(".data-badge");
  if (badge && fc.history_end) badge.lastChild.textContent = `Data to ${dayYear(fc.history_end)}`;
}

async function initSales() {
  const [branches, fc] = await Promise.all([api("/sales/by-branch"), api("/forecast/sales", { days: 1 })]);
  const sel = filters.elements.branch_id;
  for (const b of branches.branches) sel.add(new Option(b.branch_name, b.branch_id));
  renderCalendar(fc.history);
  setDataRange(fc);
  filters.addEventListener("change", () => loadSales());
  filters.addEventListener("reset", () => setTimeout(() => loadSales(), 0));
  await loadSales();
}

async function loadSales() {
  const p = filterValues();
  const err = $("#filter-error");
  err.textContent = "";
  if (p.start_date && p.end_date && p.start_date > p.end_date) {
    err.textContent = "The From date is after the To date. Pick a From date on or before the To date.";
    return;
  }
  let summary, trend, byBranch, top;
  try {
    [summary, trend, byBranch, top] = await Promise.all([
      api("/kpis/summary", p),
      api("/sales/trend", { ...p, freq: "week" }),
      api("/sales/by-branch", p),
      api("/sales/top-products", { ...p, limit: 15 }),
    ]);
  } catch (e) {
    if (e.status === 404 || e.status === 422) { err.textContent = e.message; return; }
    throw e;
  }

  if ((p.end_date && DATA_RANGE.first && p.end_date < DATA_RANGE.first) ||
      (p.start_date && DATA_RANGE.last && p.start_date > DATA_RANGE.last)) {
    err.textContent = `There is no sales data in this range. The data runs from ${dayYear(DATA_RANGE.first)} to ${dayYear(DATA_RANGE.last)}.`;
  }
  const range = p.start_date || p.end_date
    ? `${p.start_date ? dayYear(p.start_date) : "the first sale"} to ${p.end_date ? dayYear(p.end_date) : "the last sale"}`
    : "2 Oct to 10 Dec 2026";
  const branchName = p.branch_id ? filters.elements.branch_id.selectedOptions[0].text : null;
  $("#hero-revenue").textContent = fmt(summary.revenue);
  $("#hero-text").textContent =
    `in sales from ${fmt(summary.orders)} customer invoices, ${range}${branchName ? `, ${branchName}` : ""}. ` +
    "Purchase invoices and cancelled invoices are not counted.";

  const kpi = (label, value, sub, na = false) =>
    `<div><dt>${esc(label)}</dt><dd class="${na ? "na" : ""}">${value}${sub ? `<span class="sub">${esc(sub)}</span>` : ""}</dd></div>`;
  $("#kpis").innerHTML = [
    kpi("Average invoice", `${fmt(summary.aov)}<span class="unit">EGP</span>`),
    kpi("Revenue minus expenses", `${fmt(summary.net_after_expenses)}<span class="unit">EGP</span>`, p.branch_id || p.start_date || p.end_date ? "Expenses are not split by branch or date" : null),
    kpi("Week-over-week growth", summary.wow_growth == null ? "\u2013" : `${summary.wow_growth > 0 ? "+" : ""}${pct(summary.wow_growth)}`, "Last 7 days vs the 7 days before"),
    kpi("Customer returns", pct(summary.return_rate), "No customer returns recorded"),
    kpi("Gross profit", "Not in the data", "Invoice lines carry no cost", true),
  ].join("");
  $("#kpi-caveats").innerHTML = summary.data_caveats.map((c) => `<li>${esc(c)}</li>`).join("");

  const weekly = $("#chart-weekly");
  weekly.nextElementSibling?.matches("details.data") && weekly.nextElementSibling.remove();
  const s1 = "var(--s1)";
  barChart(weekly, trend.points, {
    label: (r) => r.period.replace(/^\d{4}-/, ""),
    series: [{ key: "revenue", label: "Revenue", color: s1 }],
    ariaLabel: `Weekly revenue, ${trend.points.length} weeks`,
    tipHtml: (r) => `<b>Week ${esc(r.period)}</b><br>Revenue ${fmt(r.revenue)}<br>${fmt(r.orders)} invoices, average ${fmt(r.aov)}`,
  });
  dataTable(weekly, [
    { key: "period", label: "Week" }, { key: "orders", label: "Invoices", num: true, fmt },
    { key: "revenue", label: "Revenue", num: true, fmt }, { key: "aov", label: "Average", num: true, fmt },
  ], trend.points);

  hbars($("#chart-branch"), byBranch.branches, {
    name: (r) => r.branch_name, value: (r) => r.revenue, fmtValue: (r) => fmt(r.revenue),
    extra: (r) => pct(r.revenue_share_pct), mutedIf: (r) => r.is_unassigned, ar: true,
  });
  $("#branch-note").textContent = byBranch.unassigned_orders
    ? `${byBranch.unassigned_orders} invoices have no branch recorded; they are shown in grey as Unassigned.`
    : "";

  $("#products-note").textContent =
    `Invoice lines are typed by hand, so items are grouped by name. Only ${pct(top.catalog_coverage_pct)} of lines match the product catalog.`;
  table($("#table-products"), [
    { key: "product_name", label: "Item", ar: true },
    { key: "catalog_match", label: "In catalog", fmt: (v) => (v ? "Yes" : "No") },
    { key: "line_count", label: "Lines", num: true, fmt },
    { key: "total_quantity", label: "Quantity", num: true, fmt: fmt2 },
    { key: "gross_sales", label: "Sales", num: true, fmt },
  ], top.products, { empty: "No item lines in this selection." });
}

/** Calendar heat grid: weeks as columns (Saturday first), one teal ramp, zero days neutral. */
function renderCalendar(history) {
  const el = $("#calendar");
  const order = ["Saturday", "Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday"];
  const active = history.map((d) => d.revenue).filter((v) => v > 0).sort((a, b) => a - b);
  const q = (p) => active[Math.min(active.length - 1, Math.floor(p * active.length))];
  const cuts = [q(0.2), q(0.4), q(0.6), q(0.8)];
  const bin = (v) => (v <= 0 ? 0 : 1 + cuts.filter((c) => v > c).length);

  const lead = order.indexOf(history[0].weekday);
  const cells = [...Array(lead).fill(null), ...history];
  while (cells.length % 7) cells.push(null);

  let html = `<span></span>${order.map((d, i) => `<span class="cal-day">${i % 2 === 0 ? d.slice(0, 3) : ""}</span>`).join("")}`;
  let lastMonth = -1, idx = 0;
  for (let w = 0; w < cells.length / 7; w++) {
    const week = cells.slice(w * 7, w * 7 + 7);
    const firstReal = week.find(Boolean);
    const m = firstReal ? Number(firstReal.date.slice(5, 7)) - 1 : -1;
    html += `<span class="cal-month">${m !== lastMonth && m >= 0 ? MONTHS[m] : ""}</span>`;
    if (m >= 0) lastMonth = m;
    for (const c of week) {
      html += c
        ? `<span class="cal-cell" data-bin="${bin(c.revenue)}" data-date="${c.date}" style="--i:${idx++}"></span>`
        : `<span class="cal-cell out"></span>`;
    }
  }
  el.innerHTML = html;
  el.setAttribute("role", "img");
  el.setAttribute("aria-label", `Daily sales from ${dayYear(history[0].date)} to ${dayYear(history.at(-1).date)}. ${active.length} of ${history.length} days had sales.`);
  el.classList.add("reveal");
  const byDate = Object.fromEntries(history.map((d) => [d.date, d]));
  el.addEventListener("pointermove", (e) => {
    const c = e.target.closest(".cal-cell[data-date]");
    if (!c) return hideTip();
    const d = byDate[c.dataset.date];
    showTip(e, `<b>${d.weekday} ${dayYear(d.date)}</b><br>${d.revenue > 0 ? `${fmt(d.revenue)} from ${d.orders} invoices` : "No sales"}`);
  });
  el.addEventListener("pointerleave", hideTip);

  const ranges = [["No sales", 0], [`up to ${compact(cuts[0])}`, 1], [`to ${compact(cuts[1])}`, 2], [`to ${compact(cuts[2])}`, 3], [`to ${compact(cuts[3])}`, 4], [`above ${compact(cuts[3])}`, 5]];
  $("#cal-legend").innerHTML = ranges.map(([t, b]) => `<span><i style="background:var(--seq-${b})"></i> ${t}</span>`).join("");
}

loaders.sales = initSales;

/* ------------------------------------------------------------------ Customers */

loaders.customers = async () => {
  const [seg, top] = await Promise.all([api("/customers/segments"), api("/customers/top", { limit: 25 })]);
  $("#customers-lede").textContent =
    `${seg.customers_with_sales} of ${seg.customers_total} customers bought something. ${pct(seg.repeat_purchase_rate_pct)} of buyers came back at least once, ` +
    `and the top customer alone brings ${pct(top.top_customer_share_pct)} of revenue.`;
  hbars($("#chart-segments"), seg.segments, {
    name: (r) => r.segment, value: (r) => r.customers, fmtValue: (r) => `${fmt(r.customers)} ${r.customers === 1 ? "customer" : "customers"}`,
    extra: (r) => `${pct(r.revenue_share_pct)} of revenue`,
  });
  table($("#table-segments"), [
    { key: "segment", label: "Segment" },
    { key: "customers", label: "Customers", num: true, fmt },
    { key: "revenue", label: "Revenue", num: true, fmt },
    { key: "rule", label: "Rule" },
  ], seg.segments);
  table($("#table-customers"), [
    { key: "rank", label: "#", num: true },
    { key: "customer_name", label: "Customer", ar: true },
    { key: "segment", label: "Segment", fmt: (v) => `<span class="tag">${esc(v)}</span>` },
    { key: "frequency", label: "Invoices", num: true, fmt },
    { key: "last_purchase", label: "Last purchase", fmt: (v) => day(v) },
    { key: "monetary", label: "Spend", num: true, fmt },
    { key: "revenue_share_pct", label: "Share", num: true, fmt: (v) => pct(v) },
  ], top.customers, { onRow: (r) => openCustomer(r.customer_key).catch(fail) });
};

async function openCustomer(id) {
  const c = await api(`/customers/${encodeURIComponent(id)}`);
  openDetail(c.customer_name || c.customer_key, `
    <dl class="kpis">
      <div><dt>Segment</dt><dd>${esc(c.segment || "\u2013")}</dd></div>
      <div><dt>Days since last purchase</dt><dd>${fmt(c.recency_days)}</dd></div>
      <div><dt>Invoices</dt><dd>${fmt(c.frequency)}</dd></div>
      <div><dt>Total spend</dt><dd>${fmt(c.monetary)}</dd></div>
    </dl>
    <p class="note">First purchase ${c.first_purchase ? dayYear(c.first_purchase) : "\u2013"}, last ${c.last_purchase ? dayYear(c.last_purchase) : "\u2013"}.</p>
    <h3>Purchases</h3><div class="table-wrap" id="d-table"></div>
    ${c.caveats?.length ? `<p class="note">${c.caveats.map(esc).join(" ")}</p>` : ""}`);
  table($("#d-table"), [
    { key: "date", label: "Date", fmt: (v) => dayYear(v) },
    { key: "invoice_number", label: "Invoice" },
    { key: "total", label: "Total", num: true, fmt },
  ], [...c.purchases].reverse(), { empty: "No purchases recorded." });
}

/* ------------------------------------------------------------------ Suppliers */

loaders.suppliers = async () => {
  const [rank, trend] = await Promise.all([api("/suppliers/ranking"), api("/suppliers/purchase-trend")]);
  $("#suppliers-lede").textContent =
    `${rank.vendors_with_transactions} of ${rank.vendors_total} suppliers and importers have purchases on record; ` +
    `${rank.vendors_ledger_only} more have only ledger balances and are listed too (some of the largest balances are there). ` +
    "Select a column heading to sort, e.g. Ledger balance. " +
    `Lead time is not recorded anywhere, so the delay column below is the gap between a document's date and the day it was entered.`;
  const el = $("#chart-purchases");
  const series = [
    { key: "supplier_purchase_amount", label: "Supplier purchases", color: "var(--s1)" },
    { key: "importer_invoice_amount", label: "Importer invoices", color: "var(--s2)" },
  ];
  legend(el, series.map((sr) => ({ label: sr.label, color: sr.color })));
  barChart(el, trend.points, {
    label: (r) => r.period.replace(/^\d{4}-/, ""), series,
    ariaLabel: "Weekly purchase amounts by channel",
    tipHtml: (r) => `<b>Week ${esc(r.period)}</b><br>Supplier purchases ${fmt(r.supplier_purchase_amount)}<br>Importer invoices ${fmt(r.importer_invoice_amount)}<br>Total ${fmt(r.combined_amount)}`,
  });
  dataTable(el, [
    { key: "period", label: "Week" },
    { key: "supplier_purchase_amount", label: "Supplier purchases", num: true, fmt },
    { key: "importer_invoice_amount", label: "Importer invoices", num: true, fmt },
    { key: "combined_amount", label: "Total", num: true, fmt },
  ], trend.points);

  const dir = { payable: "We owe", receivable: "Owes us" };
  table($("#table-suppliers"), [
    { key: "rank", label: "#", num: true },
    { key: "supplier_name", label: "Supplier", ar: true },
    { key: "supplier_type", label: "Type", fmt: (v) => `<span class="tag">${esc(v)}</span>` },
    { key: "document_count", label: "Documents", num: true, fmt },
    { key: "purchase_amount", label: "Purchases", num: true, fmt },
    { key: "mean_data_entry_lag_days", label: "Entry delay (days)", num: true, fmt: fmt2 },
    { key: "ledger_balance", label: "Ledger balance", num: true, sort: (v) => (v == null ? null : Math.abs(v)), fmt: (v, r) => (v == null ? "\u2013" : `${fmt(Math.abs(v))} <span class="muted">${dir[r.balance_direction] || ""}</span>`) },
  ], rank.vendors, { onRow: (r) => openSupplier(r.supplier_id).catch(fail) });
};

async function openSupplier(id) {
  const v = await api(`/suppliers/${encodeURIComponent(id)}`);
  const lag = v.data_entry_lag || {};
  openDetail(v.supplier_name || v.supplier_id, `
    <dl class="kpis">
      <div><dt>Purchases</dt><dd>${fmt(v.purchase_amount)}</dd></div>
      <div><dt>Documents</dt><dd>${fmt(v.document_count)}</dd></div>
      <div><dt>Ledger balance</dt><dd>${v.ledger_balance == null ? "\u2013" : fmt(Math.abs(v.ledger_balance))}<span class="sub">${esc({ payable: "We owe", receivable: "Owes us" }[v.balance_direction] || "")}</span></dd></div>
      <div><dt>Median entry delay</dt><dd>${lag.median_days == null ? "\u2013" : `${fmt2(lag.median_days)} days`}<span class="sub">Longest ${fmt(lag.max_days)} days</span></dd></div>
    </dl>
    <h3>Documents</h3><div class="table-wrap" id="d-docs"></div>
    <h3>Ledger entries</h3><div class="table-wrap" id="d-ledger"></div>
    ${v.caveats?.length ? `<details class="caveats"><summary>About these numbers</summary><ul>${v.caveats.map((c) => `<li>${esc(c)}</li>`).join("")}</ul></details>` : ""}`);
  table($("#d-docs"), [
    { key: "invoice_date", label: "Date", fmt: (x) => (x ? dayYear(x) : "\u2013") },
    { key: "document_number", label: "Document" },
    { key: "channel", label: "Channel" },
    { key: "data_entry_lag_days", label: "Entry delay", num: true, fmt },
    { key: "total", label: "Total", num: true, fmt: (x, r) => `${fmt(x)}${r.cancelled ? ' <span class="tag">Cancelled</span>' : ""}` },
  ], v.documents, { empty: "No documents." });
  table($("#d-ledger"), [
    { key: "date", label: "Date", fmt: (x) => (x ? dayYear(x) : "\u2013") },
    { key: "kind", label: "Entry" },
    { key: "party_type", label: "Account" },
    { key: "amount", label: "Amount", num: true, fmt },
  ], v.ledger_entries, { empty: "No ledger entries." });
}

/* ------------------------------------------------------------------ Forecast */

loaders.forecast = async () => {
  $("#forecast-days").addEventListener("change", () => loadForecast().catch(fail));
  const [wd, rs] = await Promise.all([api("/forecast/weekday-pattern"), api("/inventory/restock"), loadForecast()]);

  const el = $("#chart-weekday");
  barChart(el, wd.weekdays, {
    label: (r) => r.weekday.slice(0, 3),
    series: [{ key: "mean_revenue_all_days", label: "Average", color: "var(--s1)" }],
    ariaLabel: `Average daily sales by weekday. Highest ${wd.highest_weekday}, lowest ${wd.lowest_weekday}.`,
    tipHtml: (r) => `<b>${r.weekday}</b><br>Average ${fmt(r.mean_revenue_all_days)} a day<br>Sales on ${r.active_days} of ${r.days_in_range} ${r.weekday}s<br>${pct(r.revenue_share_pct)} of revenue`,
    height: 220,
  });
  el.parentElement.querySelector(".weekday-note")?.remove();
  if (!wd.reliable) {
    const n = document.createElement("p");
    n.className = "note weekday-note";
    n.textContent = `Not a stable pattern yet: some weekdays have sales on only ${wd.min_active_days_per_weekday} days, so one big day moves the average a lot.`;
    el.before(n);
  }
  dataTable(el, [
    { key: "weekday", label: "Weekday" },
    { key: "mean_revenue_all_days", label: "Average a day", num: true, fmt },
    { key: "active_days", label: "Days with sales", num: true },
    { key: "total_revenue", label: "Total", num: true, fmt },
  ], wd.weekdays);

  $("#restock-note").textContent =
    `Only ${rs.products_with_demand_estimate} of ${rs.catalog_products} products can be matched to sales, so only they get a plan. ` +
    `${rs.products_needing_reorder ? `${rs.products_needing_reorder} need reordering` : "None needs reordering"} for ${rs.cover_days} days of cover.`;
  table($("#table-restock"), [
    { key: "product_name", label: "Product", ar: true },
    { key: "avg_daily_units", label: "Sold a day", num: true, fmt: fmt2 },
    { key: "on_hand_qty", label: "On hand", num: true, fmt: fmt2 },
    { key: "days_of_cover", label: "Days of cover", num: true, fmt: fmt2 },
    { key: "reorder_needed", label: "Reorder", fmt: (v) => (v ? sev("high", "Reorder") : v === false ? "No" : "Unknown") },
  ], rs.products);
};

async function loadForecast() {
  const days = Number($("#forecast-days").value);
  const fc = await api("/forecast/sales", { days });
  const mq = fc.model_quality;
  $("#forecast-warning").innerHTML = `${ICONS.warning}<div><p><b>Treat this as a demonstration, not a plan.</b></p><p>${esc(mq.statement)}</p></div>`;
  $("#forecast-stats").innerHTML = [
    mq.projection_usable
      ? ["Projected sales", `${fmt(fc.forecast_total)}<span class="unit">EGP</span>`, `Next ${days} days`]
      : ["Projected sales", "Not shown", mq.backtest && mq.backtest.origins
        ? `Tested on ${mq.backtest.origins} past forecasts, the trend did worse than simple averages`
        : "Not enough history to test the trend"],
    ["Average error, last 7 days", `${fmt(mq.mae_last_7_days)}<span class="unit">EGP</span>`, `Predicting the average instead: ${fmt(mq.baseline_mae_last_7_days)}`],
    ["Fit of the trend line (R\u00b2)", mq.r2 == null ? "\u2013" : fmt2(mq.r2), "1.0 would be a perfect fit"],
    ["Days with sales", `${mq.active_days} of ${mq.history_days}`, null],
  ].map(([l, v, sub]) => `<div><dt>${esc(l)}</dt><dd>${v}${sub ? `<span class="sub">${esc(sub)}</span>` : ""}</dd></div>`).join("");
  forecastChart($("#chart-forecast"), fc);
}

function forecastChart(el, fc) {
  el.parentElement.querySelectorAll(".legend, details.data").forEach((n) => n.remove());
  const colors = { day: "var(--ink-3)", ma: "var(--s1)", fc: "var(--s2)" };
  legend(el, [
    { label: "Daily sales", color: colors.day },
    { label: "7-day average", color: colors.ma, kind: "line" },
    { label: "Trend projection", color: colors.fc, kind: "dash" },
  ]);
  const pts = [
    ...fc.history.map((d) => ({ date: d.date, weekday: d.weekday, rev: d.revenue, ma: d.ma7, orders: d.orders })),
    ...fc.forecast.map((d) => ({ date: d.date, weekday: d.weekday, pred: d.predicted_revenue })),
  ];
  const split = fc.history.length;
  mount(el, (w) => {
    const h = 280, m = { t: 14, r: 8, b: 28, l: 44 };
    const { svg, g, iw, ih } = frame(el, w, h, m);
    svg.setAttribute("aria-label", `Daily sales from ${dayYear(fc.history_start)} to ${dayYear(fc.history_end)} with a ${fc.days}-day trend projection.`);
    const { max, ticks } = niceTicks(Math.max(...pts.map((p) => Math.max(p.rev || 0, p.pred || 0))));
    const y = (v) => ih - (v / max) * ih;
    const band = iw / pts.length, x = (i) => i * band + band / 2;
    yAxis(g, ticks, y, iw);
    const bw = Math.max(1, band - 2);
    pts.forEach((p, i) => { if (p.rev > 0) s("path", { d: barPath(x(i) - bw / 2, y(p.rev), bw, ih - y(p.rev), 2), fill: colors.day }, g); });
    const line = (key, from, to) => pts.slice(from, to).map((p, k) => (p[key] == null ? null : `${x(from + k)},${y(p[key])}`)).filter(Boolean).join(" ");
    s("polyline", { points: line("ma", 0, split), fill: "none", stroke: colors.ma, "stroke-width": 2, "stroke-linejoin": "round" }, g);
    s("polyline", { points: line("pred", split, pts.length), fill: "none", stroke: colors.fc, "stroke-width": 2, "stroke-dasharray": "5 4" }, g);
    const xs = x(split) - band / 2;
    s("line", { x1: xs, x2: xs, y1: 0, y2: ih, stroke: "var(--ink-2)", "stroke-dasharray": "2 3" }, g);
    const lab = s("text", { x: xs + 6, y: 10 }, g);
    lab.textContent = "Projection";
    pts.forEach((p, i) => {
      if (p.date.endsWith("-01") || i === 0) {
        const t = s("text", { x: x(i), y: ih + 18, "text-anchor": i === 0 ? "start" : "middle" }, g);
        t.textContent = day(p.date);
      }
    });
    s("line", { class: "baseline", x1: 0, x2: iw, y1: ih, y2: ih }, g);
    const cross = s("line", { y1: 0, y2: ih, stroke: "var(--ink-2)", visibility: "hidden" }, g);
    const hit = s("rect", { class: "hit", x: 0, y: 0, width: iw, height: ih }, g);
    hit.addEventListener("pointermove", (e) => {
      const r = hit.getBoundingClientRect();
      const i = Math.max(0, Math.min(pts.length - 1, Math.floor(((e.clientX - r.left) / r.width) * pts.length)));
      const p = pts[i];
      cross.setAttribute("x1", x(i)); cross.setAttribute("x2", x(i)); cross.setAttribute("visibility", "visible");
      showTip(e, p.pred != null
        ? `<b>${p.weekday} ${dayYear(p.date)}</b><br>Projected ${fmt(p.pred)}`
        : `<b>${p.weekday} ${dayYear(p.date)}</b><br>Sales ${fmt(p.rev)}${p.orders ? ` from ${p.orders} invoices` : ""}<br>7-day average ${p.ma == null ? "\u2013" : fmt(p.ma)}`);
    });
    hit.addEventListener("pointerleave", () => { cross.setAttribute("visibility", "hidden"); hideTip(); });
  });
  dataTable(el, [
    { key: "date", label: "Date", fmt: (v) => dayYear(v) },
    { key: "rev", label: "Sales", num: true, fmt },
    { key: "ma", label: "7-day average", num: true, fmt },
    { key: "pred", label: "Projected", num: true, fmt },
  ], pts);
}

/* ------------------------------------------------------------------ Alerts */

const ICONS = {
  high: '<svg width="14" height="14" viewBox="0 0 16 16" aria-hidden="true"><path d="M8 1 15 14H1Z" fill="currentColor"/><path d="M8 6v4M8 11.5v.5" stroke="var(--surface)" stroke-width="1.6" stroke-linecap="round"/></svg>',
  medium: '<svg width="14" height="14" viewBox="0 0 16 16" aria-hidden="true"><circle cx="8" cy="8" r="7" fill="currentColor"/><path d="M8 4.5v4M8 11v.5" stroke="var(--surface)" stroke-width="1.6" stroke-linecap="round"/></svg>',
  low: '<svg width="14" height="14" viewBox="0 0 16 16" aria-hidden="true"><circle cx="8" cy="8" r="6" fill="none" stroke="currentColor" stroke-width="2"/></svg>',
  warning: '<svg class="icon" width="20" height="20" viewBox="0 0 16 16" aria-hidden="true"><path d="M8 1 15 14H1Z" fill="currentColor"/><path d="M8 6v4M8 11.5v.5" stroke="var(--warning-bg)" stroke-width="1.6" stroke-linecap="round"/></svg>',
};
const sev = (level, text) => `<span class="sev ${level}">${ICONS[level] || ""}${esc(text || level[0].toUpperCase() + level.slice(1))}</span>`;
const TYPE_LABELS = {
  sales_anomaly: "Unusual sales day", large_discount: "Large discount", below_cost_sale: "Sold below cost",
  stock_depletion: "Stock running out", at_risk_customer: "Customer at risk", vendor_balance: "Supplier balance",
  revenue_concentration: "Depends on one customer",
};
const STATUS_LABELS = { alerts: null, no_alerts: "Nothing found", not_computable: "Can't be checked with this data" };

loaders.alerts = async () => {
  const form = $("#alert-filters");
  for (const [k, v] of Object.entries(TYPE_LABELS)) form.elements.type.add(new Option(v, k));
  form.addEventListener("change", () => loadAlerts().catch(fail));
  const [, rec] = await Promise.all([loadAlerts(), api("/recommendations")]);
  const prio = { high: "high", medium: "medium", low: "low" };
  $("#rec-list").innerHTML = rec.recommendations.map((r) => `
    <li>
      <p class="rec-title"><span>${esc(r.title)}</span>${sev(prio[r.priority] || "low", `${r.priority[0].toUpperCase()}${r.priority.slice(1)} priority`)}</p>
      ${r.detected ? `<p class="rec-action"><b>Found:</b> ${esc(r.detected)}</p>` : ""}
      ${r.why_it_matters ? `<p class="rec-action"><b>Why it matters:</b> ${esc(r.why_it_matters)}</p>` : ""}
      <p class="rec-action"><b>What to do:</b> ${esc(r.action)}</p>
      <p class="rec-evidence">${Object.entries(r.evidence).filter(([k, v]) => v != null && k !== "scope").map(([k, v]) => `${esc(k.replace(/_/g, " "))}: ${esc(typeof v === "number" ? fmt2(v) : v)}`).join("; ")}${r.evidence.scope ? `. Counted over ${esc(r.evidence.scope)}.` : ""}</p>
    </li>`).join("");
};

async function loadAlerts() {
  const p = Object.fromEntries(new FormData($("#alert-filters")));
  const a = await api("/alerts", p);
  $("#alerts-count").textContent = `${a.total_alerts} ${a.total_alerts === 1 ? "alert" : "alerts"}`;
  const order = { high: 0, medium: 1, low: 2 };
  const list = [...a.alerts].sort((x, y) => order[x.severity] - order[y.severity]);
  $("#alert-list").innerHTML = list.length
    ? list.map((al) => `
      <li class="severity-${esc(al.severity)}">
        <div class="alert-head">${sev(al.severity)}<span class="alert-title">${esc(al.title)}</span><span class="tag">${esc(TYPE_LABELS[al.type] || al.type)}</span></div>
        <p class="alert-msg">${esc(al.message)}</p>
      </li>`).join("")
    : `<li class="empty">No alerts match these filters. Choose All types or All severities to see more.</li>`;
  $("#check-list").innerHTML = a.checks.map((c) => `
    <li>
      <div class="check-head"><span>${esc(TYPE_LABELS[c.type] || c.type)}</span>
        <span class="muted">${STATUS_LABELS[c.status] ?? `${c.alert_count} ${c.alert_count === 1 ? "alert" : "alerts"}`}</span></div>
      <p class="check-explain">${esc(c.explanation)}</p>
    </li>`).join("");
}

/* ------------------------------------------------------------------ Assistant */

const SUGGESTIONS = [
  "\u0627\u0644\u0645\u0628\u064a\u0639\u0627\u062a \u0627\u0644\u0634\u0647\u0631 \u062f\u0647 \u0639\u0627\u0645\u0644\u0629 \u0625\u0632\u0627\u064a \u0645\u0642\u0627\u0631\u0646\u0629 \u0628\u0627\u0644\u0634\u0647\u0631 \u0627\u0644\u0644\u064a \u0641\u0627\u062a\u061f",
  "\u0645\u064a\u0646 \u0623\u0643\u062a\u0631 \u0627\u0644\u0639\u0645\u0644\u0627\u0621 \u0634\u0631\u0627\u0621\u061f",
  "\u0625\u064a\u0647 \u0627\u0644\u0645\u0646\u062a\u062c\u0627\u062a \u0627\u0644\u0644\u064a \u0645\u062d\u062a\u0627\u062c \u0623\u0637\u0644\u0628\u0647\u0627\u061f",
  "How do sales this month compare with last month?",
  "Which items bring in the most revenue?",
  "Which items sell the least?",
  "Who are my top customers?",
  "Are any customers likely to stop buying?",
  "What should I restock?",
  "Is anything unusual happening in the business?",
  "What sales do you expect in the next two weeks?",
];

/** Direction of a whole text: RTL when it is mostly Arabic letters. Inline Arabic names in an English
 * sentence stay correct under LTR thanks to the bidi algorithm; per-paragraph dir="auto" would flip a whole
 * English sentence that merely starts with an Arabic name. */
function textDir(s) {
  const ar = (String(s).match(/[\u0600-\u06ff]/g) || []).length;
  const la = (String(s).match(/[A-Za-z]/g) || []).length;
  return ar > la ? "rtl" : "ltr";
}

/** Wrap runs of Arabic text in <bdi> so a name can't reorder the numbers and punctuation around it. */
const isolate = (html) => html.replace(/[\u0600-\u06ff][\u0600-\u06ff\s\d()]*[\u0600-\u06ff)]|[\u0600-\u06ff]/g, "<bdi>$&</bdi>");

/** Minimal, safe Markdown: escape first, then paragraphs, bullet/numbered lists, **bold**, `code`. */
function md(text) {
  const inline = (s) => isolate(esc(s)).replace(/\*\*(.+?)\*\*/g, "<b>$1</b>").replace(/`([^`]+)`/g, "<code>$1</code>");
  const out = [];
  let list = null;
  const close = () => { if (list) { out.push(`</${list}>`); list = null; } };
  for (const raw of String(text).split(/\r?\n/)) {
    const line = raw.trim();
    const bullet = line.match(/^[*-]\s+(.*)$/), num = line.match(/^\d+[.)]\s+(.*)$/);
    if (bullet || num) {
      const kind = bullet ? "ul" : "ol";
      if (list !== kind) { close(); out.push(`<${kind}>`); list = kind; }
      out.push(`<li>${inline((bullet || num)[1])}</li>`);
    } else if (!line) {
      close();
    } else {
      close();
      out.push(`<p>${inline(line.replace(/^#+\s*/, ""))}</p>`);
    }
  }
  close();
  return out.join("");
}

const chat = { messages: [], busy: false };

function sourceLabel(s) {
  const a = s.args || {};
  const range = a.start_date || a.current_start
    ? ` (${day(a.start_date || a.current_start)} to ${day(a.end_date || a.current_end || a.start_date || a.current_start)})` : "";
  return `${s.label}${range}`;
}

function renderArtifact(container, art) {
  const box = document.createElement("figure");
  box.className = "artifact";
  box.innerHTML = `<figcaption>${esc(art.title)}${art.forecast ? ' <span class="tag forecast">Forecast</span>' : ""}</figcaption>`;
  container.appendChild(box);
  if (art.kind === "table") {
    const wrap = document.createElement("div");
    wrap.className = "table-wrap";
    box.appendChild(wrap);
    table(wrap, art.columns.map((c) => ({
      key: c.key, label: c.label, num: c.num, ar: !c.num,
      fmt: (v) => (typeof v === "number" ? (c.label.includes("%") ? pct(v) : fmt2(v)) : v === true ? "Yes" : v === false ? "No" : esc(v ?? "\u2013")),
    })), art.rows);
  } else if (art.kind === "bar") {
    const el = document.createElement("div");
    el.className = "chart small";
    box.appendChild(el);
    const color = art.forecast ? "var(--s2)" : "var(--s1)";
    barChart(el, art.points, {
      label: (r) => r.label, height: 180,
      series: [{ key: "value", label: art.value_label, color }],
      ariaLabel: art.title,
      tipHtml: (r) => `<b>${esc(r.label)}</b><br>${esc(art.value_label)} ${fmt2(r.value)}`,
    });
    dataTable(el, [{ key: "label", label: "" }, { key: "value", label: art.value_label, num: true, fmt: fmt2 }], art.points);
  }
}

function addMessage(role, content, extra = {}) {
  const log = $("#chat-log");
  const el = document.createElement("div");
  el.className = `msg ${role}`;
  if (role === "user") {
    el.innerHTML = `<p dir="${textDir(content)}">${esc(content)}</p>`;
  } else if (role === "error") {
    el.innerHTML = `<p>${esc(content)}</p>`;
  } else {
    el.innerHTML = `<div class="msg-body" dir="${textDir(content)}">${md(content)}</div>`;
    if (extra.sources?.length) {
      const src = document.createElement("p");
      src.className = "sources";
      src.innerHTML = `Based on: ${extra.sources.map((s) => `<span class="tag${s.ok ? "" : " err"}">${esc(sourceLabel(s))}</span>`).join(" ")}`;
      el.appendChild(src);
    } else if (role === "assistant") {
      const src = document.createElement("p");
      src.className = "sources";
      src.textContent = "No data was looked up for this answer.";
      el.appendChild(src);
    }
  }
  log.appendChild(el);
  for (const art of extra.artifacts || []) renderArtifact(el, art);
  log.scrollTop = log.scrollHeight;
  return el;
}

function resetChat() {
  chat.messages = [];
  $("#chat-log").innerHTML = `<div class="msg intro"><p>Ask anything about the business \u2014 <span lang="ar" dir="rtl">\u0627\u0633\u0623\u0644 \u0639\u0646 \u0627\u0644\u0645\u062d\u0644 \u0628\u0627\u0644\u0639\u0631\u0628\u064a \u0623\u0648 \u0627\u0644\u0625\u0646\u062c\u0644\u064a\u0632\u064a</span></p></div>`;
  $("#chat-suggest").hidden = false;
}

async function ask(question) {
  question = question.trim();
  if (!question || chat.busy) return;
  chat.busy = true;
  $("#chat-send").disabled = true;
  $("#chat-suggest").hidden = true;
  $("#chat-input").value = "";
  addMessage("user", question);
  chat.messages.push({ role: "user", content: question });
  const pending = addMessage("pending", "");
  pending.innerHTML = '<p class="muted">Looking at your data\u2026</p>';
  try {
    const r = await api("/ai/chat", {}, { messages: chat.messages });
    pending.remove();
    addMessage("assistant", r.answer, r);
    // facts = the data behind this answer; sending it back lets follow-up questions ("how much did they spend?") resolve.
    chat.messages.push(r.facts ? { role: "assistant", content: r.answer, facts: r.facts } : { role: "assistant", content: r.answer });
  } catch (e) {
    pending.remove();
    chat.messages.pop();
    addMessage("error", e.status === 503 || e.status === 429 ? e.message : `The assistant couldn't answer. ${e.message}`);
  } finally {
    chat.busy = false;
    $("#chat-send").disabled = false;
    $("#chat-input").focus();
  }
}

const URGENCY = { high: ["high", "High"], medium: ["medium", "Medium"], low: ["low", "Low"], info: ["low", "Info"] };
const KIND = { fact: "Fact", forecast: "Forecast", gap: "Data gap" };
const CONF = { high: "High confidence", medium: "Medium confidence", low: "Low confidence", insufficient: "Not enough data" };

function renderInsights(data) {
  $("#insight-list").innerHTML = data.insights.map((i) => `
    <li class="urgency-${esc(i.urgency)} kind-${esc(i.kind)}">
      <div class="insight-head">${sev(...URGENCY[i.urgency])}<span class="tag ${i.kind}">${KIND[i.kind]}</span><span class="tag">${CONF[i.confidence]}</span></div>
      <p class="insight-title">${isolate(esc(i.title))}</p>
      <p class="insight-text">${isolate(esc(i.detected))}</p>
      <details>
        <summary>Why it matters and what to do</summary>
        <p>${esc(i.why_it_matters)}</p>
        <p><b>What to do:</b> ${esc(i.action)}</p>
        <p class="muted">${Object.entries(i.evidence).map(([k, v]) => `${esc(k.replace(/_/g, " "))}: ${esc(Array.isArray(v) ? v.join(", ") : typeof v === "number" ? fmt2(v) : v)}`).join("; ")}</p>
      </details>
      <button type="button" class="link" data-ask="${esc(`Explain this finding and what I should do: ${i.title}`)}">Ask the assistant about this</button>
    </li>`).join("");
  $("#insight-list").querySelectorAll("[data-ask]").forEach((b) => b.addEventListener("click", () => ask(b.dataset.ask)));
}

loaders.assistant = async () => {
  $("#chat-suggest").innerHTML = SUGGESTIONS.map((q) => `<button type="button" class="chip" dir="auto">${esc(q)}</button>`).join("");
  $("#chat-suggest").querySelectorAll(".chip").forEach((b) => b.addEventListener("click", () => ask(b.textContent)));
  $("#chat-form").addEventListener("submit", (e) => { e.preventDefault(); ask($("#chat-input").value); });
  $("#chat-input").addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); ask($("#chat-input").value); }
  });
  $("#chat-new").addEventListener("click", resetChat);
  $("#brief-btn").addEventListener("click", async () => {
    const out = $("#brief-out"), btn = $("#brief-btn");
    btn.disabled = true;
    out.hidden = false;
    out.innerHTML = '<p class="muted">Writing a summary\u2026</p>';
    try {
      const r = await api("/ai/insights/summary", {}, { lang: $("#brief-lang").value });
      out.innerHTML = `<p class="brief-label">AI summary of the findings below</p>${md(r.summary)}`;
      out.dir = textDir(r.summary);
    } catch (e) {
      out.innerHTML = `<p>${esc(e.message)}</p>`;
    } finally { btn.disabled = false; }
  });
  resetChat();
  const [status, insights] = await Promise.all([api("/ai/status"), api("/ai/insights")]);
  renderInsights(insights);
  if (!status.configured) {
    const setup = $("#ai-setup");
    setup.hidden = false;
    setup.innerHTML = `${ICONS.warning}<div><p><b>The assistant needs a Gemini API key.</b></p><p>Add <code>GEMINI_API_KEY=your-key</code> to the <code>.env</code> file in the project folder, then reload this page. The insights on the right work without it.</p></div>`;
    $("#chat-input").disabled = true;
    $("#chat-send").disabled = true;
    $("#brief-btn").disabled = true;
    $("#chat-suggest").querySelectorAll("button").forEach((b) => { b.disabled = true; });
  }
};

/* ------------------------------------------------------------------ detail dialog */

const dlg = $("#detail");
function openDetail(title, html) {
  $("#detail-title").textContent = title;
  $("#detail-body").innerHTML = html;
  if (!dlg.open) dlg.showModal();
}
$("#detail-close").addEventListener("click", () => dlg.close());
dlg.addEventListener("click", (e) => { if (e.target === dlg) dlg.close(); });


/* ------------------------------------------------------------------ theme */

function initThemeToggle() {
  const btn = $("#theme-toggle");
  if (!btn) return;
  const sync = () => {
    const dark = document.documentElement.dataset.theme === "dark";
    btn.setAttribute("aria-label", dark ? "Switch to light theme" : "Switch to dark theme");
    btn.title = dark ? "Switch to light theme" : "Switch to dark theme";
    btn.querySelector("span").textContent = dark ? "\u2600" : "\u263e";
  };
  btn.addEventListener("click", () => {
    const next = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
    document.documentElement.dataset.theme = next;
    localStorage.setItem("abou-setta-theme", next);
    sync();
    charts.forEach((el) => el._draw && el._draw());
  });
  sync();
}

/* ------------------------------------------------------------------ start */

(async () => {
  initThemeToggle();
  try {
    const h = await api("/health");
    if (!h.database_present) {
      showBanner("<b>The warehouse has not been built yet.</b> Run <code>python -m src.pipeline</code>, then reload this page.");
      return;
    }
  } catch (e) { fail(e); return; }
  api("/forecast/sales", { days: 1 }).then(setDataRange).catch(() => {});
  addEventListener("hashchange", route);
  route();
})();
