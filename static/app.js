"use strict";
const $ = (selector) => document.querySelector(selector);
const html = (str) => String(str).replace(/[&<>"']/g, (x) => "&#" + x.charCodeAt(0) + ";");
const paths = {
  refresh: "M20 11a8 8 0 0 0-14-5L3 9m0-5v5h5M4 13a8 8 0 0 0 14 5l3-3m0 5v-5h-5",
  close: "M6 6l12 12M18 6 6 18",
  info: "M22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0M12 11v5M12 7.5v.3",
  arrow: "M9 6l6 6-6 6",
  moon: "M21 13A9 9 0 1 1 11 3a7 7 0 0 0 10 10Z",
  sun: "M17 12a5 5 0 1 1-10 0 5 5 0 1 1 10 0 M12 2v2m0 16v2M2 12h2m16 0h2M5 5l1.5 1.5m11 11L19 19M5 19l1.5-1.5m11-11L19 5",
  clock: "M22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0 M12 6v6l4 2",
};
const icon = (name) =>
  '<svg aria-hidden="true" viewBox="0 0 24 24"><path d="' + paths[name] + '"/></svg>';
document.querySelectorAll("[data-i]").forEach((el) => (el.innerHTML = icon(el.dataset.i)));
const providers = {
  codex: {
    name: "Codex",
    logo: "codex-color",
    source: "Codex app server",
    usage:
      "Local Codex sessions, including archived rollouts. Identical events copied across forks are counted once.",
  },
  claude: {
    name: "Claude",
    logo: "claude-color",
    source: "Claude Code /usage",
    usage:
      "Local Claude Code messages, including subagents. Repeated chunks of one response count once.",
  },
  agy: {
    name: "Antigravity",
    logo: "antigravity-color",
    source: "agy usage",
    usage:
      "Local conversations grouped by their last update. Step counts cover the lifetime of those conversations. Comparable token counts are unavailable.",
  },
  alibaba: {
    name: "Alibaba",
    logo: "alibabacloud-color",
    source: "Bailian CLI · Singapore",
    usage:
      "Local OpenCode activity across the Alibaba and Firmstead profiles. Bailian reports the percentage of the plan used across your account, independently of these local token counts.",
  },
  zai: {
    name: "Z.AI",
    logo: "zai",
    source: "Z.AI Coding Plan",
    usage: "Local OpenCode activity for Z.AI and Z.AI Coding Plan.",
  },
};
const ids = Object.keys(providers),
  metered = ids.filter((k) => k !== "agy");
const zone = "Pacific/Auckland",
  now = () => Date.now() / 1000;
const nz = (ts, opts) =>
  new Intl.DateTimeFormat("en-NZ", { timeZone: zone, ...opts }).format(ts * 1000);
const clock = (ts) =>
  nz(ts, { hour: "numeric", minute: "2-digit", hour12: true, timeZoneName: "short" })
    .replaceAll(".", "")
    .replace(/GMT\+13/, "NZDT")
    .replace(/GMT\+12/, "NZST");
const stamp = (ts) => (ts ? nz(ts, { day: "numeric", month: "short" }) + ", " + clock(ts) : "—");
const dayLabel = (iso) =>
  nz(new Date(iso + "T00:00:00Z").valueOf() / 1000, { day: "numeric", month: "short" });
const fmt = (x) => x.toLocaleString("en-NZ");
const short = (n) =>
  new Intl.NumberFormat("en-US", { notation: "compact", maximumFractionDigits: 1 }).format(n);
const pct = (n) => (n > 0 && n < 1 ? "<1" : Math.round(n)) + "%";
const sum = (a) => a.reduce((x, y) => x + y, 0);
const color = (k) => "--color:var(--" + k + ")";
const bar = (p) =>
  '<div class="track"><div class="fill" style="--pct:' +
  Math.min(100, Math.max(0, p)) +
  '%"></div></div>';
const mark = (k) =>
  '<img class="logo ' + k + '" alt="" src="/' + providers[k].logo + '.svg">' + providers[k].name;
const key = (k) =>
  '<span class="legend-key" style="' +
  color(k) +
  '"><i class="dot"></i>' +
  providers[k].name +
  "</span>";
const remaining = (ts) => {
  if (!ts) return "—";
  const mins = Math.ceil((ts - now()) / 60);
  if (mins <= 0) return "Refresh due";
  if (mins < 60) return mins + "m";
  const hours = Math.floor(mins / 60);
  if (hours < 24) return hours + "h" + (mins % 60 ? " " + (mins % 60) + "m" : "");
  return Math.floor(hours / 24) + "d" + (hours % 24 ? " " + (hours % 24) + "h" : "");
};
let state = { pending: ids, sources: {} },
  days = 30,
  includeCache = false,
  manual,
  openId,
  fetching = false;
try {
  const saved = JSON.parse(localStorage.getItem("meter.ali") || "null");
  if (
    saved &&
    [saved.used, saved.total, saved.at].every(Number.isFinite) &&
    saved.total > 0 &&
    saved.used >= 0 &&
    saved.used <= saved.total &&
    (saved.reset === null || Number.isFinite(saved.reset))
  )
    manual = saved;
} catch {}
function theme(mode) {
  document.documentElement.dataset.theme = mode;
  $("#theme").innerHTML = icon(mode === "dark" ? "sun" : "moon");
  localStorage.setItem("meter.theme", mode);
}
theme(localStorage.getItem("meter.theme") || "light");
$("#theme").onclick = () =>
  theme(document.documentElement.dataset.theme === "dark" ? "light" : "dark");
function snapshot(k) {
  const src = state.sources[k] || {};
  // Z.AI also reports tool-call limits. Keep the dashboard focused on inference.
  if (k === "zai" && src.value)
    return { ...src, value: src.value.filter((w) => !w.name.endsWith(" · tools")) };
  if (k !== "alibaba" || !manual) return src;
  const current = src.value?.some((w) => !w.reset || w.reset > now());
  // Prefer the provider. A newer manual reading can replace a stale snapshot.
  if (current && (!src.failed || src.at >= manual.at || (manual.reset && manual.reset <= now())))
    return src;
  return {
    ...src,
    manual: true,
    at: manual.at,
    value: [
      { name: "Plan cycle", left: 100 * (1 - manual.used / manual.total), reset: manual.reset },
    ],
  };
}
const sourceName = (k, src) => (src.manual ? "Manual entry" : providers[k].source);
const quotaPct = (k, value) =>
  k === "alibaba" ? fmt(Math.round(value * 10) / 10) + "%" : pct(value);
const pending = (k) => state.pending.includes(k);
const activity = () => state.sources.activity?.value;
const unavailable = (k) => !activity() || activity().errors.includes(k);
// Adapters put the period on either side of the model label.
// Only group explicit periods. A reset timestamp alone says nothing about duration.
const periods = ["Weekly", "Monthly", "Daily", "5-hour"];
const other = "Other limits";
const periodNames = new Map(periods.map((p) => [p.toLowerCase(), p]));
function groupWindows(src) {
  const groups = new Map();
  const at = now();
  for (const w of src.value || []) {
    const parts = w.name.split(" · ");
    const index = parts.findIndex((part) => periodNames.has(part.toLowerCase()));
    const period = index === -1 ? other : periodNames.get(parts[index].toLowerCase());
    if (index !== -1) parts.splice(index, 1);
    if (!groups.has(period)) groups.set(period, []);
    const label = parts.join(" · ");
    groups.get(period).push({
      ...w,
      label,
      expired: !!w.reset && w.reset <= at,
    });
  }
  // A shared weekly cap applies to every pool. A named cap only blocks its own pool.
  const exhausted = (groups.get("Weekly") || []).filter((w) => !w.expired && w.left === 0);
  for (const w of groups.get("5-hour") || []) {
    w.weeklyBlocked =
      !src.failed &&
      !w.expired &&
      exhausted.some((week) => !week.label || week.label.toLowerCase() === w.label.toLowerCase());
  }
  return groups;
}

function providerCell({ k, src }) {
  const status = src.manual
    ? "Manual"
    : src.failed && src.value
      ? "Stale"
      : pending(k)
        ? "Checking…"
        : "";
  const note = status ? `<span class="source-note">${status}</span>` : "";
  return `<th scope="row"><button class="provider" data-detail="${k}" title="${html(sourceName(k, src) + " · " + stamp(src.at))}">
    ${mark(k)} ${icon("arrow")}</button>${note}</th>`;
}

function quotaCell({ k, groups }, period) {
  const windows = groups.get(period);
  const cls = period === "5-hour" ? ' class="short-window"' : "";
  if (!windows) return `<td${cls}><span class="absent" title="No window reported">—</span></td>`;
  const values = windows
    .map((w) => {
      const label = w.label || (windows.length > 1 ? "Overall" : "");
      const caption = label ? `<span class="pool">${html(label)}</span>` : "";
      if (w.expired) return `<div class="reading expired">${caption}Expired</div>`;
      const reset = w.reset
        ? `<span class="countdown"><span>Resets in </span>${icon("clock")}${remaining(w.reset)}</span>`
        : "";
      const status = w.weeklyBlocked ? " weekly-blocked" : w.left <= 10 ? " low" : "";
      const note = w.weeklyBlocked ? '<span class="weekly-note">Weekly limit reached</span>' : "";
      return `<div class="reading${status}" title="${w.reset ? "Resets " + stamp(w.reset) : "Reset time unavailable"}">
      <div class="balance"><b>${html(quotaPct(k, w.left))}</b>${caption}${note}${reset}</div>
      ${bar(w.left)}</div>`;
    })
    .join("");
  return `<td${cls} style="${color(k)}">${values}</td>`;
}

function quotaTable(rows, columns) {
  const headers = columns
    .map((period) =>
      period === "5-hour"
        ? `<th scope="col" class="short-window">${icon("clock")} 5-hour</th>`
        : `<th scope="col">${period}</th>`,
    )
    .join("");
  const body = rows
    .map(
      (row) =>
        `<tr data-detail="${row.k}">${providerCell(row)}${columns.map((period) => quotaCell(row, period)).join("")}</tr>`,
    )
    .join("");
  const group = columns.length === 1 ? columns[0] : "All";
  return `<table aria-label="${group} quotas by provider" data-period="${group}"><thead><tr>
    <th scope="col">Provider</th>${headers}</tr></thead><tbody>${body}</tbody></table>`;
}

const compact = matchMedia("(max-width: 760px)");
function drawQuotas() {
  const filter = $("#filter").value;
  const all = ids.map((k) => {
    const src = snapshot(k);
    return { k, src, groups: groupWindows(src) };
  });
  const rows = all.filter((row) => !filter || row.k === filter);
  const columns = [...periods, other].filter((p) => all.some((row) => row.groups.has(p)));
  // Keep the comparison columns stable while filtering. On phones stack
  // periods vertically, leaving out providers that don't report that window.
  const batches = compact.matches
    ? columns.map((p) => [p])
    : columns.length > periods.length
      ? [periods, [other]]
      : [columns];
  const tables = batches
    .map((batch) => {
      const matching = rows.filter((row) => batch.some((p) => row.groups.has(p)));
      return matching.length ? quotaTable(matching, batch) : "";
    })
    .join("");
  const unavailable = rows
    .filter((row) => !row.groups.size)
    .map(({ k }) => {
      const label = pending(k)
        ? "Checking quota…"
        : k === "alibaba"
          ? "Set balance"
          : "Unavailable";
      return `<button class="missing" data-detail="${k}"><span class="provider">${mark(k)}</span>${label} ${icon("arrow")}</button>`;
    })
    .join("");
  const limits = $("#limits");
  const focus = limits.contains(document.activeElement) ? document.activeElement : null;
  const period = focus?.closest("table")?.dataset.period;
  limits.innerHTML = tables + unavailable;
  if (focus?.dataset.detail) {
    const table = limits.querySelector(`[data-period="${period}"]`) || limits;
    table
      .querySelector(`button[data-detail="${focus.dataset.detail}"]`)
      ?.focus({ preventScroll: true });
  }
}
for (const k of ids) $("#filter").add(new Option(providers[k].name, k));
$("#filter").onchange = drawQuotas;
compact.addEventListener("change", drawQuotas);
const rowsFor = (k) => activity()?.daily[k].slice(-days) || [];
const tokens = (row) => row.input + row.output + (includeCache ? row.cache : 0);
const calendarMode = () => $("#chart-layout").classList.contains("calendar");
const selected = new Set(metered);

function drawCalendar(dates, totals) {
  const peak = Math.max(...totals);
  // Calendar dates already correspond to NZ days. Calculate their weekday
  // independently of the viewer's time zone, with Monday in column one.
  const first = (new Date(dates[0] + "T00:00:00Z").getUTCDay() + 6) % 7;
  const headings = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
    .map((label) => `<span aria-hidden="true">${label}</span>`)
    .join("");
  const cells = dates
    .map((date, i) => {
      // More contrast at the low end keeps quieter days visible beside a large spike.
      const level = totals[i] ? Math.ceil(5 * Math.sqrt(totals[i] / peak)) : 0;
      const position = i === 0 ? ` style="grid-column-start:${first + 1}"` : "";
      const label = dayLabel(date);
      const number = Number(date.slice(-2));
      return `<button class="heat-day" data-day="${i}" data-date="${date}" data-level="${level}"${position}
      aria-label="${label}, ${fmt(totals[i])} tokens">${number === 1 ? label : number}</button>`;
    })
    .join("");
  const levels = Array.from({ length: 6 }, (_, i) => `<i data-level="${i}"></i>`).join("");
  $("#chart").innerHTML = `<div class="heat-grid">${headings}${cells}</div>
    <div class="heat-key" aria-hidden="true">Less ${levels} More</div>`;
  $("#peak").textContent = peak ? short(peak) : "—";
  $("#peak-day").textContent = peak ? " · " + dayLabel(dates[totals.indexOf(peak)]) : "";
}

function drawBars(dates, totals, values, active) {
  const step = Math.max(1, Math.max(...totals) / 4);
  const unit = 10 ** Math.floor(Math.log10(step));
  const max = 4 * unit * [1, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10].find((n) => n >= step / unit);
  const width = $("#chart").clientWidth;
  const stride = Math.max(1, Math.ceil((days * 42) / (width - 40)));
  const grid = Array.from(
    { length: 5 },
    (_, i) =>
      '<div class="gridline ' +
      (i ? "" : "base") +
      '" style="--y:' +
      i * 25 +
      '%"><span>' +
      short((max * i) / 4) +
      "</span></div>",
  ).join("");
  const bars = dates
    .map((date, i) => {
      const label =
        (days - i - 1) % stride === 0 ? '<span class="x-label">' + dayLabel(date) + "</span>" : "";
      const blocks = active
        .map((k) =>
          values[k][i] ? '<i style="' + color(k) + ";--v:" + values[k][i] + '"></i>' : "",
        )
        .join("");
      return (
        '<button class="column" data-day="' +
        i +
        '" aria-label="' +
        dayLabel(date) +
        ", " +
        fmt(totals[i]) +
        ' tokens"><div class="stack" style="--pct:' +
        (100 * totals[i]) / max +
        '%">' +
        blocks +
        "</div>" +
        label +
        "</button>"
      );
    })
    .join("");
  $("#chart").innerHTML =
    '<div class="graph">' + grid + '<div class="columns">' + bars + "</div></div>";
}

// Build the checkboxes once. A refresh or resize must preserve focus and choices.
$("#legend").innerHTML = metered
  .map(
    (k) =>
      `<label class="legend-row" style="${color(k)}">
    <span class="stat"><input type="checkbox" data-provider="${k}" aria-label="${providers[k].name}" disabled>
    <span class="legend-key">${providers[k].name}</span><b>—</b></span>${bar(0)}</label>`,
  )
  .join("");

function graph() {
  $("#tooltip").hidden = true;
  const data = activity();
  if (!data) {
    $("#chart").textContent = state.sources.activity?.failed
      ? "Local usage unavailable."
      : "Loading activity…";
    return;
  }
  const dates = data.dates.slice(-days);
  const values = Object.fromEntries(metered.map((k) => [k, rowsFor(k).map(tokens)]));
  const selectable = metered.filter((k) => !unavailable(k));
  const active = selectable.filter((k) => selected.has(k));
  const totals = dates.map((_, i) => sum(active.map((k) => values[k][i])));
  const all = sum(totals);
  $("#total").textContent = active.length ? short(all) : "—";
  $("#total").title = active.length ? fmt(all) + " tokens" : "";
  $("#range-caption").textContent = active.length
    ? dayLabel(dates[0]) + " – " + dayLabel(dates.at(-1)) + " · Local tokens"
    : "Local tokens";
  // The controls show each provider's share of available usage even when
  // unchecked. Calendar cells, tooltips and the total use the selection.
  const byProvider = Object.fromEntries(selectable.map((k) => [k, sum(values[k])]));
  const combined = sum(Object.values(byProvider));
  $("#select-all").textContent = active.length === selectable.length ? "Clear all" : "Select all";
  $("#select-all").disabled = !selectable.length;
  for (const input of document.querySelectorAll("#legend input")) {
    const k = input.dataset.provider;
    const row = input.closest("label");
    const value = byProvider[k];
    input.disabled = unavailable(k);
    input.checked = active.includes(k);
    row.classList.toggle("excluded", !input.checked);
    row.querySelector("b").textContent = input.disabled ? "—" : short(value);
    row.querySelector("b").title = input.disabled ? "Unavailable" : fmt(value) + " tokens";
    row
      .querySelector(".fill")
      .style.setProperty(
        "--pct",
        combined && !input.disabled ? (100 * value) / combined + "%" : "0%",
      );
  }
  if (!active.length) {
    $("#chart").innerHTML =
      `<div class="empty-chart">${selectable.length ? "Select a provider" : "No token data available"}</div>`;
    $("#peak").textContent = "—";
    $("#peak-day").textContent = "";
  } else if (calendarMode()) drawCalendar(dates, totals);
  else drawBars(dates, totals, values, active);

  function tooltip(el) {
    const i = +el.dataset.day,
      tip = $("#tooltip");
    tip.innerHTML =
      "<strong>" +
      dayLabel(dates[i]) +
      " · " +
      fmt(totals[i]) +
      " tokens" +
      "</strong>" +
      active
        .map((k) => '<div class="row">' + key(k) + "<span>" + fmt(values[k][i]) + "</span></div>")
        .join("");
    tip.hidden = false;
    const parent = $(".plot-col").getBoundingClientRect(),
      col = el.getBoundingClientRect();
    const x = col.left - parent.left + col.width / 2;
    tip.style.left =
      Math.max(0, Math.min(parent.width - tip.offsetWidth, x - tip.offsetWidth / 2)) + "px";
    const above = col.top - parent.top - tip.offsetHeight - 6;
    const below = col.bottom - parent.top + 6;
    tip.style.top = calendarMode() ? (above < -40 ? below : above) + "px" : "16px";
  }
  document.querySelectorAll("#chart [data-day]").forEach((el) => {
    for (const name of ["pointerenter", "focus", "click"])
      el.addEventListener(name, () => tooltip(el));
    for (const name of ["pointerleave", "blur"])
      el.addEventListener(name, () => ($("#tooltip").hidden = true));
  });
  $("#agy-note").textContent = unavailable("agy")
    ? "Antigravity activity unavailable."
    : "Antigravity · " +
      sum(rowsFor("agy").map((x) => x.calls)) +
      " conversations. Token counts unavailable.";
}
$("#chart").onkeydown = (e) => {
  if (e.key === "Escape") $("#tooltip").hidden = true;
};
$("#legend").onchange = (e) => {
  const k = e.target.dataset.provider;
  if (e.target.checked) selected.add(k);
  else selected.delete(k);
  graph();
};
$("#select-all").onclick = () => {
  const clear = metered.every((k) => unavailable(k) || selected.has(k));
  for (const k of metered) {
    if (clear) selected.delete(k);
    else selected.add(k);
  }
  graph();
};
$("#views").onclick = (e) => {
  if (!e.target.dataset.view) return;
  const calendar = e.target.dataset.view === "calendar";
  $("#chart-layout").classList.toggle("calendar", calendar);
  $("#ranges").hidden = calendar;
  document
    .querySelectorAll("[data-view]")
    .forEach((btn) => btn.setAttribute("aria-pressed", String(btn === e.target)));
  days = calendar ? 30 : Number($('#ranges [aria-pressed="true"]').dataset.range);
  graph();
};
$("#ranges").onclick = (e) => {
  if (!e.target.dataset.range) return;
  days = Number(e.target.dataset.range);
  document
    .querySelectorAll("[data-range]")
    .forEach((btn) => btn.setAttribute("aria-pressed", String(btn === e.target)));
  graph();
};
$("#cache").onchange = (e) => {
  includeCache = e.target.checked;
  graph();
};
new ResizeObserver(() => graph()).observe($("#chart"));
const dialog = $("#detail");
$("#close").onclick = () => dialog.close();
dialog.onclick = (e) => {
  const r = dialog.getBoundingClientRect();
  if (
    e.target === dialog &&
    (e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom)
  )
    dialog.close();
};
function showInfo() {
  openId = "info";
  $("#detail-title").textContent = "About these numbers";
  $("#detail-content").innerHTML =
    "<p>Each percentage shows the balance left in that window. A dash means the provider did not report a limit for that period. Select a provider to see exact reset times, sources and local counts.</p>" +
    "<h3>Activity on this machine</h3><p>Daily totals use New Zealand calendar days, including today. Select providers to combine their tokens in both views. The calendar covers 30 days. Its colour scale runs from zero to the busiest day for your selection. Hover, focus or tap a day for exact counts. Input includes cache writes. Output includes reported reasoning. Switch on cache reads to include reused input.</p>" +
    "<p>Quota percentages cover your account. Local counts can differ from the provider’s billing units or omit work done on another device.</p>" +
    "<h3>Data sources</h3><ul>" +
    ids
      .map((k) => "<li><b>" + providers[k].name + "</b> · " + providers[k].source + "</li>")
      .join("") +
    "</ul>" +
    "<p>Meter reads local counters and checks quotas every 15 minutes. It never requests model completions. Bailian reports plan usage and reset times. Manual fallback entries stay in this browser.</p>";
  if (!dialog.open) dialog.showModal();
}
$("#info").onclick = $("#about").onclick = showInfo;
const metric = (label, val) =>
  '<div class="metric"><span>' + label + "</span><b>" + fmt(val) + "</b></div>";
function alibabaDetails(src, rows) {
  if (pending("alibaba") && !rows.length) return "<p>Checking the Personal Token Plan…</p>";
  if (src.failed || src.manual || !rows.some((w) => !w.expired)) return creditEditor();
  return '<p><a href="https://modelstudio.console.alibabacloud.com/ap-southeast-1/subscription/token-plan/personal/usage-detail" target="_blank" rel="noreferrer">View credit totals in the Alibaba console ↗</a></p>';
}
function creditEditor() {
  return (
    '<h3>Manual fallback</h3><p>Copy used and total credits from the <a href="https://modelstudio.console.alibabacloud.com/ap-southeast-1/subscription/token-plan/personal/usage-detail" target="_blank" rel="noreferrer">Alibaba usage console ↗</a>. For a percentage, use 100 as the total. Saved in this browser only.</p>' +
    '<form id="credit-form"><div class="row"><label>Used credits<input name="used" type="number" required min="0" step="any" value="' +
    html(manual?.used ?? "") +
    '"></label>' +
    '<label>Total credits<input name="total" type="number" required min="0.000001" step="any" value="' +
    html(manual?.total ?? "") +
    '"></label></div>' +
    '<label>Reset date and time in NZ (optional)<input type="datetime-local" name="resetAt" value="' +
    html(manual?.date || "") +
    '"></label>' +
    '<div class="row"><button class="primary">Save balance</button>' +
    (manual ? '<button type="button" class="text-btn" id="clear">Clear entry</button>' : "") +
    "</div></form>"
  );
}
function toNZ(date) {
  if (!date) return null;
  // Reconstruct local wall time independently of the browser timezone.
  const approx = Date.parse(date + "Z");
  for (const offset of [13, 12]) {
    const guess = approx / 1000 - offset * 3600;
    const parts = new Intl.DateTimeFormat("en-CA", {
      timeZone: zone,
      year: "numeric",
      month: "2-digit",
      day: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
      hourCycle: "h23",
    }).formatToParts(guess * 1000);
    const val = Object.fromEntries(parts.map((p) => [p.type, p.value]));
    if ([val.year, val.month, val.day].join("-") + "T" + val.hour + ":" + val.minute === date)
      return guess;
  }
  return NaN;
}
function editBalance(e) {
  e.preventDefault();
  const f = e.target.elements;
  const used = +f.used.value,
    total = +f.total.value,
    date = f.resetAt.value,
    reset = toNZ(date);
  f.used.setCustomValidity(used > total ? "Used credits exceed the total." : "");
  f.resetAt.setCustomValidity(
    date && !(reset > now()) ? "Enter a valid future New Zealand time." : "",
  );
  if (!e.target.reportValidity()) return;
  manual = { used, total, date, reset, at: Math.floor(now()) };
  localStorage.setItem("meter.ali", JSON.stringify(manual));
  dialog.close();
  render();
}
function showProvider(k) {
  openId = k;
  const src = snapshot(k);
  const groups = groupWindows(src);
  const rows = [...periods, other].flatMap((period) => groups.get(period) || []);
  $("#detail-title").innerHTML = '<span class="provider">' + mark(k) + "</span>";
  const counts = rowsFor(k);
  const count = (field) => sum(counts.map((r) => r[field]));
  const usage = unavailable(k)
    ? "<p>Local data unavailable</p>"
    : k === "agy"
      ? metric("Conversations updated", count("calls")) +
        metric("Steps in those conversations", count("steps"))
      : metric("Input incl. cache writes", count("input")) +
        metric("Output", count("output")) +
        metric("Cache reads", count("cache")) +
        metric("Recorded responses", count("calls"));
  $("#detail-content").innerHTML =
    (src.failed
      ? '<div class="alert">' +
        (src.loginRequired
          ? "Sign in to Bailian on the Meter host and refresh."
          : "Could not refresh. Check the provider connection.") +
        (src.manual ? " Showing your manual entry." : src.at ? " Showing the last reading." : "") +
        "</div>"
      : "") +
    "<p>" +
    sourceName(k, src) +
    (src.at ? " · " + stamp(src.at) : "") +
    "</p>" +
    rows
      .map(
        (w) =>
          `<div class="detail-window${w.weeklyBlocked ? " weekly-blocked" : ""}" style="` +
          color(k) +
          '"><div class="row"><b>' +
          html(w.name) +
          "</b><strong>" +
          (w.expired ? "Expired" : html(quotaPct(k, w.left)) + " left") +
          "</strong></div>" +
          bar(w.expired ? 0 : w.left) +
          '<div class="muted">' +
          (w.weeklyBlocked ? "Weekly limit reached · " : "") +
          (k === "alibaba" && !w.expired ? html(quotaPct(k, 100 - w.left)) + " used · " : "") +
          (w.total ? fmt(w.remaining) + " of " + fmt(w.total) + " left · " : "") +
          (w.reset ? "Resets " + stamp(w.reset) : "Reset time unavailable") +
          "</div></div>",
      )
      .join("") +
    (k === "alibaba" ? alibabaDetails(src, rows) : "") +
    "<h3>Local activity · " +
    days +
    " days</h3>" +
    usage +
    "<p>" +
    providers[k].usage +
    "</p>";
  if ($("#credit-form")) {
    $("#credit-form").onsubmit = editBalance;
    $("#credit-form").oninput = (e) => {
      for (const i of $("#credit-form").querySelectorAll("input")) i.setCustomValidity("");
    };
    if ($("#clear"))
      $("#clear").onclick = () => {
        localStorage.removeItem("meter.ali");
        manual = null;
        dialog.close();
        render();
      };
  }
  if (!dialog.open) dialog.showModal();
}
document.addEventListener("click", (e) => {
  const detail = e.target.closest("[data-detail]");
  if (detail) showProvider(detail.dataset.detail);
});
function render() {
  $("#clock").textContent = clock(now());
  const updating = state.pending.length > 0;
  $("#refresh").disabled = updating;
  $("#updated").innerHTML = updating
    ? "Updating usage…"
    : state.started
      ? "Updated " + clock(state.started) + '<span class="extra"> · Refreshes every 15 min</span>'
      : "Waiting for data";
  const failed = Object.entries(state.sources)
    .filter(([k, v]) => v.failed)
    .map(([k]) => providers[k]?.name || "Local history");
  if (activity()?.errors.length) failed.push("Local history incomplete");
  $("#notice").hidden = !failed.length;
  $("#notice").textContent = "Could not refresh all sources. " + failed.join(" · ");
  drawQuotas();
  graph();
  if (dialog.open && openId !== "info" && !$("#credit-form")?.contains(document.activeElement))
    showProvider(openId);
}
async function load(refresh = false) {
  if (fetching) return;
  fetching = true;
  try {
    const response = await fetch(refresh ? "/api/refresh" : "/api/state", {
      method: refresh ? "POST" : "GET",
      headers: { "X-Meter": "local" },
    });
    if (!response.ok) throw Error();
    state = await response.json();
    render();
    if (state.pending.length) setTimeout(() => load(), 1000);
    else if (refresh && now() - state.started < 30)
      $("#updated").textContent = "Recently updated · " + clock(state.started);
  } catch {
    $("#notice").textContent = "Cannot reach Meter. Check that the local dashboard is running.";
    $("#notice").hidden = false;
    $("#refresh").disabled = false;
  } finally {
    fetching = false;
  }
}
$("#refresh").onclick = () => load(true);
setInterval(() => {
  if (!document.hidden) {
    $("#clock").textContent = clock(now());
    if (now() - state.started >= 15 * 60) load();
    else if (!dialog.open) {
      drawQuotas();
    }
  }
}, 30000);
document.addEventListener("visibilitychange", () => {
  if (!document.hidden) load();
});
load();
