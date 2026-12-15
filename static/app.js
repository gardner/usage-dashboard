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
  plus: "M5 12h14M12 5v14",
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
    usage:
      "Local OpenCode activity for Z.AI and Z.AI Coding Plan. The monthly tool allowance is separate from model use.",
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
  if (mins < 1440) return Math.floor(mins / 60) + "h " + (mins % 60) + "m";
  return Math.floor(mins / 1440) + "d " + Math.floor((mins % 1440) / 60) + "h";
};
let state = { pending: ids, sources: {} },
  days = 14,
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
const windowsFor = (k) =>
  (snapshot(k).value || []).map((w) => ({ ...w, expired: !!w.reset && w.reset <= now() }));
const pending = (k) => state.pending.includes(k);
const activity = () => state.sources.activity?.value;
const unavailable = (k) => !activity() || activity().errors.includes(k);
function drawCards() {
  $("#cards").innerHTML = ids
    .map((k) => {
      const src = snapshot(k),
        rows = windowsFor(k);
      const w = rows.filter((x) => !x.expired).sort((a, b) => a.left - b.left)[0];
      const manualEntry = k === "alibaba" && (src.manual || (!w && !pending(k)));
      const low = w && w.left <= 10;
      const info = manualEntry
        ? "Set balance"
        : pending(k)
          ? "Checking…"
          : rows.length
            ? "Refresh due"
            : "Unavailable";
      let label = w?.name.split(" · ").at(-1);
      if (src.failed) label = "Last known";
      if (src.manual) label = "Manual";
      let body;
      if (w) {
        body =
          '<div class="figure ' +
          (low ? "danger" : "") +
          '">' +
          html(quotaPct(k, w.left)) +
          "<small>left</small></div>" +
          bar(w.left) +
          '<div class="caption"><span>' +
          html(label) +
          '</span><span title="' +
          stamp(w.reset) +
          '">' +
          (w.reset ? icon("clock") + remaining(w.reset) : "No reset") +
          "</span></div>";
      } else {
        body =
          '<div class="figure action">' +
          (manualEntry ? icon("plus") : "") +
          (manualEntry && manual ? "Update balance" : info) +
          "</div>" +
          bar(0) +
          '<div class="caption">' +
          (manualEntry ? "Personal Token Plan" : pending(k) ? "Reading quota" : "View details") +
          "</div>";
      }
      return (
        '<button class="card ' +
        (low ? "exhausted" : "") +
        '" style="' +
        color(k) +
        '" data-detail="' +
        k +
        '"><div class="card-head"><span class="provider">' +
        mark(k) +
        "</span>" +
        icon("arrow") +
        "</div>" +
        body +
        "</button>"
      );
    })
    .join("");
}
function drawTable() {
  const filter = $("#filter").value;
  $("#limits").innerHTML = ids
    .filter((k) => !filter || k === filter)
    .map((k) => {
      const src = snapshot(k),
        rows = windowsFor(k);
      const status = src.manual ? "Manual" : src.failed ? "Stale" : "Live";
      const name =
        '<td><button class="provider" data-detail="' + k + '">' + mark(k) + "</button></td>";
      if (!rows.length)
        return (
          "<tr>" +
          name +
          '<td colspan="5"><button class="text-btn" data-detail="' +
          k +
          '">' +
          (k === "alibaba" && !pending(k)
            ? "Record console balance"
            : pending(k)
              ? "Checking quota…"
              : "No current data · View details") +
          "</button></td></tr>"
        );
      return rows
        .map(
          (w) =>
            '<tr style="' +
            color(k) +
            '">' +
            name +
            "<td>" +
            html(w.name) +
            '</td><td><div class="pair ' +
            (w.left <= 10 ? "danger" : "") +
            '">' +
            (w.expired ? "Expired" : bar(w.left) + html(quotaPct(k, w.left))) +
            "</div></td><td>" +
            remaining(w.reset) +
            "</td><td>" +
            stamp(w.reset) +
            '</td><td><span class="tag ' +
            (w.expired || status !== "Live" ? "saved" : "") +
            '" title="' +
            html(sourceName(k, src) + " · " + stamp(src.at)) +
            '">' +
            (w.expired ? "Expired" : status) +
            "</span></td></tr>",
        )
        .join("");
    })
    .join("");
}
for (const k of ids) $("#filter").add(new Option(providers[k].name, k));
$("#filter").onchange = drawTable;
const rowsFor = (k) => activity()?.daily[k].slice(-days) || [];
const tokens = (row) => row.input + row.output + (includeCache ? row.cache : 0);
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
  const totals = dates.map((_, i) => sum(metered.map((k) => values[k][i])));
  const all = sum(totals);
  const byProvider = Object.fromEntries(metered.map((k) => [k, sum(values[k])]));
  const step = Math.max(1, Math.max(...totals) / 4);
  const unit = 10 ** Math.floor(Math.log10(step));
  const max = 4 * unit * [1, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10].find((n) => n >= step / unit);
  $("#total").textContent = short(all);
  $("#total").title = fmt(all) + " tokens";
  $("#range-caption").textContent =
    dayLabel(dates[0]) + " – " + dayLabel(dates.at(-1)) + " · Local tokens";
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
      const blocks = metered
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
  function tooltip(el) {
    const i = +el.dataset.day,
      tip = $("#tooltip");
    tip.innerHTML =
      "<strong>" +
      dayLabel(dates[i]) +
      " · " +
      short(totals[i]) +
      "</strong>" +
      metered
        .map(
          (k) =>
            '<div class="row">' +
            key(k) +
            "<span>" +
            (unavailable(k) ? "—" : short(values[k][i])) +
            "</span></div>",
        )
        .join("");
    tip.hidden = false;
    const parent = $(".plot-col").getBoundingClientRect(),
      col = el.getBoundingClientRect();
    const x = col.left - parent.left + col.width / 2;
    tip.style.left =
      Math.max(0, Math.min(parent.width - tip.offsetWidth, x - tip.offsetWidth / 2)) + "px";
    tip.style.top = "16px";
  }
  document.querySelectorAll(".column").forEach((el) => {
    for (const name of ["pointerenter", "focus", "click"])
      el.addEventListener(name, () => tooltip(el));
    for (const name of ["pointerleave", "blur"])
      el.addEventListener(name, () => ($("#tooltip").hidden = true));
  });
  $("#legend").innerHTML = [...metered]
    .sort((a, b) => byProvider[b] - byProvider[a])
    .map(
      (k) =>
        '<button class="legend-row" data-detail="' +
        k +
        '" style="' +
        color(k) +
        '" title="' +
        fmt(byProvider[k]) +
        ' tokens"><div class="stat">' +
        key(k) +
        "<b>" +
        (unavailable(k) ? "—" : short(byProvider[k])) +
        "</b></div>" +
        bar(all ? (100 * byProvider[k]) / all : 0) +
        "</button>",
    )
    .join("");
  $("#agy-note").textContent = unavailable("agy")
    ? "Antigravity activity unavailable."
    : "Antigravity · " +
      sum(rowsFor("agy").map((x) => x.calls)) +
      " conversations. Token counts unavailable.";
}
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
    "<p>Cards show the lowest remaining percentage across each provider’s current limits. Expand a card or check the table for every window.</p>" +
    "<h3>Activity on this machine</h3><p>Daily totals use New Zealand calendar days, including today. Input includes cache writes. Output includes reported reasoning. Switch on cache reads to include reused input.</p>" +
    "<p>Quota percentages cover your account. Local counts can differ from the provider’s billing units or omit work done on another device.</p>" +
    "<h3>Data sources</h3><ul>" +
    ids
      .map((k) => "<li><b>" + providers[k].name + "</b> · " + providers[k].source + "</li>")
      .join("") +
    "</ul>" +
    "<p>Meter reads local counters and checks quotas while this tab is open. It never requests model completions. Bailian reports plan usage and reset times. Manual fallback entries stay in this browser.</p>";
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
  const src = snapshot(k),
    rows = windowsFor(k);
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
          '<div class="detail-window" style="' +
          color(k) +
          '"><div class="row"><b>' +
          html(w.name) +
          "</b><strong>" +
          (w.expired ? "Expired" : html(quotaPct(k, w.left)) + " left") +
          "</strong></div>" +
          bar(w.expired ? 0 : w.left) +
          '<div class="muted">' +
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
      ? "Updated " + clock(state.started) + '<span class="extra"> · Refreshes every 10 min</span>'
      : "Waiting for data";
  const failed = Object.entries(state.sources)
    .filter(([k, v]) => v.failed)
    .map(([k]) => providers[k]?.name || "Local history");
  if (activity()?.errors.length) failed.push("Local history incomplete");
  $("#notice").hidden = !failed.length;
  $("#notice").textContent = "Could not refresh all sources. " + failed.join(" · ");
  drawCards();
  drawTable();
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
    if (!refresh && !state.pending.length && now() - state.started > 600) {
      fetching = false;
      return load(true);
    }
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
    if (now() - state.started > 600) load();
    else if (!dialog.open) {
      drawCards();
      drawTable();
    }
  }
}, 30000);
document.addEventListener("visibilitychange", () => {
  if (!document.hidden) load();
});
load();
