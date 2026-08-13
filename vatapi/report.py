"""Render spend events into one self-contained, filterable HTML dashboard.

Aggregation happens in the page, not here. Python emits a compact event list
and the browser recomputes every figure whenever a filter changes, so the stat
tiles, charts and tables can never disagree with each other or with the
selected range.

No external requests of any kind: all CSS and JS is inline, so the page works
offline and satisfies the artifact CSP. Both light and dark themes are defined
at token level and respond to the OS setting *and* an explicit theme stamp.

The categorical palette was validated with the dataviz skill's checker
(lightness band, chroma floor, adjacent-pair CVD separation, contrast) against
this page's own surfaces, separately for each mode.
"""

from __future__ import annotations

import json
from datetime import date, datetime
from pathlib import Path

from .insights import CATEGORY_LABELS
from .reconcile import SpendEvent

# Category -> validated categorical slot. Fixed assignment, never cycled, so a
# category keeps its colour no matter which ones survive a filter.
CATEGORY_SLOTS = {
    "delivery": 1,
    "quick_commerce": 2,
    "dine_out": 3,
    "direct_restaurant": 4,
    "alcohol": 5,
}

PLATFORM_LABELS = {
    "swiggy": "Swiggy",
    "swiggy_instamart": "Swiggy Instamart",
    "swiggy_dineout": "Swiggy Dineout",
    "zomato": "Zomato",
    "district": "District",
    "zepto": "Zepto",
    "blinkit": "Blinkit",
    "dunzo": "Dunzo",
    "other": "Direct / other",
}


def _daynum(d: date) -> int:
    """YYYYMMDD as an int -- compact in JSON and cheap to range-filter."""
    return d.year * 10000 + d.month * 100 + d.day


def _payload(events: list[SpendEvent]) -> dict:
    ev, orders, order_index = [], [], {}

    for e in events:
        oi = -1
        if e.order is not None:
            key = e.order.order_id
            if key not in order_index:
                o = e.order
                order_index[key] = len(orders)
                orders.append({
                    "d": _daynum(o.occurred_at.date()),
                    "tot": float(o.total_paid),
                    "it": float(o.item_total),
                    "pk": float(o.packaging),
                    "pf": float(o.platform_fee),
                    "df": float(o.delivery_fee),
                    "tx": float(o.taxes),
                    "disc": float(o.discount),
                    "cp": o.coupon_code or "",
                    "h": o.placed_at.hour if o.placed_at else -1,
                    "items": [
                        {"n": i.name, "q": i.qty, "p": float(i.price)} for i in o.items
                    ],
                })
            oi = order_index[key]

        ev.append({
            "d": _daynum(e.when),
            "a": float(e.amount),
            "c": e.category,
            "p": PLATFORM_LABELS.get(e.platform or "other", e.platform or "Direct / other"),
            "m": e.merchant or "Unknown",
            "s": e.source,
            "o": oi,
        })

    ev.sort(key=lambda r: r["d"])
    return {
        "generated": datetime.now().isoformat(timespec="seconds"),
        "events": ev,
        "orders": orders,
        "categoryLabels": CATEGORY_LABELS,
        "categorySlots": CATEGORY_SLOTS,
    }


def render(events: list[SpendEvent], out_path: Path | str) -> Path:
    """Write the dashboard. Only food events are included."""
    from .classify import FOOD_CATEGORIES

    out_path = Path(out_path)
    food = [e for e in events if e.category in FOOD_CATEGORIES]
    data = json.dumps(_payload(food), ensure_ascii=False, separators=(",", ":"))

    doc = (
        "<title>Vatapi Jeernam — Food Spend</title>\n"
        f"<style>{_CSS}</style>\n"
        f"{_SHELL}\n"
        f'<script id="data" type="application/json">{data}</script>\n'
        f"<script>{_JS}</script>\n"
    )
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(doc, encoding="utf-8")
    return out_path


_SHELL = """
<div class="page">
  <header class="masthead">
    <div class="brand">
      <span class="devanagari" aria-hidden="true">वातापि जीर्णम्</span>
      <h1>Vatapi Jeernam</h1>
      <p class="tagline">Everything you ate, accounted for.</p>
    </div>
    <dl class="meta">
      <div><dt>Data through</dt><dd id="metaThrough">&mdash;</dd></div>
      <div><dt>Generated</dt><dd id="metaGenerated">&mdash;</dd></div>
    </dl>
  </header>

  <div class="filters" role="group" aria-label="Filters">
    <div class="fgroup">
      <div id="rangePresets" class="segmented" role="tablist" aria-label="Date range"></div>
      <div class="dropdown">
        <button type="button" id="rangeBtn" class="control small" aria-haspopup="true" aria-expanded="false">
          <span id="rangeLabel">Custom</span><span class="caret" aria-hidden="true">&#9662;</span>
        </button>
        <div class="panel" id="rangePanel" hidden>
          <div class="panelfoot">
            <label>From <input type="date" id="fromDate"></label>
            <label>To <input type="date" id="toDate"></label>
            <button type="button" id="applyCustom" class="control small">Apply</button>
          </div>
        </div>
      </div>
    </div>

    <div class="fgroup grow">
      <span class="flabel">Apps</span>
      <div id="appChips" class="chips"></div>
    </div>

    <button type="button" id="resetBtn" class="control ghost">Reset</button>
  </div>

  <p class="scope" id="scope" aria-live="polite"></p>

  <section class="stats" id="stats" aria-label="Headline figures"></section>

  <section>
    <h2>Monthly trend</h2>
    <div class="charthead">
      <div id="metricTabs" class="tabs" role="tablist" aria-label="Metric"></div>
      <div class="serieskeys">
        <label><input type="checkbox" id="showMA" checked> 3-month average</label>
        <label><input type="checkbox" id="showBars" checked> Orders</label>
      </div>
    </div>
    <div id="trend" class="chartbox"></div>
    <p id="coverage" class="caveat"></p>
    <details>
      <summary>Show the numbers</summary>
      <div id="monthTable"></div>
    </details>
  </section>

  <section>
    <h2>Spend by month, split by channel</h2>
    <p class="lede">
      The same months as above, broken into where the money went.
    </p>
    <div id="legend" class="legend"></div>
    <div id="monthly" class="chartbox"></div>
  </section>

  <section>
    <h2>Spend by app</h2>
    <p class="lede">
      Platform names are collapsed &mdash; Swiggy alone reaches the bank as
      &ldquo;SWIGGY&rdquo;, &ldquo;Swiggy Ltd&rdquo; and &ldquo;RAZ*SWIGGY&rdquo;.
      Direct-to-restaurant payments never appear inside any app; they are visible
      only because bank alerts are read alongside receipts.
    </p>
    <div id="apps" class="chartbox"></div>
  </section>

  <section>
    <div class="split">
      <div>
        <h2>By channel</h2>
        <div id="categories" class="chartbox"></div>
      </div>
      <div>
        <h2>By day of week</h2>
        <div id="weekday" class="chartbox"></div>
      </div>
    </div>
  </section>

  <section id="feesSection">
    <h2>The cost of convenience</h2>
    <p class="lede" id="feesLede"></p>
    <div id="feesCaveat"></div>
    <div id="fees" class="chartbox"></div>
  </section>

  <section id="couponSection">
    <h2>Coupons</h2>
    <p class="lede" id="couponLede"></p>
    <div id="couponTable"></div>
  </section>

  <section>
    <h2>Most-ordered places</h2>
    <div id="merchantTable"></div>
  </section>

  <section id="hoursSection">
    <h2>When you order</h2>
    <p class="lede" id="hoursLede"></p>
    <div id="hours" class="chartbox"></div>
  </section>

  <section id="itemsSection">
    <h2>Most-ordered dishes</h2>
    <div id="itemTable"></div>
  </section>

  <section class="ancillary">
    <h2>Data quality</h2>
    <p class="lede">
      Every Swiggy order is recorded twice &mdash; once as a receipt, once as a
      bank debit. Matching pairs them only when the amounts agree, and counts
      them once. Unmatched records are kept, never dropped.
    </p>
    <div id="qualityTable"></div>
  </section>

  <footer>
    <p class="fine">
      Built from Swiggy receipt emails and HDFC transaction alerts, parsed
      locally. Contains personal financial detail &mdash; treat this link as private.
    </p>
  </footer>
</div>

<div id="tip" role="status" aria-live="polite"></div>
"""

_CSS = """
:root {
  color-scheme: light;
  --plane:#f6f6f3; --surface:#fdfdfb; --raised:#f1f1ec;
  --ink:#14201a; --ink-2:#4a544d; --muted:#7d857f;
  --rule:#dfe0d9; --rule-strong:#c5c8bf;
  --accent:#2f6f4e; --accent-soft:#e3efe8;
  --s1:#c9821b; --s2:#00907d; --s3:#3b4d9e; --s4:#a3417e; --s5:#5a8a2e;
  --late:#a3417e;
}
@media (prefers-color-scheme: dark) {
  :root:not([data-theme="light"]) {
    color-scheme: dark;
    --plane:#0d100e; --surface:#141815; --raised:#1b201d;
    --ink:#f2f4f0; --ink-2:#b6bdb6; --muted:#8b938c;
    --rule:#272d28; --rule-strong:#39413a;
    --accent:#63b98c; --accent-soft:#1d2b23;
    --s1:#bd8426; --s2:#0f9d86; --s3:#7183d4; --s4:#cf6ba7; --s5:#6fa03e;
    --late:#cf6ba7;
  }
}
:root[data-theme="dark"] {
  color-scheme: dark;
  --plane:#0d100e; --surface:#141815; --raised:#1b201d;
  --ink:#f2f4f0; --ink-2:#b6bdb6; --muted:#8b938c;
  --rule:#272d28; --rule-strong:#39413a;
  --accent:#63b98c; --accent-soft:#1d2b23;
  --s1:#bd8426; --s2:#0f9d86; --s3:#7183d4; --s4:#cf6ba7; --s5:#6fa03e;
  --late:#cf6ba7;
}

* { box-sizing:border-box; }
body {
  margin:0; background:var(--plane); color:var(--ink);
  font-family:system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;
  font-size:15px; line-height:1.55; -webkit-font-smoothing:antialiased;
}
.page { max-width:1080px; margin:0 auto; padding:clamp(20px,4vw,52px) clamp(16px,4vw,40px) 72px; }

.masthead {
  display:flex; flex-wrap:wrap; gap:24px; justify-content:space-between;
  align-items:flex-end; padding-bottom:18px; border-bottom:2px solid var(--ink);
}
.devanagari { display:block; font-size:13px; color:var(--accent); letter-spacing:.06em; margin-bottom:4px; }
.masthead h1 { margin:0; font-size:clamp(27px,5vw,40px); letter-spacing:-.02em; font-weight:650; text-wrap:balance; }
.tagline { margin:2px 0 0; color:var(--ink-2); font-size:14px; }
.meta { display:grid; grid-template-columns:repeat(2,auto); gap:4px 26px; margin:0; }
.meta div { display:flex; flex-direction:column; }
.meta dt { font-size:10px; text-transform:uppercase; letter-spacing:.09em; color:var(--muted); }
.meta dd { margin:0; font-size:13px; font-variant-numeric:tabular-nums; }

/* --- filter row: one row, above everything it scopes ------------------- */
.filters {
  display:flex; flex-wrap:wrap; align-items:center; gap:10px 20px;
  padding:14px 0 13px; margin-top:18px;
  border-bottom:1px solid var(--rule);
  position:sticky; top:0; z-index:20; background:var(--plane);
}
.fgroup { display:flex; align-items:center; gap:9px; min-width:0; }
.fgroup.grow { flex:1 1 260px; }
.flabel { font-size:10px; text-transform:uppercase; letter-spacing:.09em; color:var(--muted); flex:none; }

.control {
  font:inherit; font-size:13px; color:var(--ink); background:var(--surface);
  border:1px solid var(--rule-strong); border-radius:3px; padding:6px 11px;
  cursor:pointer; display:inline-flex; align-items:center; gap:8px; min-height:34px;
}
.control:hover { background:var(--raised); }
.control:focus-visible, .chip:focus-visible, summary:focus-visible, input:focus-visible {
  outline:2px solid var(--accent); outline-offset:2px;
}
.control.small { min-height:30px; padding:4px 10px; }
.control.ghost { border-color:transparent; color:var(--ink-2); }
.control.ghost:hover { border-color:var(--rule-strong); }
.caret { color:var(--muted); font-size:10px; }

.dropdown { position:relative; }
.panel {
  position:absolute; top:calc(100% + 5px); left:0; z-index:30; min-width:236px;
  background:var(--surface); border:1px solid var(--rule-strong); border-radius:4px;
  box-shadow:0 8px 26px rgba(0,0,0,.14); padding:5px;
}
.preset {
  display:flex; align-items:center; gap:9px; width:100%; text-align:left;
  font:inherit; font-size:13px; color:var(--ink); background:none; border:0;
  padding:7px 9px; border-radius:3px; cursor:pointer;
}
.preset:hover { background:var(--raised); }
.preset .check { width:16px; font-size:16px; font-weight:700; color:var(--accent); flex:none; }
.preset[aria-selected="true"] { font-weight:600; }
.panelfoot {
  display:flex; flex-wrap:wrap; align-items:end; gap:8px;
  margin-top:5px; padding:11px 9px 5px; border-top:1px solid var(--rule);
}
.panelfoot label { font-size:10px; text-transform:uppercase; letter-spacing:.08em; color:var(--muted); display:flex; flex-direction:column; gap:4px; }
.panelfoot input {
  font:inherit; font-size:12.5px; color:var(--ink); background:var(--plane);
  border:1px solid var(--rule-strong); border-radius:3px; padding:5px 7px;
}

/* Segmented range control, mirroring a stock chart's period selector. */
.segmented { display:inline-flex; border:1px solid var(--rule-strong); border-radius:4px; overflow:hidden; background:var(--surface); }
.segmented button {
  font:inherit; font-size:12.5px; color:var(--ink-2); background:none; border:0;
  padding:6px 13px; cursor:pointer; min-height:32px; border-right:1px solid var(--rule);
}
.segmented button:last-child { border-right:0; }
.segmented button:hover { background:var(--raised); }
.segmented button[aria-selected="true"] { background:var(--accent-soft); color:var(--ink); font-weight:600; }
.segmented button:focus-visible { outline:2px solid var(--accent); outline-offset:-2px; }

/* Metric switcher above the trend chart. */
.charthead { display:flex; flex-wrap:wrap; align-items:center; justify-content:space-between; gap:12px 20px; margin:14px 0 10px; }
.tabs { display:inline-flex; flex-wrap:wrap; gap:4px; }
.tabs button {
  font:inherit; font-size:12.5px; color:var(--ink-2); background:none;
  border:1px solid transparent; border-radius:3px; padding:5px 11px; cursor:pointer; min-height:30px;
}
.tabs button:hover { background:var(--raised); }
.tabs button[aria-selected="true"] { background:var(--accent-soft); border-color:var(--accent); color:var(--ink); font-weight:600; }
.tabs button:focus-visible { outline:2px solid var(--accent); outline-offset:2px; }
.serieskeys { display:flex; flex-wrap:wrap; gap:6px 16px; font-size:12px; color:var(--ink-2); }
.serieskeys label { display:inline-flex; align-items:center; gap:6px; cursor:pointer; }

/* SVG trend chart */
.trendsvg { display:block; width:100%; height:auto; overflow:visible; }
.trendsvg .grid { stroke:var(--rule); stroke-width:1; }
.trendsvg .axis { stroke:var(--rule-strong); stroke-width:1; }
.trendsvg .tick { fill:var(--muted); font-size:10px; font-variant-numeric:tabular-nums; }
.trendsvg .line { fill:none; stroke:var(--s2); stroke-width:2; stroke-linejoin:round; stroke-linecap:round; }
.trendsvg .area { fill:var(--s2); opacity:.10; }
.trendsvg .ma { fill:none; stroke:var(--s1); stroke-width:2; stroke-dasharray:5 4; opacity:.9; }
.trendsvg .vol { fill:var(--s3); opacity:.55; }
.trendsvg .vol.gap { fill:var(--rule-strong); opacity:.5; }
.trendsvg .endpoint { fill:var(--s2); stroke:var(--surface); stroke-width:2; }
.trendsvg .endlabel { fill:var(--ink); font-size:11px; font-weight:650; font-variant-numeric:tabular-nums; }
.trendsvg .crosshair { stroke:var(--ink-2); stroke-width:1; stroke-dasharray:3 3; opacity:.55; }
.trendsvg .hit { fill:transparent; cursor:crosshair; }
.trendsvg .gapband { fill:var(--rule); opacity:.28; }

.chips { display:flex; flex-wrap:wrap; gap:6px; }
.chip {
  font:inherit; font-size:12.5px; cursor:pointer; padding:5px 11px; min-height:30px;
  border:1px solid var(--rule-strong); border-radius:99px; background:var(--surface);
  color:var(--ink-2); display:inline-flex; align-items:center; gap:6px;
}
.chip:hover { background:var(--raised); }
.chip[aria-pressed="true"] {
  background:var(--accent-soft); border-color:var(--accent); color:var(--ink); font-weight:550;
}
.chip .dot { width:7px; height:7px; border-radius:50%; background:currentColor; opacity:.45; }
.chip[aria-pressed="true"] .dot { opacity:1; background:var(--accent); }

.scope { margin:13px 0 0; font-size:12.5px; color:var(--muted); font-variant-numeric:tabular-nums; }

.stats {
  display:grid; grid-template-columns:repeat(auto-fit,minmax(158px,1fr));
  gap:1px; background:var(--rule); border:1px solid var(--rule); margin:16px 0 8px;
}
.stat { background:var(--surface); padding:14px 16px 16px; display:flex; flex-direction:column; gap:2px; }
.statlabel { font-size:10px; text-transform:uppercase; letter-spacing:.09em; color:var(--muted); }
.statvalue { font-size:clamp(20px,2.6vw,26px); font-weight:620; letter-spacing:-.02em; }
.statnote { font-size:12px; color:var(--ink-2); font-variant-numeric:tabular-nums; }

section { margin-top:42px; }
section h2 {
  margin:0 0 4px; font-size:12px; text-transform:uppercase; letter-spacing:.11em;
  padding-bottom:8px; border-bottom:1px solid var(--rule-strong);
}
.lede { margin:12px 0 16px; color:var(--ink-2); max-width:66ch; font-size:14px; }
.split { display:grid; grid-template-columns:repeat(auto-fit,minmax(300px,1fr)); gap:8px 40px; }
.split > div > h2 { margin-bottom:14px; }
.empty { color:var(--muted); font-style:italic; font-size:13.5px; padding:14px 0; }
.chartbox { margin-top:6px; }

.legend { display:flex; flex-wrap:wrap; gap:6px 18px; margin:2px 0 14px; }
.legend > span { display:inline-flex; align-items:center; gap:7px; font-size:12px; color:var(--ink-2); }
.legend i { width:11px; height:11px; border-radius:2px; display:block; flex:none; }

/* --- vertical bar charts ---------------------------------------------- */
.vbars { display:flex; align-items:flex-end; gap:3px; height:220px; }
.vcol { flex:1; display:flex; flex-direction:column; align-items:center; gap:5px; height:100%; min-width:0; }
.vstack { width:100%; display:flex; flex-direction:column; justify-content:flex-end; }
.vseg { width:100%; }
/* 2px surface gap so stacked segments read as separate marks */
.vseg + .vseg { margin-top:2px; }
.vstack > .vseg:first-child { border-radius:3px 3px 0 0; }
.vstack.nodata {
  border-radius:3px; opacity:.5;
  background-image:repeating-linear-gradient(45deg,
    var(--rule-strong) 0 2px, transparent 2px 6px);
}
.vcol:hover .vstack, .vcol:focus-visible .vstack { filter:brightness(1.12); }
.vspacer { flex:1; min-height:0; }
.vtick { font-size:10px; color:var(--muted); white-space:nowrap; }
.vtop { font-size:10px; color:var(--ink-2); font-variant-numeric:tabular-nums; min-height:13px; white-space:nowrap; }

.hours { display:flex; align-items:flex-end; gap:2px; height:110px; }
.hcol { flex:1; display:flex; flex-direction:column; align-items:center; gap:5px; height:100%; }
.hbarwrap { flex:1; width:100%; display:flex; align-items:flex-end; }
.hbar { width:100%; background:var(--s3); border-radius:3px 3px 0 0; }
.hcol.late .hbar { background:var(--late); }
.hcol:hover .hbar, .hcol:focus-visible .hbar { filter:brightness(1.12); }
.htick { font-size:9px; color:var(--muted); font-variant-numeric:tabular-nums; }

/* --- horizontal bar lists --------------------------------------------- */
.barlist { display:flex; flex-direction:column; gap:7px; }
.barrow { display:grid; grid-template-columns:minmax(96px,164px) 1fr auto; align-items:center; gap:12px; }
.barlabel { font-size:13px; color:var(--ink-2); overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
.bartrack { height:12px; background:var(--raised); border-radius:2px; overflow:hidden; }
.barfill { display:block; height:100%; border-radius:0 3px 3px 0; }
.barrow:hover .barfill, .barrow:focus-visible .barfill { filter:brightness(1.12); }
.barvalue { font-size:13px; font-variant-numeric:tabular-nums; min-width:78px; text-align:right; }

.tablewrap { overflow-x:auto; border:1px solid var(--rule); background:var(--surface); }
table { width:100%; border-collapse:collapse; font-size:13.5px; }
th, td { padding:8px 14px; border-bottom:1px solid var(--rule); white-space:nowrap; }
thead th {
  font-size:10px; text-transform:uppercase; letter-spacing:.08em; color:var(--muted);
  font-weight:600; background:var(--raised);
}
tbody tr:last-child td { border-bottom:0; }
tbody tr:hover td { background:var(--raised); }
td { font-variant-numeric:tabular-nums; }
td.name { font-variant-numeric:normal; white-space:normal; min-width:180px; }
.a-right { text-align:right; }
code { font-family:ui-monospace,SFMono-Regular,Menlo,monospace; font-size:12.5px; background:var(--raised); padding:1px 6px; border-radius:2px; }

.caveat {
  margin:0 0 16px; padding:9px 12px; font-size:12.5px; color:var(--ink-2);
  background:var(--raised); border-left:2px solid var(--s1); max-width:66ch;
}
details { margin-top:16px; }
summary { cursor:pointer; font-size:12px; color:var(--accent); width:max-content; }
details[open] summary { margin-bottom:12px; }
.ancillary { opacity:.92; }
footer { margin-top:50px; padding-top:18px; border-top:1px solid var(--rule-strong); }
.fine { color:var(--muted); font-size:12px; margin:0; }

#tip {
  position:fixed; z-index:60; pointer-events:none; opacity:0;
  background:var(--ink); color:var(--plane); font-size:12px; line-height:1.45;
  padding:7px 10px; border-radius:3px; max-width:280px; transition:opacity .1s ease;
  font-variant-numeric:tabular-nums;
}
#tip.on { opacity:1; }
#tip b { font-size:13px; }

@media (prefers-reduced-motion:reduce) { * { transition:none !important; } }
@media (max-width:620px) {
  .meta { grid-template-columns:1fr 1fr; }
  .filters { position:static; }
  .barrow { grid-template-columns:minmax(80px,120px) 1fr auto; gap:8px; }
  .barvalue { min-width:64px; }
  .vbars { height:170px; }
}
"""

_JS = r"""
(function () {
  "use strict";
  var DATA = JSON.parse(document.getElementById("data").textContent);
  var EVENTS = DATA.events, ORDERS = DATA.orders;
  var CAT_LABELS = DATA.categoryLabels, CAT_SLOTS = DATA.categorySlots;
  var WEEKDAYS = ["Mon","Tue","Wed","Thu","Fri","Sat","Sun"];
  var MONTHS = ["Jan","Feb","Mar","Apr","May","Jun","Jul","Aug","Sep","Oct","Nov","Dec"];

  // ---- helpers ----------------------------------------------------------
  function rupees(n) {                       // Indian digit grouping
    n = Math.round(n || 0);
    var neg = n < 0; n = Math.abs(n);
    var s = String(n), out;
    if (s.length > 3) {
      var tail = s.slice(-3), head = s.slice(0, -3), parts = [];
      while (head.length > 2) { parts.unshift(head.slice(-2)); head = head.slice(0, -2); }
      if (head) parts.unshift(head);
      out = parts.join(",") + "," + tail;
    } else out = s;
    return (neg ? "−₹" : "₹") + out;
  }
  function pct(a, b) { return b ? Math.round(a / b * 1000) / 10 : 0; }
  function toDate(d) { return new Date(Math.floor(d/10000), Math.floor(d/100)%100 - 1, d%100); }
  function monthKey(d) { return Math.floor(d / 100); }
  function monthLabel(k) { return MONTHS[k%100 - 1] + " '" + String(Math.floor(k/100)).slice(2); }
  function isoOf(d) { var s = String(d); return s.slice(0,4)+"-"+s.slice(4,6)+"-"+s.slice(6); }
  function el(tag, cls, text) {
    var n = document.createElement(tag);
    if (cls) n.className = cls;
    // Labels come from bank alerts and receipts -- untrusted, so textContent.
    if (text !== undefined && text !== null) n.textContent = text;
    return n;
  }
  function clear(node) { while (node.firstChild) node.removeChild(node.firstChild); }
  function slotVar(cat) { return "var(--s" + (CAT_SLOTS[cat] || 1) + ")"; }
  function sum(arr, f) { return arr.reduce(function (s, x) { return s + f(x); }, 0); }

  // ---- state ------------------------------------------------------------
  var allDays = EVENTS.map(function (e) { return e.d; });
  var MIN_D = allDays.length ? Math.min.apply(null, allDays) : 20260101;
  var MAX_D = allDays.length ? Math.max.apply(null, allDays) : 20260101;
  var APPS = (function () {
    var totals = {};
    EVENTS.forEach(function (e) { totals[e.p] = (totals[e.p] || 0) + e.a; });
    return Object.keys(totals).sort(function (a, b) { return totals[b] - totals[a]; });
  })();

  var state = { preset: "all", from: MIN_D, to: MAX_D, apps: {} };
  APPS.forEach(function (a) { state.apps[a] = true; });
  function appCount() { return APPS.filter(function (a) { return state.apps[a]; }).length; }

  function shiftDays(n) {
    var d = toDate(MAX_D); d.setDate(d.getDate() - n);
    return d.getFullYear()*10000 + (d.getMonth()+1)*100 + d.getDate();
  }
  var PRESETS = [
    { id:"1m",  short:"1M",  label:"Last month",   range:function(){ return [shiftDays(30), MAX_D]; } },
    { id:"3m",  short:"3M",  label:"Last 3 months",range:function(){ return [shiftDays(91), MAX_D]; } },
    { id:"6m",  short:"6M",  label:"Last 6 months",range:function(){ return [shiftDays(182), MAX_D]; } },
    { id:"1y",  short:"1Y",  label:"Last year",    range:function(){ return [shiftDays(365), MAX_D]; } },
    { id:"2y",  short:"2Y",  label:"Last 2 years", range:function(){ return [shiftDays(730), MAX_D]; } },
    { id:"ytd", short:"YTD", label:"This year",    range:function(){ return [Math.floor(MAX_D/10000)*10000 + 101, MAX_D]; } },
    { id:"all", short:"Max", label:"All time",     range:function(){ return [MIN_D, MAX_D]; } }
  ];


  function filtered() {
    return EVENTS.filter(function (e) {
      return e.d >= state.from && e.d <= state.to && state.apps[e.p];
    });
  }
  function filteredOrders(evs) {
    var seen = {}, out = [];
    evs.forEach(function (e) {
      if (e.o >= 0 && !seen[e.o]) { seen[e.o] = true; out.push(ORDERS[e.o]); }
    });
    return out;
  }

  // ---- chart builders ---------------------------------------------------
  function barList(host, rows, colorFor) {
    clear(host);
    if (!rows.length) { host.appendChild(el("p", "empty", "Nothing in this range.")); return; }
    var top = Math.max.apply(null, rows.map(function (r) { return r.value; })) || 1;
    var list = el("div", "barlist");
    rows.forEach(function (r, i) {
      var row = el("div", "barrow");
      row.tabIndex = 0;
      row.dataset.tipTitle = rupees(r.value);
      row.dataset.tipBody = r.label + (r.meta ? " · " + r.meta : "");
      row.appendChild(el("span", "barlabel", r.label));
      var track = el("span", "bartrack"), fill = el("span", "barfill");
      fill.style.width = Math.max(r.value / top * 100, 0.8) + "%";
      fill.style.background = colorFor ? colorFor(r, i) : "var(--accent)";
      track.appendChild(fill); row.appendChild(track);
      row.appendChild(el("span", "barvalue", rupees(r.value)));
      list.appendChild(row);
    });
    host.appendChild(list);
  }

  function stackedMonths(host, evs) {
    var legend = document.getElementById("legend");
    clear(host); clear(legend);
    if (!evs.length) { host.appendChild(el("p", "empty", "Nothing in this range.")); return; }

    var buckets = {}, cats = {};
    evs.forEach(function (e) {
      var k = monthKey(e.d);
      if (!buckets[k]) buckets[k] = { total: 0, count: 0, by: {} };
      buckets[k].total += e.a; buckets[k].count += 1;
      buckets[k].by[e.c] = (buckets[k].by[e.c] || 0) + e.a;
      cats[e.c] = true;
    });

    // Fill month gaps: a missing month is information, and drawing
    // non-adjacent months side by side would imply a continuity that isn't there.
    var keys = Object.keys(buckets).map(Number).sort(function (a,b) { return a-b; });
    var months = [], y = Math.floor(keys[0]/100), m = keys[0]%100;
    var endY = Math.floor(keys[keys.length-1]/100), endM = keys[keys.length-1]%100;
    while (y < endY || (y === endY && m <= endM)) {
      months.push(y*100 + m);
      if (++m > 12) { m = 1; y++; }
      if (months.length > 400) break;
    }

    var top = Math.max.apply(null, months.map(function (k) {
      return buckets[k] ? buckets[k].total : 0;
    })) || 1;
    var showTops = months.length <= 14;
    var wrap = el("div", "vbars");

    months.forEach(function (k) {
      var b = buckets[k], col = el("div", "vcol");
      col.tabIndex = 0;
      col.dataset.tipTitle = rupees(b ? b.total : 0);
      col.dataset.tipBody = monthLabel(k) + (b
        ? " · " + b.count + (b.count === 1 ? " order" : " orders") + " · avg " + rupees(b.total/b.count)
        : " · no data ingested");

      col.appendChild(el("span", "vtop", showTops && b ? rupees(b.total) : ""));
      col.appendChild(el("div", "vspacer"));
      var stack = el("div", "vstack" + (b ? "" : " nodata"));
      // A month with no ingested mail gets a hatched full-height marker, not a
      // flat bar -- otherwise "not fetched" is indistinguishable from "spent nothing".
      stack.style.height = (b ? (b.total / top * 100) : 100) + "%";
      if (b) {
        Object.keys(b.by).sort(function (x, z) { return b.by[z] - b.by[x]; })
          .forEach(function (cat) {
            var seg = el("div", "vseg");
            seg.style.height = (b.by[cat] / b.total * 100) + "%";
            seg.style.background = slotVar(cat);
            stack.appendChild(seg);
          });
      }
      col.appendChild(stack);
      col.appendChild(el("span", "vtick", monthLabel(k)));
      wrap.appendChild(col);
    });
    host.appendChild(wrap);

    // A legend is required whenever more than one series is drawn.
    var present = Object.keys(cats).sort(function (a,b) { return (CAT_SLOTS[a]||9)-(CAT_SLOTS[b]||9); });
    if (present.length > 1) {
      present.forEach(function (cat) {
        var s = el("span"), i = el("i");
        i.style.background = slotVar(cat);
        s.appendChild(i);
        s.appendChild(el("span", null, CAT_LABELS[cat] || cat));
        legend.appendChild(s);
      });
    }
  }

  function hourChart(host, orders) {
    clear(host);
    var timed = orders.filter(function (o) { return o.h >= 0; });
    if (!timed.length) {
      host.appendChild(el("p", "empty", "No itemised orders in this range."));
      return timed;
    }
    var counts = []; for (var i = 0; i < 24; i++) counts.push(0);
    timed.forEach(function (o) { counts[o.h] += 1; });
    var top = Math.max.apply(null, counts) || 1;
    var wrap = el("div", "hours");
    counts.forEach(function (n, h) {
      var late = (h >= 23 || h < 5);
      var col = el("div", "hcol" + (late ? " late" : ""));
      col.tabIndex = 0;
      var label = (h % 12 || 12) + (h < 12 ? "am" : "pm");
      col.dataset.tipTitle = n + (n === 1 ? " order" : " orders");
      col.dataset.tipBody = label + (late ? " · late night" : "");
      var w = el("span", "hbarwrap"), bar = el("span", "hbar");
      bar.style.height = (n ? Math.max(n / top * 100, 4) : 0) + "%";
      w.appendChild(bar); col.appendChild(w);
      col.appendChild(el("span", "htick", h % 6 === 0 ? String(h) : ""));
      wrap.appendChild(col);
    });
    host.appendChild(wrap);
    return timed;
  }

  function table(host, headers, rows, aligns) {
    clear(host);
    if (!rows.length) { host.appendChild(el("p", "empty", "Nothing in this range.")); return; }
    var wrap = el("div", "tablewrap"), t = el("table"), thead = el("thead"), htr = el("tr");
    headers.forEach(function (h, i) {
      htr.appendChild(el("th", aligns[i] === "right" ? "a-right" : null, h));
    });
    thead.appendChild(htr); t.appendChild(thead);
    var tb = el("tbody");
    rows.forEach(function (r) {
      var tr = el("tr");
      r.forEach(function (c, i) {
        var cls = aligns[i] === "right" ? "a-right" : "name";
        if (c && typeof c === "object" && c.code) {
          var td = el("td", cls);
          td.appendChild(el("code", null, c.code));
          tr.appendChild(td);
        } else tr.appendChild(el("td", cls, c));
      });
      tb.appendChild(tr);
    });
    t.appendChild(tb); wrap.appendChild(t); host.appendChild(wrap);
  }

  function statTile(label, value, note) {
    var d = el("div", "stat");
    d.appendChild(el("span", "statlabel", label));
    d.appendChild(el("span", "statvalue", value));
    if (note) d.appendChild(el("span", "statnote", note));
    return d;
  }

  // ---- monthly trend ----------------------------------------------------
  var METRICS = [
    { id:"spend",  label:"Total spend",   fmt:rupees, get:function(b){ return b.total; } },
    { id:"orders", label:"Orders",        fmt:function(n){ return Math.round(n) + ""; },
      get:function(b){ return b.count; } },
    { id:"avg",    label:"Avg order",     fmt:rupees,
      get:function(b){ return b.count ? b.total / b.count : 0; } },
    { id:"fees",   label:"Fees & tax",    fmt:rupees, get:function(b){ return b.fees; },
      itemisedOnly:true },
    { id:"saved",  label:"Coupon savings",fmt:rupees, get:function(b){ return b.saved; },
      itemisedOnly:true }
  ];
  var metricId = "spend";

  function monthBuckets(evs, orders) {
    var byMonth = {};
    function slot(k) {
      if (!byMonth[k]) byMonth[k] = { total:0, count:0, fees:0, saved:0, itemised:0 };
      return byMonth[k];
    }
    evs.forEach(function (e) {
      var b = slot(monthKey(e.d));
      b.total += e.a; b.count += 1;
    });
    orders.forEach(function (o) {
      var b = slot(monthKey(o.d));
      b.fees += o.pk + o.pf + o.df + o.tx;
      b.saved += o.disc;
      b.itemised += 1;
    });

    var keys = Object.keys(byMonth).map(Number).sort(function (a, c) { return a - c; });
    if (!keys.length) return [];
    // Walk every month between first and last so a gap stays visible as a gap.
    var out = [], y = Math.floor(keys[0]/100), m = keys[0]%100;
    var endY = Math.floor(keys[keys.length-1]/100), endM = keys[keys.length-1]%100;
    while (y < endY || (y === endY && m <= endM)) {
      var k = y*100 + m, b = byMonth[k];
      out.push({
        key:k, label:monthLabel(k),
        total: b ? b.total : 0, count: b ? b.count : 0,
        fees: b ? b.fees : 0, saved: b ? b.saved : 0,
        itemised: b ? b.itemised : 0, hasData: !!b
      });
      if (++m > 12) { m = 1; y++; }
      if (out.length > 400) break;
    }
    return out;
  }

  function niceMax(v) {
    if (v <= 0) return 1;
    var pow = Math.pow(10, Math.floor(Math.log10(v)));
    return Math.ceil(v / (pow / 2)) * (pow / 2);
  }

  var SVGNS = "http://www.w3.org/2000/svg";
  function svg(tag, attrs) {
    var n = document.createElementNS(SVGNS, tag);
    for (var k in attrs) if (attrs.hasOwnProperty(k)) n.setAttribute(k, attrs[k]);
    return n;
  }

  function trendChart(host, buckets, metric, showMA, showBars) {
    clear(host);
    if (!buckets.length) { host.appendChild(el("p", "empty", "Nothing in this range.")); return; }

    var W = 1000, padL = 58, padR = 34;
    var lineTop = 14, lineBot = 206;
    var volTop = 234, volBot = 292, labelY = 310;
    var H = showBars ? 320 : 250;
    if (!showBars) labelY = 236;

    var n = buckets.length;
    var plotW = W - padL - padR;
    var step = plotW / Math.max(n, 1);
    function cx(i) { return n === 1 ? padL + plotW / 2 : padL + (i + 0.5) * step; }

    var vals = buckets.map(function (b) { return metric.get(b); });
    var top = niceMax(Math.max.apply(null, vals.concat([0])));
    function cy(v) { return lineBot - (v / top) * (lineBot - lineTop); }

    var root = svg("svg", {
      class:"trendsvg", viewBox:"0 0 " + W + " " + H,
      preserveAspectRatio:"none", role:"img",
      "aria-label":"Monthly " + metric.label
    });

    // Shade months with no ingested mail so the dip is not read as low spend.
    buckets.forEach(function (b, i) {
      if (b.hasData) return;
      root.appendChild(svg("rect", { class:"gapband",
        x: padL + i * step, y: lineTop, width: step, height: (showBars ? volBot : lineBot) - lineTop }));
    });

    // Horizontal grid + y ticks
    for (var g = 0; g <= 4; g++) {
      var v = top * g / 4, y = cy(v);
      root.appendChild(svg("line", { class:"grid", x1:padL, y1:y, x2:W - padR, y2:y }));
      var t = svg("text", { class:"tick", x:padL - 8, y:y + 3, "text-anchor":"end" });
      t.textContent = metric.fmt(v);
      root.appendChild(t);
    }
    root.appendChild(svg("line", { class:"axis", x1:padL, y1:lineBot, x2:W - padR, y2:lineBot }));

    // Area + line
    var d = "", area = "";
    buckets.forEach(function (b, i) {
      var x = cx(i), y = cy(metric.get(b));
      d += (i ? " L" : "M") + x.toFixed(1) + " " + y.toFixed(1);
    });
    area = d + " L" + cx(n - 1).toFixed(1) + " " + lineBot + " L" + cx(0).toFixed(1) + " " + lineBot + " Z";
    root.appendChild(svg("path", { class:"area", d:area }));
    root.appendChild(svg("path", { class:"line", d:d }));

    // Trailing 3-month average
    if (showMA && n >= 3) {
      var md = "", drawn = 0;
      buckets.forEach(function (b, i) {
        if (i < 2) return;
        var avg = (metric.get(buckets[i]) + metric.get(buckets[i-1]) + metric.get(buckets[i-2])) / 3;
        md += (drawn++ ? " L" : "M") + cx(i).toFixed(1) + " " + cy(avg).toFixed(1);
      });
      if (md) root.appendChild(svg("path", { class:"ma", d:md }));
    }

    // Emphasise the latest point and label it directly.
    var lastX = cx(n - 1), lastY = cy(vals[n - 1]);
    root.appendChild(svg("circle", { class:"endpoint", cx:lastX, cy:lastY, r:4 }));
    var lbl = svg("text", { class:"endlabel", x:Math.min(lastX + 9, W - padR + 28), y:lastY - 9,
                            "text-anchor": lastX > W - padR - 60 ? "end" : "start" });
    lbl.textContent = metric.fmt(vals[n - 1]);
    root.appendChild(lbl);

    // Volume-style order-count panel, sharing the X axis rather than a second
    // Y axis: two scales on one frame invite correlations that aren't there.
    if (showBars) {
      var vTop = niceMax(Math.max.apply(null, buckets.map(function (b) { return b.count; }).concat([0])));
      root.appendChild(svg("line", { class:"axis", x1:padL, y1:volBot, x2:W - padR, y2:volBot }));
      buckets.forEach(function (b, i) {
        var h = vTop ? (b.count / vTop) * (volBot - volTop) : 0;
        root.appendChild(svg("rect", {
          class:"vol" + (b.hasData ? "" : " gap"),
          x: cx(i) - step * 0.3, y: volBot - h, width: Math.max(step * 0.6, 1), height: Math.max(h, b.count ? 1.5 : 0),
          rx: 2
        }));
      });
      var vt = svg("text", { class:"tick", x:padL - 8, y:volTop + 8, "text-anchor":"end" });
      vt.textContent = vTop + " orders";
      root.appendChild(vt);
    }

    // X labels, thinned so they never collide.
    var every = Math.ceil(n / 12);
    buckets.forEach(function (b, i) {
      if (i % every && i !== n - 1) return;
      var t = svg("text", { class:"tick", x:cx(i), y:labelY, "text-anchor":"middle" });
      t.textContent = b.label;
      root.appendChild(t);
    });

    // Crosshair + per-month hit bands. The band is the hit target, so the
    // pointer only has to be in the right column, not on the 2px line.
    var cross = svg("line", { class:"crosshair", x1:0, y1:lineTop, x2:0, y2:(showBars ? volBot : lineBot),
                              opacity:0 });
    root.appendChild(cross);
    buckets.forEach(function (b, i) {
      var hit = svg("rect", { class:"hit", x:padL + i * step, y:lineTop,
                              width:step, height:(showBars ? volBot : lineBot) - lineTop });
      hit.setAttribute("tabindex", "0");
      var parts = [b.label];
      if (b.hasData) {
        parts.push(b.count + (b.count === 1 ? " order" : " orders"));
        if (b.itemised) parts.push(b.itemised + " itemised");
      } else parts.push("no data ingested");
      hit.dataset.tipTitle = b.hasData ? metric.fmt(metric.get(b)) : "—";
      hit.dataset.tipBody = parts.join(" · ");
      hit.addEventListener("pointerenter", function () {
        cross.setAttribute("x1", cx(i)); cross.setAttribute("x2", cx(i));
        cross.setAttribute("opacity", 1);
      });
      hit.addEventListener("focus", function () {
        cross.setAttribute("x1", cx(i)); cross.setAttribute("x2", cx(i));
        cross.setAttribute("opacity", 1);
      });
      root.appendChild(hit);
    });
    root.addEventListener("pointerleave", function () { cross.setAttribute("opacity", 0); });

    host.appendChild(root);
  }

  // ---- render -----------------------------------------------------------
  function render() {
    var evs = filtered(), orders = filteredOrders(evs);
    var total = sum(evs, function (e) { return e.a; });
    var months = {}; evs.forEach(function (e) { months[monthKey(e.d)] = true; });
    var monthCount = Object.keys(months).length || 1;
    var amounts = evs.map(function (e) { return e.a; }).sort(function (a,b) { return a-b; });
    var median = amounts.length ? amounts[Math.floor(amounts.length/2)] : 0;

    document.getElementById("scope").textContent =
      evs.length + " of " + EVENTS.length + " transactions · " +
      isoOf(state.from) + " to " + isoOf(state.to) +
      (appCount() < APPS.length ? " · " + appCount() + " of " + APPS.length + " apps" : "");

    var stats = document.getElementById("stats"); clear(stats);
    stats.appendChild(statTile("Total spend", rupees(total),
      evs.length + (evs.length === 1 ? " transaction" : " transactions")));
    stats.appendChild(statTile("Per month", rupees(total / monthCount),
      (Math.round(evs.length / monthCount * 10) / 10) + " orders/mo"));
    stats.appendChild(statTile("Average ticket", rupees(evs.length ? total/evs.length : 0),
      "median " + rupees(median)));
    stats.appendChild(statTile("Largest single",
      rupees(amounts.length ? amounts[amounts.length-1] : 0)));

    var fees = sum(orders, function (o) { return o.pk + o.pf + o.df + o.tx; });
    var itemTotal = sum(orders, function (o) { return o.it; });
    var saved = sum(orders, function (o) { return o.disc; });
    var itemised = orders.length + " itemised";
    stats.appendChild(statTile("Convenience premium", pct(fees, itemTotal) + "%", itemised));
    stats.appendChild(statTile("Coupons saved", rupees(saved), itemised));

    var buckets = monthBuckets(evs, orders);
    var metric = METRICS.filter(function (m) { return m.id === metricId; })[0] || METRICS[0];
    trendChart(document.getElementById("trend"), buckets, metric,
               document.getElementById("showMA").checked,
               document.getElementById("showBars").checked);
    stackedMonths(document.getElementById("monthly"), evs);

    var gaps = buckets.filter(function (b) { return !b.hasData; })
      .map(function (b) { return b.label; });
    var cov = document.getElementById("coverage") || {style: {}};
    cov.textContent = gaps.length
      ? "No mail has been ingested for " + gaps.length + " month" +
        (gaps.length === 1 ? "" : "s") + " in this range (" + gaps.join(", ") +
        "), shown hatched. Those are gaps in collection, not months without spending."
      : "";
    cov.style.display = gaps.length ? "" : "none";

    var mrows = {};
    evs.forEach(function (e) {
      var k = monthKey(e.d);
      if (!mrows[k]) mrows[k] = { t:0, n:0 };
      mrows[k].t += e.a; mrows[k].n += 1;
    });
    table(document.getElementById("monthTable"), ["Month","Spend","Orders","Avg ticket"],
      Object.keys(mrows).map(Number).sort(function (a,b) { return a-b; }).map(function (k) {
        return [monthLabel(k), rupees(mrows[k].t), String(mrows[k].n), rupees(mrows[k].t/mrows[k].n)];
      }), ["left","right","right","right"]);

    // By app: a magnitude ranking, so one hue -- not categorical identity.
    var byApp = {};
    evs.forEach(function (e) {
      if (!byApp[e.p]) byApp[e.p] = { v:0, n:0 };
      byApp[e.p].v += e.a; byApp[e.p].n += 1;
    });
    barList(document.getElementById("apps"),
      Object.keys(byApp).map(function (p) {
        return { label:p, value:byApp[p].v,
                 meta:byApp[p].n + " orders · avg " + rupees(byApp[p].v/byApp[p].n) };
      }).sort(function (a,b) { return b.value - a.value; }),
      function () { return "var(--s2)"; });

    // By channel: categorical identity, fixed slot per category.
    var byCat = {};
    evs.forEach(function (e) {
      if (!byCat[e.c]) byCat[e.c] = { v:0, n:0 };
      byCat[e.c].v += e.a; byCat[e.c].n += 1;
    });
    barList(document.getElementById("categories"),
      Object.keys(byCat).map(function (c) {
        return { label: CAT_LABELS[c] || c, cat:c, value:byCat[c].v,
                 meta: byCat[c].n + " orders · " + pct(byCat[c].v, total) + "%" };
      }).sort(function (a,b) { return b.value - a.value; }),
      function (r) { return slotVar(r.cat); });

    var wd = [0,0,0,0,0,0,0], wdn = [0,0,0,0,0,0,0];
    evs.forEach(function (e) {
      var i = (toDate(e.d).getDay() + 6) % 7;
      wd[i] += e.a; wdn[i] += 1;
    });
    barList(document.getElementById("weekday"),
      WEEKDAYS.map(function (d, i) { return { label:d, value:wd[i], meta:wdn[i] + " orders" }; }),
      function () { return "var(--s3)"; });

    var feeRows = [
      { label:"Taxes",        value: sum(orders, function (o) { return o.tx; }) },
      { label:"Packaging",    value: sum(orders, function (o) { return o.pk; }) },
      { label:"Platform fee", value: sum(orders, function (o) { return o.pf; }) },
      { label:"Delivery fee", value: sum(orders, function (o) { return o.df; }) }
    ].filter(function (r) { return r.value > 0; });
    document.getElementById("feesLede").textContent = orders.length
      ? "Fees, packaging and tax came to " + rupees(fees) + " — " + pct(fees, itemTotal) +
        "% of the food value, averaging " + rupees(fees/orders.length) + " per order."
      : "No itemised receipts in this range.";
    barList(document.getElementById("fees"), feeRows, function () { return "var(--s1)"; });

    // The itemised sample stays small until the full receipt history is parsed.
    var caveatHost = document.getElementById("feesCaveat"); clear(caveatHost);
    if (orders.length < 10) {
      caveatHost.appendChild(el("p", "caveat",
        "Fee, coupon, dish and timing figures come only from itemised Swiggy receipts — " +
        orders.length + " in this range, too few to generalise from. Bank alerts carry an " +
        "amount but no breakdown. Connect the Gmail API and re-run to parse the full history."));
    }

    var byCode = {};
    orders.forEach(function (o) {
      if (o.disc <= 0) return;
      var c = o.cp || "(no code)";
      if (!byCode[c]) byCode[c] = { v:0, n:0 };
      byCode[c].v += o.disc; byCode[c].n += 1;
    });
    var discounted = orders.filter(function (o) { return o.disc > 0; }).length;
    document.getElementById("couponLede").textContent = orders.length
      ? rupees(saved) + " saved across " + discounted + " discounted order" +
        (discounted === 1 ? "" : "s") + " — " + pct(saved, itemTotal) + "% off gross food value."
      : "No itemised receipts in this range.";
    table(document.getElementById("couponTable"), ["Code","Total saved","Uses","Avg per use"],
      Object.keys(byCode).sort(function (a,b) { return byCode[b].v - byCode[a].v; }).map(function (c) {
        return [{code:c}, rupees(byCode[c].v), String(byCode[c].n), rupees(byCode[c].v/byCode[c].n)];
      }), ["left","right","right","right"]);

    var byM = {};
    evs.forEach(function (e) {
      if (!byM[e.m]) byM[e.m] = { v:0, n:0, last:0 };
      byM[e.m].v += e.a; byM[e.m].n += 1;
      if (e.d > byM[e.m].last) byM[e.m].last = e.d;
    });
    table(document.getElementById("merchantTable"),
      ["Merchant","Spend","Orders","Avg ticket","Last order"],
      Object.keys(byM).sort(function (a,b) { return byM[b].v - byM[a].v; }).slice(0,25).map(function (m) {
        return [m, rupees(byM[m].v), String(byM[m].n), rupees(byM[m].v/byM[m].n), isoOf(byM[m].last)];
      }), ["left","right","right","right","right"]);

    var timed = hourChart(document.getElementById("hours"), orders);
    var late = timed.filter(function (o) { return o.h >= 23 || o.h < 5; }).length;
    document.getElementById("hoursLede").textContent = timed.length
      ? late + " of " + timed.length + " timed orders were placed between 11pm and 5am (" +
        pct(late, timed.length) + "%). Only receipts carry a placement time, so this covers " +
        "itemised orders alone."
      : "Only receipts carry a placement time; none are in this range.";

    var byItem = {};
    orders.forEach(function (o) {
      o.items.forEach(function (it) {
        if (!byItem[it.n]) byItem[it.n] = { n:0, v:0 };
        byItem[it.n].n += it.q; byItem[it.n].v += it.p;
      });
    });
    table(document.getElementById("itemTable"), ["Item","Times","Spend"],
      Object.keys(byItem).sort(function (a,b) { return byItem[b].n - byItem[a].n; }).slice(0,20)
        .map(function (n) { return [n, String(byItem[n].n), rupees(byItem[n].v)]; }),
      ["left","right","right"]);

    var src = { matched:0, receipt_only:0, bank_only:0 };
    evs.forEach(function (e) { if (src[e.s] !== undefined) src[e.s] += 1; });
    table(document.getElementById("qualityTable"), ["Source","Count"], [
      ["Receipt matched to a bank debit", String(src.matched)],
      ["Receipt with no matching debit", String(src.receipt_only)],
      ["Bank debit with no receipt", String(src.bank_only)]
    ], ["left","right"]);
  }

  // ---- filter wiring ----------------------------------------------------
  var rangeBtn = document.getElementById("rangeBtn");
  var rangePanel = document.getElementById("rangePanel");
  var rangeLabel = document.getElementById("rangeLabel");
  var fromInput = document.getElementById("fromDate");
  var toInput = document.getElementById("toDate");

  function syncInputs() { fromInput.value = isoOf(state.from); toInput.value = isoOf(state.to); }
  function syncPresets() {
    var nodes = document.getElementById("rangePresets").querySelectorAll("button");
    Array.prototype.forEach.call(nodes, function (b) {
      b.setAttribute("aria-selected", b.dataset.preset === state.preset ? "true" : "false");
    });
  }
  function setRange(preset) {
    var p = null;
    PRESETS.forEach(function (x) { if (x.id === preset) p = x; });
    if (!p) return;
    var r = p.range();
    state.preset = preset;
    state.from = Math.max(r[0], MIN_D);
    state.to = r[1];
    rangeLabel.textContent = "Custom";
    syncPresets(); syncInputs(); render();
  }

  PRESETS.forEach(function (p) {
    var b = el("button", null, p.short);
    b.type = "button";
    b.dataset.preset = p.id;
    b.setAttribute("role", "tab");
    b.setAttribute("aria-selected", "false");
    b.title = p.label;
    b.addEventListener("click", function () { setRange(p.id); closePanel(); });
    document.getElementById("rangePresets").appendChild(b);
  });

  function openPanel() { rangePanel.hidden = false; rangeBtn.setAttribute("aria-expanded", "true"); }
  function closePanel() { rangePanel.hidden = true; rangeBtn.setAttribute("aria-expanded", "false"); }
  rangeBtn.addEventListener("click", function (e) {
    e.stopPropagation();
    if (rangePanel.hidden) openPanel(); else closePanel();
  });
  rangePanel.addEventListener("click", function (e) { e.stopPropagation(); });
  document.addEventListener("click", closePanel);
  document.addEventListener("keydown", function (e) { if (e.key === "Escape") closePanel(); });

  document.getElementById("applyCustom").addEventListener("click", function () {
    var f = Number(fromInput.value.replace(/-/g, ""));
    var t = Number(toInput.value.replace(/-/g, ""));
    if (!f || !t) return;
    if (f > t) { var tmp = f; f = t; t = tmp; }
    state.from = f; state.to = t; state.preset = "custom";
    rangeLabel.textContent = isoOf(f) + " → " + isoOf(t);
    syncPresets(); closePanel(); render();
  });

  var chipHost = document.getElementById("appChips");
  APPS.forEach(function (app) {
    var b = el("button", "chip");
    b.type = "button";
    b.setAttribute("aria-pressed", "true");
    b.appendChild(el("span", "dot"));
    b.appendChild(el("span", null, app));
    b.addEventListener("click", function () {
      // Turning off the last active app would strand the reader on an empty
      // dashboard, so that click selects everything again instead.
      if (state.apps[app]) {
        if (appCount() === 1) APPS.forEach(function (a) { state.apps[a] = true; });
        else state.apps[app] = false;
      } else state.apps[app] = true;
      syncChips(); render();
    });
    chipHost.appendChild(b);
  });
  function syncChips() {
    var nodes = chipHost.querySelectorAll(".chip");
    Array.prototype.forEach.call(nodes, function (b, i) {
      b.setAttribute("aria-pressed", state.apps[APPS[i]] ? "true" : "false");
    });
  }

  var tabHost = document.getElementById("metricTabs");
  METRICS.forEach(function (m) {
    var b = el("button", null, m.label);
    b.type = "button";
    b.dataset.metric = m.id;
    b.setAttribute("role", "tab");
    b.setAttribute("aria-selected", m.id === metricId ? "true" : "false");
    if (m.itemisedOnly) b.title = "From itemised receipts only";
    b.addEventListener("click", function () {
      metricId = m.id;
      Array.prototype.forEach.call(tabHost.querySelectorAll("button"), function (x) {
        x.setAttribute("aria-selected", x.dataset.metric === metricId ? "true" : "false");
      });
      render();
    });
    tabHost.appendChild(b);
  });
  document.getElementById("showMA").addEventListener("change", render);
  document.getElementById("showBars").addEventListener("change", render);

  document.getElementById("resetBtn").addEventListener("click", function () {
    APPS.forEach(function (a) { state.apps[a] = true; });
    syncChips(); setRange("all");
  });

  // ---- tooltip ----------------------------------------------------------
  var tip = document.getElementById("tip");
  function place(x, y) {
    var pad = 14, w = tip.offsetWidth, h = tip.offsetHeight;
    var left = x + pad, top = y + pad;
    if (left + w > window.innerWidth - 8) left = x - w - pad;
    if (top + h > window.innerHeight - 8) top = y - h - pad;
    tip.style.left = Math.max(8, left) + "px";
    tip.style.top = Math.max(8, top) + "px";
  }
  function showTip(node, x, y) {
    clear(tip);
    tip.appendChild(el("b", null, node.dataset.tipTitle));   // value leads
    if (node.dataset.tipBody) {
      tip.appendChild(document.createElement("br"));
      tip.appendChild(el("span", null, node.dataset.tipBody));
    }
    tip.classList.add("on");
    place(x, y);
  }
  function nearest(target) {
    return target && target.closest ? target.closest("[data-tip-title]") : null;
  }
  document.addEventListener("pointermove", function (e) {
    var node = nearest(e.target);
    if (!node) { tip.classList.remove("on"); return; }
    showTip(node, e.clientX, e.clientY);
  }, { passive: true });
  document.addEventListener("focusin", function (e) {
    var node = nearest(e.target);
    if (!node) { tip.classList.remove("on"); return; }
    var r = node.getBoundingClientRect();
    showTip(node, r.left + r.width / 2, r.top);
  });
  document.addEventListener("scroll", function () { tip.classList.remove("on"); }, { passive: true });

  // ---- boot -------------------------------------------------------------
  document.getElementById("metaThrough").textContent = isoOf(MAX_D);
  document.getElementById("metaGenerated").textContent = DATA.generated.replace("T", " ");
  fromInput.min = toInput.min = isoOf(MIN_D);
  fromInput.max = toInput.max = isoOf(MAX_D);
  setRange("all");
})();
"""
