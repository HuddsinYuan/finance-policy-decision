"use strict";
const $ = (s) => document.querySelector(s),
  root = $("#root"),
  dlg = $("#popup");
const paths = {
  moon: "M21 13a9 9 0 0 1-10-10A9 9 0 1 0 21 13Z",
  sun: "M17 12a5 5 0 1 1-10 0 5 5 0 0 1 10 0M12 1v2m0 18v2M1 12h2m18 0h2M4 4l1.5 1.5m13 13L20 20M4 20l1.5-1.5m13-13L20 4",
  lock: "M6 10h12a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2v-8a2 2 0 0 1 2-2M7 10V7a5 5 0 0 1 10 0v3M12 15v2",
  go: "m9 6 6 6-6 6",
  shield: "m12 2 9 4v6c0 4-5 8-9 10-4-2-9-6-9-10V6l9-4Zm-4 10 3 3 5-6",
  arrow: "M4 12h16m-6-6 6 6-6 6",
  up: "M3 17C12 17 10 7 20 7m-3-3 3 3-3 3",
  history: "M3 10a9 9 0 1 1 2 8M3 4v6h6M12 7v5l3 2",
};
const icon = (name) =>
  `<svg class="ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${paths[name]}"/></svg>`;
const esc = (x) =>
  String(x ?? "").replace(
    /[&<>"']/g,
    (c) =>
      ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[
        c
      ],
  );
const ext = (url, title) =>
  /^https:\/\//.test(url)
    ? `<a href="${esc(url)}" target="_blank" rel="noreferrer noopener">${esc(title)} ↗</a>`
    : esc(title);
const fmt = (x, n = 2) =>
  x == null
    ? "—"
    : Number(x).toLocaleString("zh-CN", {
        maximumFractionDigits: n,
        minimumFractionDigits: n,
      });
const pct = (x) =>
  `<span class="${x >= 0 ? "up" : "down"} strong">${x > 0 ? "+" : ""}${fmt(x)}%</span>`;
const money = (x) => "¥" + fmt(x, 0),
  pages = {
    home: "总览",
    family: "家庭",
    replay: "推演",
    market: "市场",
    weekly: "周报",
    lab: "复盘",
    library: "资料库",
  };
const onHost = location.hostname === "127.0.0.1";
const experiments = ["replay", "exposure", "portfolios"];
const publicRoutes = ["market", "weekly", "lab", "library", ...experiments];
function publicRoute() {
  const route = location.pathname.slice(1);
  return publicRoutes.includes(route) ? route : "home";
}
let state,
  priv,
  token = onHost ? location.hash.slice(1) : "",
  page = "home",
  scenario = "replay",
  code = "VT",
  span = 52,
  chosen,
  filter = "全部",
  lastUse = Date.now(),
  theme =
    localStorage.getItem("theme") ||
    (matchMedia("(prefers-color-scheme:dark)").matches ? "dark" : "light");
// Only public page names may enter the URL or browser history.
if (location.hash) history.replaceState(null, "", "/");
setRoute(token ? "family" : publicRoute());
document.documentElement.dataset.theme = theme;
const act = (key, text, css = "pill") =>
  `<button data-act="${key}" class="${css}">${text}</button>`;
const go = (key, text) =>
  `<button class="textlink" data-page="${key}">${text}${icon("go")}</button>`;
const section = (title, button = "") =>
  `<div class="row section"><h2>${title}</h2>${button}</div>`;
const pill = (x) => `<span class="ticker">${esc(x)}</span>`;
const summary = (label, num, sub = "") =>
  `<div class="card portrait"><div class="muted">${label}</div><div class="metric">${num}</div><small>${sub}</small></div>`;
const item = (label, body) =>
  `<div class="item"><h3>${esc(label)}</h3><p class="wraptext">${esc(body)}</p></div>`;
const heading = (title, sub, more = "") =>
  `<div class="heading"><div><div class="eyebrow">${esc(sub)}</div><h1>${title}</h1></div>${more}</div>`;
const table = (headers, rows) =>
  `<div class="scroll"><table><thead><tr>${headers.map((t) => `<th>${esc(t)}</th>`).join("")}</tr></thead><tbody>${rows.map((r) => `<tr>${r.map((x) => `<td>${x}</td>`).join("")}</tr>`).join("")}</tbody></table></div>`;
function notify(t) {
  $("#notice").textContent = t;
  setTimeout(() => {
    $("#notice").textContent = "";
  }, 4000);
}
function popup(content) {
  $("#dialogBody").innerHTML = content;
  if (!dlg.open) dlg.showModal();
  dlg.scrollTop = 0;
}
async function request(path, body) {
  const opt = { headers: {} };
  if (token && path !== "research")
    opt.headers.Authorization = "Bearer " + token;
  if (body) {
    opt.method = "POST";
    opt.headers["Content-Type"] = "application/json";
    opt.body = JSON.stringify(body);
  }
  const r = await fetch("/api/" + path, opt),
    data = await r.json();
  if (!r.ok) throw new Error(data.error || "请通过本机快捷方式重新解锁");
  return data;
}
const wave = () =>
  `<svg class="wave" viewBox="0 0 430 180" preserveAspectRatio="none" aria-hidden="true">${Array.from({ length: 32 }, (_, i) => `<path d="M-20 ${112 + i * 2} C80 ${42 + i * 4},180 ${270 - i * 2},305 ${108 - i * 1.8} S450 ${75 + i * 4} 490 ${44 + i * 4}" stroke="white" stroke-opacity="${0.12 + i * 0.006}" stroke-width=".95" fill="none"/>`).join("")}</svg>`;
const periods = [
  [13, "3 个月"],
  [26, "半年"],
  [52, "1 年"],
  [156, "3 年"],
  [260, "5 年"],
];
let comparison = "";
const quoteUnit = (r) =>
  r.code === "2800" ? "HKD" : r.code === "510300" ? "CNY" : "USD";
const quote = (v) => fmt(v, v < 10 ? 3 : 2);
const weekMs = 7 * 86400000;
const weekDistance = (a, b) => (Date.parse(b) - Date.parse(a)) / weekMs;
const signed = (v, n = 2) => (v > 0 ? "+" : "") + fmt(v, n) + "%";
function plotSeries(rows, primary, peer, weeks) {
  const asset = rows.find((r) => r.code === primary) || rows[0];
  if (!asset) return null;
  const other = rows.find((r) => r.code === peer && r !== asset);
  const end = asset.data.at(-1)?.[0];
  const byWeek = new Map(other?.data);
  // Use calendar time. Holidays must neither move the start nor create a synthetic close.
  const points = asset.data.filter(
    ([date]) =>
      weekDistance(date, end) <= weeks && (!other || byWeek.has(date)),
  );
  const first = points[0]?.[0],
    last = points.at(-1)?.[0];
  const elapsed = points.length ? weekDistance(first, last) : 0;
  const series = [asset, other].filter(Boolean).map((row, k) => {
    const prices = points.map(([date, v]) => (k ? byWeek.get(date) : v));
    const moves = prices.map((v) => (v / prices[0] - 1) * 100);
    return {
      row,
      prices,
      values: other ? moves : prices,
      change: moves.at(-1),
    };
  });
  return { asset, other, points, first, last, elapsed, series };
}
function selectedPlot() {
  return plotSeries(state.market.rows, code, comparison, span);
}
function linePath(pts, dates) {
  return pts
    .map(
      ([x, y], i) =>
        (i && weekDistance(dates[i - 1][0], dates[i][0]) === 1 ? "L" : "M") +
        x.toFixed(2) +
        " " +
        y.toFixed(2),
    )
    .join(" ");
}
function spark(r) {
  const data = r.data.filter(([t]) => weekDistance(t, r.week) <= 25);
  if (data.length < 2) return "";
  const vals = data.map((v) => v[1]),
    min = Math.min(...vals),
    range = Math.max(...vals) - min;
  const pts = data.map(([t, v]) => [
    1 + (78 * weekDistance(data[0][0], t)) / weekDistance(data[0][0], r.week),
    range ? 27 - (24 * (v - min)) / range : 15,
  ]);
  return `<svg class="mini-trend" aria-hidden="true" viewBox="0 0 80 30" preserveAspectRatio="none"><path d="${linePath(pts, data)}" stroke="currentColor" fill="none" stroke-width="1.6" stroke-linejoin="round" stroke-linecap="round"/></svg>`;
}
function draw() {
  const el = $("#plot");
  if (!el || !state) return;
  const m = selectedPlot();
  if (!m || m.points.length < 2) return;
  const { points, series, other, first, elapsed } = m;
  const w = el.clientWidth,
    h = el.clientHeight;
  if (!w || !h) return;
  const vs = series.flatMap((s) => s.values);
  const max = Math.max(...vs),
    min = Math.min(...vs);
  const pad = (max - min || Math.max(1, Math.abs(max) * 0.05)) * 0.085;
  const hi = max + pad,
    lo = min - pad;
  const endX =
      w - (other ? 55 : Math.max(48, fmt(hi, hi < 10 ? 3 : 1).length * 7 + 9)),
    bottom = h - 31;
  const x = (t) => 5 + ((endX - 5) * weekDistance(first, t)) / elapsed;
  const y = (v) => 5 + ((bottom - 6) * (hi - v)) / (hi - lo);
  const digits = other ? 1 : max < 10 ? 3 : 1;
  const coords = series.map((s) =>
    s.values.map((v, i) => [x(points[i][0]), y(v)]),
  );
  const axis = Array.from({ length: 5 }, (_, i) => {
    const value = hi - ((hi - lo) * i) / 4,
      yy = y(value);
    return `<path d="M5 ${yy}H${endX}" class="quote-grid"/><text x="${w - 1}" y="${yy + 4}" text-anchor="end">${fmt(value, digits)}${other ? "%" : ""}</text>`;
  }).join("");
  const tickCount = Math.min(
    points.length,
    Math.max(2, Math.min(7, Math.floor(endX / 69))),
  );
  const ticks = Array.from({ length: tickCount }, (_, i) => {
    const j = Math.round(((points.length - 1) * i) / (tickCount - 1));
    const t = points[j][0];
    return `<text x="${x(t)}" y="${h - 5}" text-anchor="${i === 0 ? "start" : i === tickCount - 1 ? "end" : "middle"}">${elapsed > 60 ? t.slice(2, 7).replace("-", "/") : t.slice(5).replace("-", "/")}</text>`;
  }).join("");
  const curves = coords
    .map((pts, i) => {
      const d = linePath(pts, points);
      const [ex, ey] = pts.at(-1),
        color = i ? "var(--peer)" : "var(--blue)";
      const fill =
        !other && points.length === elapsed + 1
          ? `<path d="${d} L${ex} ${bottom} L5 ${bottom} Z" fill="url(#priceTint)"/>`
          : "";
      return `${fill}<path d="${d}" stroke="${color}" stroke-width="${i ? 2.2 : 2.65}" stroke-linecap="round" stroke-linejoin="round" fill="none" ${i ? 'stroke-dasharray="6 5"' : ""}/><circle cx="${ex}" cy="${ey}" fill="${color}" r="5" stroke="var(--paper)" stroke-width="2"/>`;
    })
    .reverse()
    .join("");
  const zero = other
    ? `<path d="M5 ${y(0)}H${endX}" stroke="var(--muted)" stroke-opacity=".6" stroke-dasharray="3 3"/>`
    : "";
  el.innerHTML = `<svg aria-hidden="true" viewBox="0 0 ${w} ${h}"><defs><linearGradient id="priceTint" x2="0" y2="1"><stop stop-color="var(--blue)" stop-opacity=".18"/><stop offset="1" stop-color="var(--blue)" stop-opacity=".01"/></linearGradient></defs>${axis}${ticks}${zero}${curves}</svg><div class="cursor" hidden></div>${series.map(() => '<div class="point" hidden></div>').join("")}<output class="hover" hidden aria-live="off"></output>`;
  const label = el.querySelector("output"),
    cursor = el.querySelector(".cursor");
  const dots = [...el.querySelectorAll(".point")];
  let index = points.length - 1;
  let shown = -1;
  function show(i, visible = true) {
    index = Math.min(Math.max(i, 0), points.length - 1);
    if (visible && shown === index) return;
    shown = visible ? index : -1;
    const px = coords[0][index][0];
    label.textContent = points[index][0] + " 当周";
    series.forEach((s, k) => {
      const row = document.createElement("span");
      row.textContent =
        s.row.code +
        "   " +
        (other
          ? signed(s.values[index])
          : quote(s.prices[index]) + " " + quoteUnit(s.row));
      label.append(row);
      dots[k].style.left = px + "px";
      dots[k].style.top = coords[k][index][1] + "px";
    });
    el.setAttribute("aria-valuenow", String(index));
    el.setAttribute(
      "aria-valuetext",
      [
        points[index][0] + " 当周",
        ...Array.from(label.children, (t) => t.textContent),
      ].join("，"),
    );
    for (const t of [cursor, label, ...dots]) t.hidden = !visible;
    cursor.style.left = px + "px";
    if (visible)
      label.style.left =
        Math.max(
          0,
          Math.min(
            w - label.offsetWidth,
            px + (px > w * 0.55 ? -label.offsetWidth - 12 : 12),
          ),
        ) + "px";
  }
  const locate = (e) => {
    const pos = e.clientX - el.getBoundingClientRect().left;
    show(
      coords[0].reduce(
        (best, p, j, pts) =>
          Math.abs(p[0] - pos) < Math.abs(pts[best][0] - pos) ? j : best,
        0,
      ),
    );
  };
  el.onpointermove = el.onpointerdown = locate;
  el.onfocus = (e) => {
    if (e.target.matches(":focus-visible")) show(index);
  };
  el.onpointerleave = (e) => {
    if (e.pointerType === "mouse") show(points.length - 1, false);
  };
  el.onblur = el.onpointercancel = () => show(points.length - 1, false);
  el.onkeydown = (e) => {
    const next = {
      ArrowLeft: index - 1,
      ArrowRight: index + 1,
      ArrowUp: index + 1,
      ArrowDown: index - 1,
      Home: 0,
      End: points.length - 1,
    }[e.key];
    if (typeof next === "number") {
      e.preventDefault();
      show(next);
    }
  };
  for (const link of document.querySelectorAll("[data-quote-point]")) {
    link.onclick = () => {
      show(Number(link.dataset.quotePoint));
      el.focus({ preventScroll: true });
    };
  }
  show(index, false);
}
function chart(m) {
  const { asset: r, other, series, points, elapsed, first, last } = m;
  const picker = (label, peer = false) => {
    const selected = peer ? other : r;
    return `<label class="asset-picker ${peer ? "compare-picker" : ""}"><span>${esc(selected?.name || "＋ 对比")}</span>${selected ? icon("go") : ""}<select aria-label="${label}" id="${peer ? "compare-asset" : "main-asset"}">${peer ? '<option value="">不对比</option>' : ""}${state.market.rows
      .filter((v) => !peer || v !== r)
      .map(
        (v) =>
          `<option value="${esc(v.code)}" ${v === selected ? "selected" : ""}>${esc(v.name)} (${esc(v.code)})</option>`,
      )
      .join("")}</select></label>`;
  };
  const periodsMenu = `<div class="seg period" role="group" aria-label="观察区间">${periods.map(([n, t]) => `<button data-act="span-${n}" aria-pressed="${n === span}" class="${n === span ? "active" : ""}">${t}</button>`).join("")}</div>`;
  const selectors = `<div class="quote-controls"><div class="quote-pair">${picker("主标的")}${state.market.rows.length > 1 ? picker("对比标的", true) : ""}</div>${periodsMenu}</div>`;
  if (points.length < 2)
    return (
      selectors +
      '<p class="copy" role="status">这个区间没有足够的共同周线。请扩大区间或更换标的。</p>'
    );
  const changes = series
    .map(
      (s, i) =>
        `<span class="asset-return ${i ? "second" : ""}">${other ? `<b>${esc(s.row.code)} · ${quoteUnit(s.row)}</b>` : ""}${pct(s.change)}</span>`,
    )
    .join("");
  const stale = series
    .filter((s) => s.row.stale)
    .map((s) => s.row.code)
    .join("、");
  const gaps = elapsed + 1 - points.length;
  const incomplete = elapsed < span || series.some((s) => s.row.week !== last);
  const warning = [
    stale ? esc(stale) + " 周线待更新" : "",
    incomplete ? "区间未覆盖全部所选周次" : "",
    gaps ? `${gaps} 周缺少报价，图中留空` : "",
  ]
    .filter(Boolean)
    .join("，");
  const prices = series[0].prices;
  function extreme(title, price) {
    const idx = prices.indexOf(price);
    return `<button data-quote-point="${idx}" aria-label="查看${title} ${quote(price)}，${points[idx][0]} 当周">${title} <b>${quote(price)}</b></button>`;
  }
  const range = other
    ? `<span>同期价格变化</span><span>各自原币 · 同周起点归零</span>`
    : extreme("最低收盘", Math.min(...prices)) +
      extreme("最高收盘", Math.max(...prices));
  return `${selectors}<div class="quote-summary" role="status">
 <div class="quote-amount ${other ? "dual" : ""}">${other ? "" : `<strong>${quote(prices.at(-1))}</strong><small>${quoteUnit(r)}</small>`}${changes}${!other ? "<small>区间涨跌</small>" : ""}</div>
 <div class="quote-dates">${other ? "共同周线" : esc(r.symbol)}　${first} 至 ${last} 当周</div>
 ${warning ? `<div class="amber">${warning}</div>` : ""}</div>
 <div id="plot" class="plot" tabindex="0" role="slider" aria-valuemin="0" aria-valuemax="${points.length - 1}" aria-label="${esc(series.map((s) => s.row.name).join("与"))}，${other ? "累计价格变化" : "周收盘价"}，左右键查看"></div>
 <div class="quote-foot">${range}<span>${points.length} 周数据</span></div>`;
}
function watchlist(m) {
  const rows = state.market.rows;
  const full = page === "market";
  const favorites = ["VT", "SPY", "QQQ", "510300", "2800", "GLD"];
  if (!favorites.includes(m.asset.code))
    favorites[favorites.length - 1] = m.asset.code;
  const list = full ? rows : rows.filter((r) => favorites.includes(r.code));
  return `<aside class="watch" aria-label="市场观察">
 <div class="watch-heading"><h2>${full ? "全部市场" : "市场观察"}</h2>${full ? `<small>${rows.length} 项</small>` : go("market", "查看全部")}</div>
 <div class="watch-line watch-labels" aria-hidden="true"><span>标的</span><span>近半年</span><span>周收盘</span><span>周涨跌</span></div>
 ${list
   .map(
     (
       r,
     ) => `<button class="watch-line watch-row" data-act="asset-${esc(r.code)}" aria-pressed="${m.asset === r}" aria-label="${esc(r.name)}，${esc(r.week)} 当周收盘 ${quote(r.close)} ${quoteUnit(r)}，${r.stale ? "待更新" : "周涨跌 " + signed(r.change)}">
 <span class="watch-stock">${esc(r.name)}<small>${esc(r.code)} · ${quoteUnit(r)}</small></span>${spark(r)}<span class="watch-price">${quote(r.close)}</span>${r.stale ? '<span class="amber">待更新</span>' : pct(r.change)}</button>`,
   )
   .join("")}
 </aside>`;
}
function quoteDesk() {
  const m = selectedPlot();
  if (!m)
    return '<div class="card" role="status">暂无已完成的周线，行情更新后可在这里比较市场。</div>';
  code = m.asset.code;
  comparison = m.other?.code || "";
  return `<div class="quote-desk ${page === "market" ? "expanded" : ""}"><article class="quotes" aria-label="行情图表">${chart(m)}</article>${watchlist(m)}</div>`;
}
function updateQuotes(trigger) {
  const desk = $(".quote-desk");
  if (!desk) return;
  const fromList = trigger.classList.contains("watch-row");
  const focusOn = trigger.id
    ? "#" + trigger.id
    : `[data-act="${trigger.dataset.act}"]`;
  const priorTop = desk.getBoundingClientRect().top;
  desk.outerHTML = quoteDesk();
  draw();
  const el = $(focusOn);
  const hiddenPlot =
    fromList && priorTop < $("header").getBoundingClientRect().bottom - 10;
  (hiddenPlot ? $("#main-asset") : el)?.focus({ preventScroll: true });
  if (hiddenPlot) $(".quote-desk").scrollIntoView({ block: "start" });
}
function chooseAsset(next, trigger) {
  if (comparison === next) comparison = code;
  code = next;
  updateQuotes(trigger);
}
document.addEventListener("change", (e) => {
  if (e.target.id === "main-asset") chooseAsset(e.target.value, e.target);
  if (e.target.id === "compare-asset") {
    comparison = e.target.value;
    updateQuotes(e.target);
  }
});
const headlines = (items) =>
  items.length
    ? items
        .map(
          (x) =>
            `<div class="item"><div class="eyebrow">${esc(x.source)} &nbsp; · &nbsp; ${esc(x.date)}</div>${ext(x.link, x.title)}</div>`,
        )
        .join("")
    : '<p class="copy">该时段没有符合条件的条目。</p>';
function focus() {
  if (!onHost)
    return `<article class="card focus">${wave()}<div><span class="glass">${icon("shield")} 市场观察</span><h2>${esc(state.digest.lead)}</h2><p>${esc(state.digest.detail)}</p></div><button class="pill" data-page="weekly">阅读周报 ${icon("arrow")}</button></article>`;
  const d = priv?.decision;
  return `<article class="card focus">${wave()}<div><span class="glass">${icon("shield")}${d ? "家庭纪律" : "本周决策"}</span><h2>${esc(d?.action || "先核账，再调仓")}</h2><p>${esc(d?.reason || "先确认可用现金、近期支出与持仓重叠。家庭视图已锁定，市场信号仅供研究。")}</p></div>${act(d ? "profile" : "unlock", (d ? "核对家庭快照" : "打开家庭视图") + icon("arrow"))}</article>`;
}
function home() {
  const d = state.digest;
  const date = new Intl.DateTimeFormat("zh-CN", {
    month: "long",
    day: "numeric",
    weekday: "long",
    timeZone: "Asia/Shanghai",
  })
    .formatToParts(new Date(state.now))
    .map((p) => (p.type === "weekday" ? " " + p.value : p.value))
    .join("");
  const action = priv?.decision;
  const next = onHost
    ? `<div class="review-next">
 <h2>${action ? "家庭核对" : "家庭视图已锁定"}</h2>
 <p>${action ? esc(action.action + "。" + action.reason) : "在本机核对余额、近期付款和重叠持仓。"}</p>
 ${act(action ? "profile" : "unlock", (action ? "核对快照" : "如何解锁") + icon("go"), "textlink")}
 </div>`
    : "";
  return `<div class="desk-heading"><h1>投资总览</h1><span>${esc(date)}</span></div>
 ${quoteDesk()}
 <div class="desk-brief">
 <section><div class="row"><h2>本周研究</h2>${go("weekly", "阅读周报")}</div>
 <p class="brief-lead">${esc(d.lead)}</p><p class="brief-copy">${esc(d.detail)}</p>
 <div class="brief-sources">${headlines(d.items.slice(0, 2))}</div>
 </section>
 <aside>${next}<h2>组合与复盘</h2>
 <button class="desk-link" data-experiment="portfolios"><span>六组合同期推演<small>对照不调仓、再平衡与现金需求</small></span>${icon("go")}</button>
 <button class="desk-link" data-experiment="replay"><span>退休提款压力测试<small>调换涨跌顺序，查看资金还能用多久</small></span>${icon("go")}</button>
 <button class="desk-link" data-page="lab"><span>模型验证<small>${state.evolution?.status === "ready" ? `前瞻已结算 ${esc(state.evolution.live)} 周，查看晋升后的表现` : "查看验证进度与暂停原因"}</small></span>${icon("go")}</button>
 </aside></div>`;
}
function market() {
  return `<div class="desk-heading"><h1>全球市场</h1><span>TradingView 周线</span></div>${quoteDesk()}
 <section class="market-notes"><h2>收盘明细</h2><p class="copy">单标的按交易货币显示。对比时以共同起始周为零点，只比较各自原币的价格变化，不含分红、换汇与费用。日期为当周周一。周线相对强弱按 Wilder 法计算，不能独立触发交易。</p>
 ${table(
   ["市场", "代码", "交易币种", "收盘周", "周收盘", "周涨跌", "14 周相对强弱"],
   state.market.rows.map((r) => [
     esc(r.name),
     esc(r.symbol),
     quoteUnit(r),
     esc(r.week),
     quote(r.close),
     r.stale ? "待更新" : pct(r.change),
     esc(r.rsi),
   ]),
 )}
 </section>`;
}
function locked() {
  if (!onHost) return "";
  return `<div class="card hero"><span class="badge">${icon("lock")} 仅本机可用</span><h2>家庭资料已锁定</h2><p class="copy">在 Mac 上双击项目目录中的「打开家庭视图.command」。解锁后可查看持仓、银行净值和家庭快照。页面闲置 15 分钟会自动锁定。</p><div class="space">${go("home", "返回总览")}</div></div>`;
}
function bankReview(report) {
  if (!report?.month) return "";
  const label = report.prior
    ? report.prior + " 至 " + report.month
    : report.month + " · 首次留档";
  return (
    section("银行月度核对", pill(label)) +
    `<article class="card"><p class="copy">仅含本机关注清单。每月 12 日记录一次，首次建档以实际采集日为准。净值变动未计分红、费用和汇率。缺上月记录、币种冲突、净值过期或修订待核时不计算。</p>${table(
      ["产品", "净值日", "净值变动", "上月申购 / 赎回", "本月申购 / 赎回"],
      Object.entries(report.rows)
        .sort()
        .map(([k, r]) => [
          esc(k),
          esc(r.asof || "—"),
          r.change == null ? "—" : pct(r.change),
          ...[r.previous_dealing, r.dealing].map((a) =>
            a ? a.map((s) => esc(s || "待核实")).join(" / ") : "—",
          ),
        ]),
    )}<p class="sub">留档时间 · ${esc(report.checked.slice(0, 16).replace("T", " "))}</p></article>`
  );
}
function statementAudit(l) {
  const a = l.audit;
  if (!a) return "";
  const gain = (x) =>
    x == null
      ? "—"
      : `<span class="${+x > 0 ? "up" : +x < 0 ? "down" : ""} strong">${+x > 0 ? "+" : ""}${fmt(x)}</span>`;
  const fold = (title, body) =>
    `<details class="debate"><summary>${esc(title)}</summary>${body}</details>`;
  const rows = (rs, mark = false) =>
    table(
      [
        "平台 / 代码",
        "首末交易日",
        "笔数",
        "费用",
        "净交易现金流",
        "派息",
        "净预扣",
        "历史市值",
        "原币净额",
        "记录定位",
      ],
      rs.map((r) => [
        esc(r.site) + "<br>" + esc(r.symbol),
        esc(r.first) + "<br>" + esc(r.last),
        r.trades,
        fmt(r.fee),
        fmt(r.price),
        fmt(r.dividend),
        fmt(r.tax),
        mark ? esc(r.asof) + "<br>" + fmt(r.market) : "—",
        esc(r.currency) + " " + gain(r.value),
        `<details><summary>来源</summary>${r.refs.map(esc).join("<br>")}</details>`,
      ]),
    );
  const chart = a.summary
    .map((s) => {
      const series = [s.net, s.withoutBest, s.withoutWorst];
      const scale = Math.max(1, ...series.map((x) => Math.abs(+x)));
      return `<article class="card audit-plot">
      <div class="row"><b>${esc(s.label)}</b>${pill(s.currency)}</div>
      <p class="sub">${s.count} 组 · ${s.trades} 笔买卖 · 盈 ${s.wins} / 亏 ${s.losses} / 平 ${s.count - s.losses - s.wins}</p>
      ${series.map((x, i) => `<div class="audit-bar"><small>${["全部", "去掉最佳", "去掉最差"][i]}</small><i aria-hidden="true"><b class="${+x < 0 ? "negative" : "positive"}" style="width:${(Math.abs(+x) * 50) / scale}%"></b></i>${gain(x)}</div>`).join("")}
      <p class="sub">含费价差 ${fmt(s.price)} · 派息 ${fmt(s.dividend)} · 净预扣 ${fmt(s.tax)} · 已扣费用 ${fmt(s.fee)}</p>
      ${s.strict ? `<p class="sub">逐笔账差不超过 0.01 时，余 ${s.strict.count} 组，净额 ${gain(s.strict.net)}。</p>` : ""}
      ${fold("逐项核对", rows(a.closed.filter((r) => r.category === s.label)))}
    </article>`;
    })
    .join("");
  return (
    section("历史投资账 · 盈亏归因", pill(a.first + " — " + l.asof)) +
    `<article class="card"><h2>如果去掉贡献最大的一项，结论会变吗？</h2>
    <p class="copy">按平台和证券分组，${a.closed.length} 组交易可从首次买入追到数量归零。净额取成交总额，扣一次明列费用，加可匹配的分红减净预扣。每图独立缩放，零点居中。剔除只测试依赖程度。未计入其他资产、汇兑和个人税款。</p>
    ${priv.auditNote ? fold("查看总表对账、反方裁决与下次复核条件", `<div class="study-reading">${studyArticle("历史审计原文。期权提案已撤回，当前一律禁止，分区资金约束优先。\n\n" + priv.auditNote)}</div>`) : ""}
    </article><div class="grid space">${chart}</div>
    <article class="card space"><h2>单独核算的部分</h2>
    <p class="sub">以下项目均未并入已清仓结果。尚有 ${a.excluded.length} 组未通过筛选，${a.missing.length} 笔现金收益未匹配，${a.duplicates} 个导入编号重复。周末记账的券商成交有 ${a.weekends} 笔。</p>
    ${fold("未清仓 · " + a.marked.length + " 组历史估值", `<p class="sub">含历次净交易现金流、可归属派息税款与当日余额市值。含已卖出部分，不等于纯浮盈。原账若漏记交易，估值一并失效。</p>` + a.markedTotals.map((r) => item(r.asof + " · " + r.label, r.count + " 组 · " + r.currency + " " + fmt(r.net))).join("") + rows(a.marked, true))}
    ${fold(
      "银行申购 · 成交总额与平衡分录",
      table(
        ["日期", "代码", "币种", "含费申购", "其中费用", "账本流出", "差额"],
        a.bank.map((r) => [
          esc(r.date),
          esc(r.symbol),
          esc(r.currency),
          fmt(r.stated),
          fmt(r.fee),
          fmt(r.booked),
          fmt(r.gap, 4),
        ]),
      ) +
        '<p class="sub">差额用于查账。未核对份额计价币种及实际扣款前，不得计入损益。</p>',
    )}
    ${fold("同日同形 · " + a.flagged.length + " 组留待核对", rows(a.flagged))}
    ${fold(
      "全部排除项 · 按原因查找",
      table(
        ["平台", "代码", "持仓分录", "排除理由"],
        a.excluded.map((r) => r.map(esc)),
      ),
    )}
    ${fold(
      "逐年记录与全账费用",
      table(
        ["年度", "基金记录", "券商成交", "券商资金与调整", "其他", "合计"],
        Object.entries(a.years).map(([y, c]) => {
          const all = Object.values(c).reduce((a, b) => a + b, 0),
            fund = c.fund_transaction || 0,
            trades = (c.broker_trade || 0) + (c.broker_trade_detail || 0),
            cash = (c.broker_cash_flow || 0) + (c.broker_adjustment || 0);
          return [esc(y), fund, trades, cash, all - fund - trades - cash, all];
        }),
      ) +
        item(
          "显式费用与佣金 · 全账范围，禁止再扣",
          Object.entries(a.fees)
            .map(([k, v]) => k + " " + fmt(v))
            .join(" · "),
        ),
    )}
    </article>`
  );
}

function family() {
  const head = heading(
    "家庭资产",
    "家庭账户 · 本地加密",
    priv
      ? `<div class="flex">${act("retire", "退休试算")}${act("profile", "更新快照", "pill primary")}</div>`
      : "",
  );
  if (!priv) return head + locked();
  const { ledger: l, bank, decision: d, profile: p } = priv;
  const dateStale = (s) =>
    !s || Date.parse(state.now) - Date.parse(s) > 8 * 86400000;
  return (
    head +
    `<div class="grid">${focus()}<article class="card"><h2>资料覆盖</h2>${item("账簿最近交易 · " + l.asof, l.transactions + " 笔交易，" + l.rows.length + " 项非零证券余额。价格分属不同日期，禁止汇总为今日净资产。")}${item("家庭快照", p ? p.date + " · " + (p.checked ? "已核对" : "尚未确认") : "尚未填写。境外账户、借款及家庭开支须一并核对。")}</article></div>` +
    `<article class="card space"><h2>家庭硬约束</h2><p>禁止所有期权交易及期权策略。境内人民币与境外美元分账，不跨境垫付。历史报告中有关期权预算或例外的提案已撤回。</p><button class="textlink" data-experiment="portfolios">查看六组合推演</button></article>` +
    statementAudit(l) +
    council(priv.council) +
    reviewPanel(priv) +
    (p
      ? `${section("同日快照 · " + esc(p.date))}<div class="triple">${summary("可投资资产减负债", money(d.net), "仅含手工核对的范围")}${summary("现金覆盖", fmt(d.coverage, 1) + " 个月", "扣除单列应付款")}${summary("发行人穿透", fmt(d.concentration) + "%", "上限 " + p.cap + "%")}${summary("权益占比", fmt(d.weight) + "%", "目标 " + p.target + "% ± " + p.band + " 个百分点")}${summary("压力情景净值", money(d.stress), "集中发行人 −50%，其余权益 −30%")}${summary("权益初筛差额", "¥" + fmt(d.gap, 2), "未核费用、在途扣款与穿透，不能用于下单")}</div>`
      : "") +
    `${section("银行净值", pill("官方资料 · " + Object.keys(bank).length + " 项"))}<article class="card"><p class="copy">保留原始净值和标签。币种冲突、时间回退或同日修订的记录须人工核对。</p>${table(
      [
        "产品",
        "原始净值",
        "净值日期",
        "币种标识",
        "申购 / 赎回",
        "核对状态",
        "历史",
      ],
      Object.entries(bank)
        .sort()
        .map(([k, b]) => {
          const r = b.history.at(-1),
            rev = b.history.filter((a) => a.asof === r?.asof).length > 1;
          return [
            r
              ? ext(r.url, k) + "<br><small>" + esc(b.name) + "</small>"
              : esc(k),
            esc(r?.price || "—"),
            esc(r?.asof || "—"),
            esc(r?.labels.join(" / ")),
            b.error || !r || dateStale(b.checked)
              ? "待核实"
              : (b.dealingHistory?.at(-1)?.dealing ?? [null, null])
                  .map((s) => esc(s || "待核实"))
                  .join(" / "),
            b.error
              ? "抓取异常"
              : rev
                ? "核对修订"
                : !r?.verified
                  ? '<span class="amber">暂停折算</span>'
                  : dateStale(r.asof)
                    ? "过期"
                    : "已校验",
            act("nav-" + k, b.history.length + " 条", "link"),
          ];
        }),
    )}</article>
 ${bankReview(priv.monthly)}
 ${section("历史持仓 · " + esc(l.asof), pill("只读"))}<article class="card"><div class="tagbox">${Object.entries(
   l.groups,
 )
   .map(([k, v]) => pill(k + " " + v))
   .join("")}</div>${table(
   ["名称", "类别", "份额", "账面价格", "价格日期"],
   l.rows.map((r) => [
     esc(r.name) + "<br><small>" + esc(r.symbol) + "</small>",
     esc(r.group),
     esc(r.units),
     esc(r.price || "—") + " " + esc(r.currency),
     esc(r.priceDate || "—"),
   ]),
 )}</article>
 ${section("口径与来源")}<article class="card">${priv.notes.map((a) => item(...a)).join("")}</article>
 ${
   priv.history.length
     ? section("快照记录") +
       '<article class="card">' +
       table(
         ["日期", "净额", "当时的动作"],
         priv.history
           .slice()
           .reverse()
           .map((r) => [esc(r.date), money(r.net), esc(r.action)]),
       ) +
       "</article>"
     : ""
 }`
  );
}
let editionRequest = 0;
async function selectWeek(date) {
  const picker = $("#edition");
  if (!picker || (date && !state.editions.includes(date))) return;
  const sequence = ++editionRequest;
  const status = $("#edition-status");
  const current = () => sequence === editionRequest && picker.isConnected;
  picker.value = date;
  picker.setAttribute("aria-busy", "true");
  status.textContent = date ? "正在读取 " + date + " 的周报…" : "";
  let report = null;
  try {
    if (date) {
      report = await request("week/" + date);
      if (
        report?.end !== date ||
        !Array.isArray(report.items) ||
        !Array.isArray(report.assets)
      )
        throw new Error("周报归档不完整");
    }
  } catch {
    if (!current()) return;
    picker.value = chosen?.end || "";
    picker.removeAttribute("aria-busy");
    status.innerHTML = `未能读取 ${esc(date)}，保留原周报。 ${act("retry-week", "重新读取", "link")}`;
    status.querySelector("button").dataset.date = date;
    return;
  }
  if (!current()) return;
  const restoreFocus = document.activeElement === picker;
  chosen = report;
  render();
  if (restoreFocus) $("#edition").focus({ preventScroll: true });
}
function weekly() {
  const d = chosen || state.digest;
  return (
    heading(
      "每周研究",
      "最近七天 · 按首次归档保留周日版本",
      `<select aria-label="选择周报" id="edition"><option value="">滚动七天</option>${state.editions.map((t) => `<option ${chosen?.end === t ? "selected" : ""}>${esc(t)}</option>`).join("")}</select>`,
    ) +
    `<div id="edition-status" role="status" class="sub"></div><article class="card hero"><div class="eyebrow">${d.start} — ${d.end} &nbsp; · &nbsp; ${d.newsCount} 条原文</div><h2>${esc(d.lead)}</h2><p class="copy">${esc(d.detail)} 独立行情实验状态为「${esc(d.lab)}」。</p>${d.research?.focus ? item("本期压力复核 · " + d.research.version, d.research.focus) : ""}</article>
 <div class="grid space"><div class="card"><h2>本期原文精选</h2>${headlines(d.items)}</div><article class="card"><h2>市场收盘</h2>${table(
   ["代理", "周变化", "周线相对强弱"],
   d.assets.map((r) => [esc(r.code), pct(r.change), r.rsi]),
 )}</article></div>
 ${d.shadow ? `<article class="card space">${item("六组合影子实验 · " + d.shadow.version, d.shadow.ticket ? `本轮起点 ${d.shadow.first} · 已观测 ${d.shadow.done}/${d.shadow.need} 个周收益 · 已完成 ${d.shadow.rounds} 轮。${d.shadow.gap ? "等候补齐 " + d.shadow.gap + " 周报价。" : ""}` : "未取得可验证的版本，维持不干预。")}${go("lab", "查看当前实验")}</article>` : ""}
 ${d.study ? `<div class="space">${studyCard(d.study)}</div>` : ""}
 ${section("跟踪清单")}<div class="triple">${[
   [
     "利率与汇率",
     "核对政策原文与收益率变化。分别记录本币回报、换汇和对冲成本。",
   ],
   [
     "盈利与估值",
     "用财报检验资本开支能否转成自由现金流。下修盈利时同步重算估值区间。",
   ],
   ["家庭传导", "对照未来支出、收入来源与底层集中度。未触发家庭规则时不操作。"],
 ]
   .map(
     ([k, v]) =>
       `<article class="card"><h3>${k}</h3><p class="copy">${v}</p></article>`,
   )
   .join("")}</div>
 ${section("实时来源", act("refresh", "重新读取", "link"))}<article class="card"><div class="tagbox">${Object.entries(
   state.status,
 )
   .map(
     ([k, v]) =>
       `<span class="category">${esc(k)} · ${esc(v.error ?? v.count + " 条")}</span>`,
   )
   .join(
     "",
   )}</div><p class="sub">${esc(state.checked?.slice(0, 16).replace("T", " "))} 采集 · 下列为当前信息流，独立于上方归档。社交内容只作线索。</p><select class="space" id="feed" aria-label="筛选来源">${["全部", ...new Set(state.news.map((x) => x.source))].map((k) => `<option ${k === filter ? "selected" : ""}>${esc(k)}</option>`).join("")}</select><div id="news">${headlines(state.news.filter((x) => filter === "全部" || x.source === filter).slice(0, 20))}</div></article>`
  );
}
function thesisCard(t) {
  if (!t) return "";
  return (
    section("研究反证", act("hypothesis", "写下判断", "pill primary")) +
    `<article class="card evidence"><h2>${esc(t.question)}</h2><p class="copy">${esc(t.basis)}</p>
    <div class="pair space">${t.proofs
      .map(
        ([title, detail, url]) =>
          `<div class="evidence-row"><h3>${esc(title)}</h3><p>${esc(detail)}</p><p>${ext(url, "核对企业原文")}</p></div>`,
      )
      .join("")}</div>
    ${item("什么会改变判断", t.test)}<small>${esc(t.source)}</small></article>`
  );
}
function tournament(l) {
  const g = l.gate;
  if (!g) return "";
  const remaining = Math.max(52 - g.common_n, 0);
  return (
    section("同一周，两个模型", pill(g.issued + " / 2 已登记")) +
    `<article class="card match"><div class="row"><h3>共同结算 · ${g.common_n} 周</h3><small>${remaining ? "至少还需 " + remaining + " 周" : "已达到样本门槛"}</small></div>
    <progress max="52" value="${Math.min(52, g.common_n)}" aria-label="共同前瞻结算周数"></progress>
    <p class="copy">如果把相对强弱指标预测对历史基准的偏离缩小一半，预测会更准吗？两版同时登记，只在同一批周线上比较。历史分数在各版首次登记时截断。</p>
    ${table(
      ["版本", "历史 Brier", "同周前瞻", "同周基准", "复核状态"],
      l.candidates.map((c) => [
        esc(c.name),
        fmt(c.history.model, 6),
        fmt(c.common.model, 6),
        fmt(c.common.base, 6),
        esc(c.state),
      ]),
    )}
    <p class="sub">信号周 ${esc(g.latest_week || "缺失")} · 待结算 ${g.pending} · 逾期 ${g.overdue} · 无效 ${g.invalid}。 ${esc(g.reasons.join(" · ") || "记录核验通过。")}</p></article>`
  );
}

function deliberation(c) {
  const last = c.rounds.at(-1);
  const title = {
    hold: "暂停本次动作",
    review: "仅送家庭复核",
    unresolved: "未达成一致，维持冻结",
  }[c.result];
  return `<div class="eyebrow">${esc(c.day)} · ${esc(c.reviewer)} 独立审查 · ${c.rounds.length} 轮</div>
   <h2>${title}</h2>
   <p class="copy">${esc(c.result === "unresolved" ? last.challenge : last.proposal)}</p>
   ${item("承担的代价", last.cost)}
   ${item("什么会改变决定", last.reopen)}
   ${c.method ? item("当时的复核方法 · " + c.method.version, c.method.observation + "。" + c.method.task) : ""}
   ${c.methodReview ? item("流程复核 · " + (c.methodReview.verdict === "accept" ? "接受" : "否决"), c.methodReview.change + "\n反证 · " + c.methodReview.challenge) : ""}
   <details class="debate"><summary>回看提案与反证</summary>${c.rounds.map((r, i) => `<section>${item("第 " + (i + 1) + " 轮 · 提案", r.proposal)}${item("Astra · " + (r.verdict === "accept" ? "接受" : "否决"), r.challenge)}</section>`).join("")}</details>
   <div class="space"><h3>持有现金与买入标普，差了多少？</h3>
   <p class="sub">以 ${esc(c.anchor)} 这一周的收盘价为起点。SPY 美元价格相对零息美元现金，正值表示持币落后。忽略分红、税费、汇率和实际成交差异。</p>
   <div class="horizons">${c.horizons
     .map((n) => {
       const r = c.scores[n];
       return `<div><small>第 ${n} 周</small><strong>${r ? pct(r.change) : "待结算"}</strong>${r ? `<small>${esc(r.end)} 周</small>` : ""}</div>`;
     })
     .join("")}</div></div>`;
}

function scorePauses(feedback) {
  const note =
    feedback.missing >= 2
      ? "已连续 " +
        feedback.missing +
        " 个审议周缺同日快照。优先修复核账流程，暂缓调整择时参数。"
      : "同一起算周只保留最后一次审议用于统计。区间有重叠，结果不等于决策胜率。";
  return `<details class="debate"><summary>暂停后的行情 · 仅作观察</summary>
    <p class="sub">按起算周归类。缺凭证 ${feedback.reasons.noEvidence} · 条件阻止 ${feedback.reasons.blocked} · 有额度后暂停 ${feedback.reasons.optional} · 未决 ${feedback.reasons.unresolved}。下表只对暂停周比较零息现金与市场价格，不能认作可避免损失。</p>
    ${table(
      ["期限", "已结算", "现金领先", "现金落后"],
      Object.entries(feedback.holds).map(([n, d]) => [
        n + " 周",
        d.total,
        d.behind,
        d.ahead,
      ]),
    )}
    <p class="sub">${esc(note)}</p></details>`;
}
function council(c) {
  const [last, ...history] = c.cases;
  return (
    section("家庭投委会", pill("禁止期权 · 资金不得跨区抵扣")) +
    `<div class="grid"><article class="card council">${last ? deliberation(last) : "还没有审议记录。"}
      ${scorePauses(c.feedback)}
      ${history.map((h) => `<details class="debate"><summary>${esc(h.day)} · 历史审议</summary>${deliberation(h)}</details>`).join("")}</article>
     <aside class="card"><div class="eyebrow">当日 · 现金买入权益</div><h2>${!c.same ? "等待重新审议" : last.result === "review" ? "待家庭签字" : "不执行"}</h2>
       ${item("家庭约束", c.reason)}
       ${c.instrument ? item("本次核对产品", c.instrument) : ""}
       ${item("可提交人工复核的原币上限", (c.currency || "未核准") + " " + fmt(c.limit, 2) + " · 交易授权始终为零")}
       ${c.current ? act("terms", "核对资金和条款", "pill primary") : act("profile", "补齐当日快照", "pill primary")}
       ${item("证据有效期", "仅限当天，快照、账簿持仓或条款变化即重审。以最新数据为准，不补单。")}
       <p class="sub">每日 08:15 复检 · 上海时间<br>最近核查 ${esc(c.checked?.slice(0, 16).replace("T", " ") || "待运行")}</p>
       ${go("lab", "查看流程复核")}
     </aside></div>`
  );
}

const pocketList = [
  ["onshore", "CNY"],
  ["offshore", "USD"],
  ["onshore", "USD"],
  ["offshore", "CNY"],
];
function terms() {
  const labels = {
    surplus: "净结余（人民币等值）",
    peak: "压力期累计净流出峰值",
    auto: "待扣权益本金",
    autoExposure: "其中同发行人敞口",
    autoCost: "待扣费用",
    overlap: "拟买产品同发行人权重（%）",
    fixed: "固定成本上界（交易原币）",
    rate: "比例成本上界（%）",
    lot: "最小成交单位金额（交易原币）",
  };
  const checks = {
    netSurplus:
      "已扣指定用途、自动计划本金及费用，核实在途计划不含期权，净结余已计入资产。",
    independent: "逐日压力峰值独立于拟买金额，或已覆盖全部候选金额。",
    boundedFees: "费用上界覆盖换汇、税费和交易成本。",
    verified: "已核对当日可成交性、报价、份额、汇率及穿透权重。",
    eligible:
      "已核实身份、账户、资金来源与用途、产品和渠道均允许本次投资。购汇便利化额度不计入余额。",
    optionFree:
      "已核实普通现货或指数产品，无期权、备兑、保护性期权和嵌入式期权策略。",
  };
  popup(`<h2>原币资金与交易条款</h2>
  <p class="copy">汇率仅用于估值。不得假设现金可跨境或换汇。期权及相关策略一律排除。未知留空，确认无余额才填零。</p>
  <form id="terms"><div class="pair formgrid space">
  <label>产品或份额代码<input required maxlength="18" pattern="[A-Z0-9.\\-]+" name="instrument"></label>
  <label>标的类别<select required name="assetType"><option value="">请选择</option><option value="index">普通指数份额</option><option value="equity">普通股票</option></select></label>
  <label>本次结算通道<select required name="currency"><option value="">请选择</option><option value="CNY">境内人民币</option><option value="USD">境外美元</option></select></label>
  <label>当日估值汇率（元 / 美元）<input required type="number" name="valuationFX" min="0.000001" max="100" step="0.000001"></label></div>
  <label class="space">产品和汇率凭据来源<input name="quoteSource" required maxlength="120"></label>
  <p class="sub">按原币填报。储备含生活费和当地到期支出，待扣指未结算的已承诺付款。勾选只代表本区剩余资金已核准可投资。境内美元和境外人民币仅计估值与支付。</p>
  ${pocketList
    .map(
      (
        [venue, currency],
        i,
      ) => `<h3 class="space">${venue === "onshore" ? "境内" : "境外"} · ${currency}</h3><div class="pair formgrid">
  ${["已结算现金", "本区储备", "本区待扣"].map((t, j) => `<label>${t}<input name="pool-${i}-${j}" type="number" step="0.01" required min="0"></label>`).join("")}
  ${i < 2 ? `<label><input type="checkbox" name="pool-${i}-3"> 本区余额已核准可投资</label>` : ""}</div>`,
    )
    .join("")}
  <h3 class="space">组合约束</h3><p class="sub">除注明原币和百分比外，均按同日人民币等值。待扣本金及费用须由对应分区待扣覆盖。</p>
  <div class="pair formgrid space">${Object.entries(labels)
    .map(
      ([k, label]) =>
        `<label>${label}<input required name="${k}" type="number" min="${k === "lot" ? 0.01 : 0}" step="${["overlap", "rate"].includes(k) ? 0.000001 : 0.01}"></label>`,
    )
    .join("")}</div>
  ${Object.entries(checks)
    .map(
      ([k, label]) =>
        `<label class="space"><input required name="${k}" type="checkbox"> ${label}</label>`,
    )
    .join("")}
  <p id="err"></p><button class="pill primary">加密保存并试算</button></form>`);
}

const labEvents = {
  promote: "晋升",
  reject: "驳回",
  rollback: "回滚",
  gap: "记录中断",
};

function labDelta(n) {
  if (!Number.isFinite(n)) return "—";
  return (n > 0 ? "+" : "") + fmt(n, n && Math.abs(n) < 0.01 ? 3 : 2) + "%";
}

function labReading(r) {
  const kind = { replay: "历史回放", live: "真实前瞻" }[r.kind];
  const outcome = {
    promote: r.kind === "live" ? "晋升前瞻版本" : "晋升研究版本",
    reject: "驳回候选",
    rollback: "恢复到",
    gap: "中断时的候选",
  }[r.event];
  return `<div class="line"><span class="glass">${esc(labEvents[r.event])}</span>
     <small>第 ${esc(r.generation)} 代 · ${esc(r.week)} · ${esc(kind || "来源待核对")}</small></div>
    <div class="numrow"><strong class="price ${r.delta > 0 ? "lab-gain" : r.delta < 0 ? "lab-loss" : ""}">${labDelta(r.delta)}</strong>
      <small>${Number.isFinite(r.delta) ? "相对父版本的误差降幅" : "暂无可比误差"}</small></div>
    <div class="lab-lineage">${r.parent ? esc(r.event === "rollback" ? "撤回 " : "父版本 ") + esc(r.parent) : ""}
    ${r.candidate ? icon("arrow") + esc(outcome) + " " + esc(r.candidate) : ""}</div>
    ${r.operator ? `<small>搜索方法 · ${esc(r.operator)}</small>` : ""}
    <p class="wraptext">${esc(r.reasons?.join("\n") || "本轮未记录原因。")}</p>
    ${Number.isFinite(r.stressDelta) ? `<small>${esc(r.stressWeeks)} 个压力周 · 误差${r.stressDelta < 0 ? "上升" : "下降"} ${fmt(Math.abs(r.stressDelta))}% · 分段胜出 ${esc(r.wins)} / 3</small>` : ""}`;
}

function missedRisk(records) {
  return records.reduce(
    (best, r, i) =>
      r.event === "reject" &&
      r.delta >= 2 &&
      r.stressDelta < -5 &&
      (best < 0 || r.delta > records[best].delta)
        ? i
        : best,
    -1,
  );
}

function labTime(records) {
  if (!records?.length)
    return '<p class="lab-empty">版本时间机 · 等待第一条评审记录</p>';
  const last = records.length - 1;
  const peak = records.reduce(
    (max, r) => Math.max(max, Math.abs(r.delta ?? 0)),
    0,
  );
  const liveStart = records.findIndex((r) => r.kind === "live");
  const bar = ({ delta }, i) => {
    const size =
      peak && Number.isFinite(delta) ? (50 * Math.abs(delta)) / peak : 0;
    const dir =
      delta > 0
        ? "lab-gain"
        : delta < 0
          ? "lab-loss"
          : delta === 0
            ? "lab-even"
            : "lab-gap";
    return `<div class="${dir}${i && i === liveStart ? " lab-start" : ""}"><i style="height:${size}%"></i></div>`;
  };
  return `<div class="lab-time">
    <div class="lab-graph">
      <div class="row">
        <h3>${icon("history")} 估计器版本时间机</h3>
        <select aria-label="选择评审记录">${records
          .map(
            (r, i) =>
              `<option value="${i}" ${i === last ? "selected" : ""}>${r.kind === "live" ? "前瞻" : "回放"} · 第 ${esc(r.generation)} 代 · ${esc(labEvents[r.event])}</option>`,
          )
          .join("")}</select>
      </div>
      <small>相对父版本的误差降幅 · 正值表示误差减小${liveStart > 0 ? " · 竖线右侧为真实前瞻" : ""}${records.some((r) => r.delta === null) ? " · ○ 表示无可比值" : ""}</small>
      <div class="lab-chart" aria-hidden="true">
        <div class="lab-scale"><span>${peak ? labDelta(peak) : ""}</span><span>0%</span><span>${peak ? labDelta(-peak) : ""}</span></div>
        <div class="lab-bars">${records.map(bar).join("")}</div>
      </div>
      <div class="lab-seek">
        <button type="button" class="icon lab-prev" aria-label="上一条评审记录">${icon("go")}</button>
        <input type="range" aria-label="逐代回放" min="0" max="${last}" value="${last}" step="1" ${last ? "" : "disabled"}>
        <button type="button" class="icon lab-next" aria-label="下一条评审记录">${icon("go")}</button>
      </div>
      <div class="row"><small>${esc(records[0].week)}</small><small>${last ? esc(records[last].week) : ""}</small></div>
    </div>
    <div class="lab-reading" aria-live="polite" aria-atomic="true"></div>
    ${missedRisk(records) >= 0 ? '<button class="glass lab-example" type="button">如果只看平均误差，会漏掉什么？ <span>查看反例 ↗</span></button>' : ""}
  </div>`;
}

function mountLabTime(selector, records) {
  const panel = $(selector + " .lab-time");
  if (!panel || !records?.length) return;
  const range = panel.querySelector("input"),
    select = panel.querySelector("select"),
    bars = panel.querySelector(".lab-bars"),
    prev = panel.querySelector(".lab-prev"),
    next = panel.querySelector(".lab-next");
  function seek(index) {
    const i = Math.max(0, Math.min(index, records.length - 1)),
      r = records[i];
    range.value = select.value = String(i);
    range.setAttribute(
      "aria-valuetext",
      select.selectedOptions[0].text + " · " + r.week,
    );
    prev.disabled = i === 0;
    next.disabled = i === records.length - 1;
    bars.querySelector(".active")?.classList.remove("active");
    bars.children[i].classList.add("active");
    panel.querySelector(".lab-reading").innerHTML = labReading(r);
  }
  const example = panel.querySelector(".lab-example");
  if (example) example.onclick = () => seek(missedRisk(records));
  range.oninput = () => seek(range.valueAsNumber);
  select.onchange = () => seek(select.selectedIndex);
  prev.onclick = () => seek(range.valueAsNumber - 1);
  next.onclick = () => seek(range.valueAsNumber + 1);
  bars.onclick = (e) => {
    const bounds = bars.getBoundingClientRect();
    seek(
      Math.floor(((e.clientX - bounds.left) * records.length) / bounds.width),
    );
  };
  seek(records.length - 1);
}

function labMeta(e, family) {
  const m = e.meta;
  if (!m) return "";
  const rule = (title, id, formula) => `<div>
    <small>${title} ${esc(id)}</small>
    <strong>${esc(formula || "等待生成新公式")}</strong></div>`;
  return `<div class="lab-intro lab-meta">
    <div>
      <h2>${family ? "谁更会挑选预警模型？" : "选拔算法也要参赛"}</h2>
      <p>系统先按训练误差选模型，再根据历次选拔结果生成新评分公式。两套规则各自提名，随后 ${esc(m.need)} 代的实测误差决定新规则能否自动晋升。</p>
      ${family ? "<p>只改进缺证预警，家庭风险门槛和交易权限保持不变。</p>" : Number.isInteger(e.replayPromotions) ? "<p>历史赢家只作为研究证据。选拔算法和估计器都从各自的基准重新开始真实前瞻检验。</p>" : ""}
    </div>
    <div class="lab-verdict">
      <div class="lab-rules">${rule("现行规则", m.active, m.rule)}${rule("挑战规则", m.challenger, m.proposal)}</div>
      <div class="row"><small>选拔规则已检验</small><b>${esc(m.done)} / ${esc(m.need)} 代</b></div>
      <progress max="${esc(m.need)}" value="${esc(m.done)}" aria-label="选拔规则已检验代数"></progress>
    </div>
  </div>`;
}

function labStats(e, family) {
  // Old archives combined replay and live counts. Keep those totals unlabelled by phase.
  const split = family || Number.isInteger(e.replayPromotions);
  const phase = (replay) => {
    const result = (label, data, current) => {
      const id = replay ? data.replayWinner : current;
      const promoted = replay ? data.replayPromotions : data.promotions;
      const rolled = replay ? data.replayRollbacks : data.rollbacks;
      return `<div class="row"><span>${label} <b>${esc(id || "—")}</b></span>
        <small>晋升 ${esc(promoted ?? "—")} 次 · 回滚 ${esc(rolled ?? "—")} 次</small></div>`;
    };
    const title = !split
      ? "归档合计"
      : replay
        ? "历史回放 · 研究赢家"
        : "真实前瞻 · 现行版本";
    const weeks = !split
      ? "回放 " + esc(e.replay) + " 周 · 前瞻 " + esc(e.live) + " 周"
      : "已结算 " + esc((replay ? e.replay : e.live) ?? "—") + " 周";
    return `<div class="${!split ? "lab-archive" : replay ? "lab-replay" : "lab-live"}">
      <div class="row"><h3>${title}</h3><small>${weeks}</small></div>
      ${e.meta ? result("选拔算法", e.meta, e.meta.active) : ""}
      ${result("估计器", e, e.active?.id)}
    </div>`;
  };
  return `<div class="lab-stats">${split && !family ? phase(true) : ""}${phase(false)}</div>`;
}

function labBudget(e) {
  const shares = e.priorities || [];
  const total = shares.reduce((sum, entry) => sum + entry.credit, 0);
  return `<article class="card lab-budget">
    <div class="row"><h2>算法搜索预算</h2>${shares.length ? pill(total ? "本轮 " + total + " 个名额" : "尚未运行") : ""}</div>
    <p class="copy">系统根据过往的失败记录，重新分配各方法的搜索名额。</p>
    ${shares
      .map(
        ({ name, credit }) =>
          `<div class="lab-method"><span>${esc(name)}</span><div><i style="width:${total ? (100 * credit) / total : 0}%"></i></div><b>${esc(credit)} 个</b></div>`,
      )
      .join("")}
    ${shares.length ? "" : '<p class="sub">等待下一轮分配。</p>'}
  </article>`;
}

function labTrial({ active, trial, done, need }, objective) {
  return `<article class="card lab-trial">
    <div class="row"><h2>现行估计器</h2>${active?.id ? pill(active.id) : ""}</div>
    <p class="copy">${objective}</p>
    <p>${esc(active?.formula || "等待研究版本登记。")}</p>
    ${
      trial
        ? `<div class="row"><h3>候选 · ${esc(trial.id)}</h3>${pill(trial.operator)}</div>
      <p>${esc(trial.formula)}</p>
      <p class="copy">${Number.isInteger(trial.explored) ? "本轮生成 " + esc(trial.explored) + " 个不同的表达式。" : ""}${esc(trial.why)}</p>
      ${
        need > 0 && Number.isInteger(done)
          ? `<div class="row space"><small>本轮已验证</small><b>${esc(done)} / ${esc(need)} 周</b></div>
        <progress max="${esc(need)}" value="${esc(done)}" aria-label="本轮验证周数"></progress>`
          : ""
      }`
        : '<p class="sub">暂无待验证的候选版本。</p>'
    }
  </article>`;
}

function labRetention(e) {
  if (!e.retention?.length) return "";
  const gain = (x) =>
    Number.isFinite(x)
      ? `<span class="${x < 0 ? "lab-loss" : x > 0 ? "lab-gain" : ""}">${x > 0 ? "+" : ""}${fmt(x, 3)}%</span>`
      : "—";
  const rows = e.retention
    .slice()
    .reverse()
    .map((r) => [
      (r.kind === "live" ? "前瞻" : "回放") +
        " · 第 " +
        esc(r.generation) +
        " 代",
      esc(r.week),
      gain(r.previous),
      gain(r.baseline),
    ]);
  return `<article class="card space lab-retention"><h2>晋升后，还能赢吗？</h2>
    <p class="copy">只看晋升后紧接的 ${esc(e.need)} 个完整周。正值表示预测误差下降，负值表示变差。两列都为正，才同时胜过前任与固定基准。</p>
    ${table(["晋升版本", "验证末周", "较前任", "较固定基准"], rows)}
    <p class="sub">不计入选当轮、断周或跨阶段记录。这里衡量预测误差，不能据此推算投资回报。</p></article>`;
}

function evolutionPanel(e, family = false) {
  const scope = family ? "家庭缺证预警 · 仅本机可见" : "L3 · 公开研究";
  const id = family ? "family-lab" : "market-lab";
  const objective = family
    ? "只改进缺证预警。家庭风险门槛和交易权限保持不变。"
    : "系统学习如何选择和组合估计器，预测全球股票、中期美债和黄金下周涨跌幅的绝对值。价格代理的变动不等于投资收益。";
  const status = { ready: "已就绪", waiting: "等待数据", blocked: "已暂停" }[
    e?.status
  ];
  // With no verified run, default counters are not measurements.
  if (!e || (!e.asof && !e.trial && !e.history?.length))
    return `<article id="${id}" class="card lab-track"><div class="row"><h2>${scope}</h2>${pill(status || "等待记录")}</div>
      <p class="copy">${family ? objective : "选拔算法也要参赛。系统会比较不同评分公式选出的模型，检验哪套规则能持续降低误差。"}</p>
      <p class="lab-advice">${esc(e?.reason || "这份归档暂无版本记录。")}</p></article>`;
  return `<section class="lab-track" id="${id}" aria-label="${scope}">
    <article class="card lab-stage">
      <div class="line"><span class="glass">${family ? icon("lock") : ""}${scope}</span><small>${esc(status || "状态待核对")}${e.asof ? " · 截至 " + esc(e.asof) : ""}${e.liveStart ? " · 前瞻起点 " + esc(e.liveStart) : ""}</small></div>
      ${e.reason ? `<p class="lab-reason">${esc(e.reason)}</p>` : ""}
      ${labMeta(e, family)}
      ${labStats(e, family)}
      ${labTime(e.history)}
    </article>
    ${labRetention(e)}
    ${
      e.meta?.contests?.length
        ? `<details class="card space"><summary>选拔算法复核 · 已完成 ${e.meta.contests.length} 组对照</summary>
      <p class="copy">每组连续四代。两套规则各自提前提名。候选若被否决，按保留的版本计分。降幅为正表示提名结果误差下降。</p>
      ${e.meta.contests
        .slice()
        .reverse()
        .map((row) =>
          item(
            row.week +
              " · " +
              (row.kind === "live" ? "真实前瞻" : "历史回放") +
              " · " +
              labEvents[row.event] +
              " · 误差降幅 " +
              labDelta(row.delta),
            row.rule +
              (Number.isInteger(row.differing)
                ? " · 否决后两套评分不同的轮数 " +
                  row.differing +
                  "/" +
                  e.meta.need
                : ""),
          ),
        )
        .join("")}</details>`
        : ""
    }
    <div class="pair space">${labTrial(e, objective)}${labBudget(e)}</div>
    ${e.status === "ready" && e.advice ? `<p class="lab-advice">${esc(e.advice)}</p>` : ""}
  </section>`;
}

const sleeveNames = [
  "回单演练",
  "方案演练",
  "不干预",
  "分币种宽基",
  "替换集中仓",
  "否决案对照",
];
const shadowSize = (x) => (x ? Number(x) + "%" : "C");
const bp = (x) => (x == null ? "—" : (x > 0 ? "+" : "") + fmt(x, 1) + " bp");
function shadowHistory(rounds, label) {
  if (!rounds.length) return "";
  const events = { promote: "晋升", reject: "否决", rollback: "回退" };
  const unscored = rounds.flatMap((r) =>
    Object.entries(r.unscored || {}).map(([code, reason]) => [
      esc(r.first),
      esc(code),
      esc(reason),
    ]),
  );
  const compare = (title, sample) => {
    const unique = sample.filter((v) => !v.duplicateOf);
    return sample.length
      ? `<details class="shadow-cost"><summary>${title} · 去重后领先 ${unique.filter((v) => v.avoidedBP > 0).length} 次，落后 ${unique.filter((v) => v.avoidedBP < 0).length} 次，持平 ${unique.filter((v) => v.avoidedBP === 0).length} 次</summary>
      <p class="sub">只看紧接的完整一轮。两版以同样的资金重新开局。正值表示入选版占优，负值表示落后。缺周或成交不完整不打分。同轮、同类决定、两边成交均相同的结果合并计数，${sample.length} 条记录保留 ${unique.length} 组比较。</p>
      ${table(
        ["验证末周", "上轮决定", "入选 vs 对照", "收益差"],
        sample.map((r) => [
          esc(r.last),
          esc(r.code) +
            " · " +
            (events[r.event] || "未接任") +
            (r.duplicateOf ? "（同 " + esc(r.duplicateOf) + "）" : ""),
          shadowSize(r.kept) + " vs " + shadowSize(r.other),
          bp(r.avoidedBP),
        ]),
      )}</details>`
      : `<p class="sub">${title} · 暂无连续且可比的下一轮。</p>`;
  };
  const reviews = rounds.flatMap((r) => Object.values(r.reviews));
  const next = rounds.flatMap((r) =>
    Object.entries(r.followup).map(([code, f]) => ({
      ...f,
      code,
      last: r.last,
    })),
  );
  const totals = Object.entries(events)
    .map(([k, v]) => v + " " + reviews.filter((r) => r.event === k).length)
    .join(" · ");
  const rows = rounds
    .slice()
    .reverse()
    .map((r) => {
      const items = Object.entries(r.reviews).map(([code, v]) => {
        const why = [...v.performance, ...v.risk];
        if (v.priorVeto.length)
          why.unshift("原版失效，" + v.priorVeto.join("、"));
        return `<div class="shadow-vote"><b>${esc(code)} · ${events[v.event]} → ${shadowSize(v.selected)}</b>
        <div><span>原版 ${shadowSize(v.previous)}${v.priorEdgeBP == null ? "" : "（" + bp(v.priorEdgeBP) + "）"} · 候选 ${shadowSize(v.trial)}（${bp(v.edgeBP)}） · 胜 ${Number(v.wins)}/3 段 · 额外回撤 ${fmt(v.excessDDbp, 1)} bp</span>
        <div class="sub">${esc(why.join("。") || "收益、风险两项均通过")}</div></div></div>`;
      });
      return `<details class="debate"><summary>${esc(r.first)} — ${esc(r.last)}　${Object.entries(
        r.reviews,
      )
        .map(
          ([k, v]) =>
            `<span class="vote-${esc(v.event)}">${esc(k)}${events[v.event]}</span>`,
        )
        .join("　")}</summary>${items.join("")}</details>`;
    });
  return `<details class="debate shadow-history"><summary>${label} · ${rounds.length} 轮　${totals}</summary>
    <p class="sub">按组合分别计数。同轮使用同一组价格，A 与 D 还会出现相同成交。各项不能当作独立样本。</p>
    ${compare(
      "晋升后还能赢吗？",
      next.filter((v) => v.event === "promote"),
    )}
    ${compare(
      "否决值得吗？",
      next.filter((v) => v.event === "reject"),
    )}
    ${compare(
      "退回 C 后有改善吗？",
      next.filter((v) => v.event === "rollback"),
    )}
    ${compare(
      "回退时错过了候选吗？",
      next.filter((v) => v.event === "defer"),
    )}
    ${
      unscored.length
        ? `<details class="shadow-unscored"><summary>未评分的比较 · ${unscored.length} 项</summary>
    <p class="sub">星号表示回退时没能接任的候选。缺周或只完成部分成交的结果单列，不按零分记。最后一轮等待下次验证。</p>
    ${table(["后轮起点", "上轮路径", "原因"], unscored)}</details>`
        : ""
    }
    <p class="sub">展开每轮可查两项判定。收益差均相对 C，100 bp 等于 1 个百分点。</p>
    ${rows.join("")}</details>`;
}
function shadowPanel(s) {
  if (!s?.tracks)
    return `<article class="card space">${item("六组合影子实验", s?.reason || "等待共同周线及事前登记。")}</article>`;
  const count = s.tracks.filter((t) => t.effective).length;
  return `<article class="card space shadow-panel"><div class="row stack"><h2>六组合影子实验</h2>${pill(s.gap ? "暂停 · 仅保留 C" : "前瞻第 " + (s.live.length + 1) + " 轮")}</div>
    <div class="shadow-progress"><progress max="${Number(s.need)}" value="${Number(s.done)}" aria-label="当轮已观测的周收益"></progress><b>${Number(s.done)} / ${Number(s.need)} 周</b></div>
    <p class="copy">${s.gap ? "缺少 " + esc(s.gap) + " 当周收盘。" : s.through ? "已记至 " + esc(s.through) + " 当周。" : "等待 " + esc(s.first) + " 当周收盘，取得第二个收盘后才计算收益。"}${count ? count + " 套沿用通过审查的版本。" : "五套挑战者均以不干预的 C 为当前基准。"} 仅模拟，所有比例均为试验参数。</p>
    <details class="debate shadow-current"><summary>核对六套版本与两项审查</summary>
    ${table(
      ["路径", "生效版", "候选", "候选相对 C", "判断"],
      s.tracks.map((t, i) => [
        esc(t.code) + " · " + sleeveNames[i],
        shadowSize(t.effective),
        t.code === "C" ? "—" : shadowSize(t.candidate),
        bp(t.edgeBP),
        esc(t.reason || t.trialIssue || "观察中"),
      ]),
    )}
    <p class="sub">A、B、D、F 按各自可投入的新增款计算，E 按原集中仓份额计算。C 保留原仓和现金。每轮都从相同期初重新开始。</p>
    <p class="copy">候选要比 C 多赚至少 10 bp，分三段赢两段，且胜过原版。每周看两边从各自高点回撤多少。原版同周多跌超过 50 bp 就停用，反弹也不恢复。这项检查只限制相对损失。费用翻倍、美元升贬各 10% 时均须不输 C。原版失效优先退回 C，候选被否决时保留合格原版。</p>
    <small>登记 ${esc(s.issued.slice(0, 10))} · ${esc(s.version)} · ${esc(s.ticket)} · 已中止 ${s.gaps.length} 轮</small></details>
    ${shadowHistory(s.live, "已结算前瞻")}
    ${shadowHistory(s.replay.history, "历史回放")}
    <div class="sub">历史截至 ${esc(s.replayEnd)} 当周。断点前排除 ${Number(s.replay.discarded)} 个收盘，末段剩余 ${Number(s.replay.remaining)} 个。历史成绩不参与前瞻晋升。</div>
  </article>`;
}
function improvementPanel() {
  const local = onHost ? priv?.council : null,
    method = local?.method;
  return (
    heading("递归自我改进", "L3 实验室 · RSI · Recursive Self-Improvement") +
    shadowPanel(state.evolution?.shadow) +
    evolutionPanel(state.evolution) +
    (local ? evolutionPanel(local.evolution, true) : "") +
    (method
      ? section("本轮流程复核", pill("仅本机可见")) +
        `<article class="card">${item("上轮观测", method.observation)}${item("本轮任务", method.task)}${item("下轮验证", method.metric)}</article>`
      : "") +
    `<details class="card space"><summary>审议方法 · 上次改了流程，这次解决问题了吗？</summary>
      <p class="copy">review-1 · 先核对上次改动的效果。提案人和独立反方分别审查投资动作与审议方法。改动无效时，重新检查原因和评价标准。家庭风险限额保持不变。</p>
    <div class="triple space">
      <article class="card"><div class="eyebrow">01 · 找到重复问题</div>${item("什么又出错了？", "按周核对同日快照。缺少一周就保留空白，同周重试只计最后一次。")}</article>
      <article class="card"><div class="eyebrow">02 · 改进方法</div>${item("只改一个环节", "连续两周缺快照，先列核对清单。下一周仍缺，追查原件来源和可用时间。")}</article>
      <article class="card"><div class="eyebrow">03 · 检查评价标准</div>${item("防止奖励错误行为", "始终暂停也能做到零违规买入。反方还要检查误拦、等待代价与资料缺口。")}</article>
    </div>
    </details>
    <details class="card space"><summary>纠错记录 001 · 系统如何理解 RSI</summary>
      ${item("问题", "把价格预测的分数当作整套决策系统在进步的证据。")}
      ${item("修订", "项目默认采用递归自我改进的定义。行情中的相对强弱指标单独检验。新会话分别检验两个语境。")}
    </details>`
  );
}

function indicatorPanel(l) {
  if (!l?.history || !l.live || !l.blocks) return "";
  const h = l.history;
  return `<details class="card space"><summary>独立行情实验 · 全球股票周线相对强弱</summary><div class="space"><span class="badge">${esc(l.state)}</span><h2>相对强弱指标能改善下一周的判断吗？</h2><p class="copy">周末确认收盘后，用全球股票 ETF 的周线估计下周收涨频率。和只使用历史涨跌频率的基准比较，Brier 分数越低越好。价格方向不等于投资回报，检验结果不触发交易。</p></div>
 <div class="triple space">${summary("逐期历史样本", h.n + " 周", "先积累 156 条已结算样本")}${summary("原版相对强弱 · 历史误差", fmt(h.model, 6), "基准 " + fmt(h.base, 6))}${summary("前瞻已结算", l.live.n + " 周", "至少 52 周才进入复核")}</div>
 ${tournament(l)}
 ${section("检验分段 · 原版相对强弱")}<div class="grid"><article class="card">${table(
   ["区段 · 近到远", "候选", "基准", "改善值"],
   l.blocks.map((s, i) => [
     i * 52 + 1 + "–" + (i + 1) * 52 + " 周",
     fmt(s.model, 5),
     fmt(s.base, 5),
     `<span class="${s.edge > 0 ? "up" : "down"}">${fmt(s.edge, 5)}</span>`,
   ]),
 )}<p class="sub">每段 52 个已结算样本，历史总分另含最早的不完整分段。</p></article><article class="card"><h2>升级条件</h2>${item("01  历史一致性", "总分优于基准，最近三段至少两段胜出。")}${item("02  真实前瞻", "提前固化预测。至少 52 周结算后仍优于基准，收缩版还须在共同样本中击败原版。")}${item("03  家庭复核", "重算费用、回撤、税费和汇率。人工签字后才能新建规则版本。")}</article></div>
 </details>`;
}

function lab() {
  const panels = improvementPanel() + indicatorPanel(state.market?.lab);
  if (!onHost) return panels;
  return (
    panels +
    `${thesisCard(priv?.review?.thesis)}
 ${section("家庭决策日志", priv ? act("entry", "记录决策", "pill primary") : "")}${
   priv
     ? `<article class="card">${
         priv.journal?.length
           ? priv.journal
               .slice()
               .reverse()
               .map((r) =>
                 item(
                   r.created.slice(0, 10) + " · " + r.action,
                   r.why +
                     "\n反证条件 · " +
                     r.kill +
                     "\n复盘日期 · " +
                     r.review,
                 ),
               )
               .join("")
           : '<p class="muted">还没有新记录。保留当时的依据与反证，复盘时另写一条。</p>'
       }</article>`
     : locked()
 }`
  );
}

function studyCard(q, canDraft = false) {
  if (!q) return "";
  const chapter = {
    K01: "world",
    K02: "world",
    K03: "profit",
    K04: "khoo",
    K05: "gpfg",
    K06: "outlook",
    K07: "review",
    K08: "review",
  }[q.code];
  return `<article class="card study-question"><div class="eyebrow">本周反证题 · ${esc(q.code)} · ${esc(q.week)} 起</div>
  <h2>${esc(q.question)}</h2><p class="copy">${esc(q.evidence)}</p>
  ${item("如果出现这种情况，就重审原判断", q.counter)}
  ${canDraft && state.studies?.[chapter] ? `<div class="space">${act("read-" + chapter, "对照阅读 · " + shelfNames[chapter][0] + icon("go"), "textlink")}</div>` : ""}
  ${canDraft && priv ? act("study-note", "带入加密复盘草稿", "pill primary") : ""}
  </article>`;
}

// Interpret only the small Markdown subset in the reviewed study chapters.
function studyText(s) {
  const part =
    /\[([^\]\n]+)\]\((https:\/\/[^)\s]+)\)|\*\*([^*]+)\*\*|\x60([^\x60]+)\x60/g;
  let out = "",
    pos = 0;
  for (const m of s.matchAll(part)) {
    out += esc(s.slice(pos, m.index));
    out += m[2]
      ? ext(m[2], m[1])
      : m[3]
        ? `<strong>${esc(m[3])}</strong>`
        : `<code>${esc(m[4])}</code>`;
    pos = m.index + m[0].length;
  }
  return out + esc(s.slice(pos));
}
function studyArticle(source) {
  const lines = source.trim().split("\n"),
    html = [];
  for (let i = 0; i < lines.length; i++) {
    const line = lines[i].trim();
    if (!line) continue;
    if (line.startsWith("|")) {
      const group = [];
      while (lines[i]?.startsWith("|")) {
        group.push(
          lines[i]
            .slice(1, -1)
            .split("|")
            .map((t) => t.trim()),
        );
        i++;
      }
      i--;
      html.push(
        table(
          group[0],
          group.slice(2).map((r) => r.map(studyText)),
        ),
      );
    } else if (/^#+ /.test(line)) {
      const h = html.length ? "h3" : "h2";
      html.push(`<${h}>${studyText(line.replace(/^#+ /, ""))}</${h}>`);
    } else html.push(`<p>${studyText(line.replace(/^- /, "• "))}</p>`);
  }
  return html.join("");
}
const shelfNames = {
  world: ["世界与家庭", "从政策到一笔付款"],
  khoo: ["Adam Khoo", "越跌越便宜吗"],
  gpfg: ["挪威主权基金", "赢了基准，仍然亏损"],
  outlook: ["摩根资管与先锋", "长期预测怎样比较"],
  profit: ["巴菲特与马克斯", "利润归谁，谁来偿债"],
  review: ["决策复盘", "怎样纠正曾经的错误"],
  governance: ["投委会登记册", "原则、决议与争议提案"],
  constraints: ["家庭投资约束", "哪些钱能用，何时必须停手"],
  issuer: ["集中持股决策", "买入、归属与减持核对"],
  family: ["家庭私密附录", "2026 年度决策回看"],
};
function chapterSource(key) {
  if (key === "issuer") return priv?.issuerPolicy;
  if (key === "family")
    return (
      priv?.retrospective &&
      "历史记录，当前期权禁令优先，跨区资金不可预支。\n\n" + priv.retrospective
    );
  return state.studies?.[key];
}
function bookshelf() {
  const entries = Object.keys(shelfNames).filter(chapterSource);
  return `<div class="study-shelf">${entries.map((k, i) => `<button type="button" aria-expanded="false" data-study="${k}" aria-controls="reading"><span>${k === "family" || k === "issuer" ? icon("lock") : "0" + (i + 1)}</span><b>${shelfNames[k][0]}</b><small>${shelfNames[k][1]}</small></button>`).join("")}</div>
  <article id="reading" class="card study-reading" tabindex="-1" hidden></article>`;
}
function selectStudy(button) {
  const key = button.dataset.study;
  const source = chapterSource(key);
  const reader = $("#reading");
  if (!source || !reader) return;
  const close = button.getAttribute("aria-expanded") === "true";
  document
    .querySelectorAll("[data-study]")
    .forEach((b) =>
      b.setAttribute("aria-expanded", String(!close && b === button)),
    );
  reader.hidden = close;
  if (close) {
    reader.replaceChildren();
    button.focus();
    return;
  }
  reader.innerHTML =
    act("close-study", "收起", "glass") +
    "<div>" +
    studyArticle(source) +
    "</div>" +
    act("close-study", "返回目录", "pill");
  reader.focus({ preventScroll: true });
  reader.scrollIntoView({ block: "start" });
}
function economics() {
  return `<article class="card economics">
  <div class="row"><div class="eyebrow">AI 单位经济性 · 假设练习</div>${act("reset-study", "重置", "textlink")}</div>
  <h2>用量翻倍，利润归谁？</h2>
  <p class="sub">原来完成 100 个任务，每个收费 1，变动成本 0.60。调整下一期的条件。</p>
  ${[
    ["price", "每次收费", 10, 140, 60],
    ["cost", "每次变动成本", 5, 100, 45],
    ["volume", "完成任务数", 20, 400, 200],
  ]
    .map(
      ([k, t, min, max, v]) =>
        `<label>${t}<output id="out-${k}"></output><input type="range" id="case-${k}" min="${min}" max="${max}" value="${v}"></label>`,
    )
    .join("")}
  <div id="economics-result" aria-live="polite"></div></article>`;
}
function measureEconomics() {
  if (!$("#economics-result")) return;
  const [rate, cost, volume] = ["price", "cost", "volume"].map((k) => {
    const n = Number($("#case-" + k).value) / (k === "volume" ? 1 : 100);
    $("#out-" + k).textContent = fmt(n, k === "volume" ? 0 : 2);
    return n;
  });
  const sales = rate * volume,
    margin = (rate - cost) * volume;
  const required =
    rate > cost
      ? `要维持原贡献额 40，至少需 ${Math.ceil(4000 / (Math.round(rate * 100) - Math.round(cost * 100)))} 个任务。`
      : "每次收费没有覆盖变动成本，增加用量无法恢复原贡献额。";
  $("#economics-result").innerHTML =
    `<div class="row"><span>客户总账单 / 供方收入</span>${pct(sales - 100)}</div>
  <div class="row"><span>供方贡献额</span>${pct(100 * (margin / 40 - 1))}</div>
  <p class="sub">${required} 尚未扣除固定费用和资本成本。</p>`;
}

function library() {
  return (
    heading("投资研究资料库", "世界模型 · 投资方法 · 决策复盘") +
    bookshelf() +
    `<div class="study-pair space">${studyCard(state.study, true)}${economics()}</div>` +
    section("投资方法索引", pill(state.references.length + " 位研究者")) +
    `<div class="triple">${state.references.map((r) => `<article class="card"><h2>${esc(r.name)}</h2><p class="copy">${esc(r.idea)}</p>${item("怎样用", r.rule)}${item("适用边界", r.limit)}<div class="space">${ext(r.link, "阅读原文")}</div></article>`).join("")}</div>${onHost ? section("历史研究索引", priv ? pill(priv.topics.length + " 个主题") : "") : ""}${priv ? `<article class="card"><p class="sub">仅索引摘要，未将对话标题当作持仓凭证。</p><div class="row space stack"><input type="search" placeholder="查找主题、公司或关键词" id="search" class="search" aria-label="搜索索引"><select id="topic" aria-label="主题分类">${["全部", ...new Set(priv.topics.map((t) => t.group))].map((t) => `<option>${esc(t)}</option>`).join("")}</select></div><div id="results"></div></article>` : locked()}`
  );
}
function topics() {
  if (!$("#search")) return;
  const term = $("#search").value.toLowerCase(),
    g = $("#topic").value;
  $("#results").innerHTML =
    priv.topics
      .filter(
        (t) =>
          (g === "全部" || t.group === g) &&
          (t.title + t.subject).toLowerCase().includes(term),
      )
      .map((t) =>
        item(t.id + " · " + t.title, t.subject + " · " + t.count + " 回合"),
      )
      .join("") || '<p class="copy">没有符合条件的条目</p>';
}
function setRoute(route) {
  if (experiments.includes(route)) {
    scenario = route;
    page = "replay";
  } else {
    page =
      publicRoutes.includes(route) || (onHost && route === "family")
        ? route
        : "home";
  }
}
function navigate(route, remember = true) {
  setRoute(route);
  const path = publicRoutes.includes(route) ? "/" + route : "/";
  if (remember && location.pathname !== path) history.pushState(null, "", path);
  if (!state) return;
  if (dlg.open) dlg.close();
  render();
  root.focus({ preventScroll: true });
  if (remember) scrollTo(0, 0);
}
window.addEventListener("popstate", () => navigate(publicRoute(), false));
function themeLabel() {
  return theme === "dark" ? "切换到浅色模式" : "切换到深色模式";
}
function render() {
  document.title =
    (page === "family" ? "家庭投资工作台" : pages[page]) + " · HomeFinance";
  $("#nav").innerHTML = Object.entries(pages)
    .filter(([key]) => onHost || key !== "family")
    .map(
      ([k, t]) =>
        `<button data-page="${k}" ${page === k ? 'class="active" aria-current="page"' : ""}>${t}</button>`,
    )
    .join("");
  $("#tools").innerHTML =
    `<button data-act="theme" aria-label="${themeLabel()}" title="${themeLabel()}" class="icon">${icon(theme === "dark" ? "sun" : "moon")}</button>` +
    (onHost
      ? act(priv ? "lock" : "unlock", icon("lock") + (priv ? "锁定" : "解锁"))
      : pill("只读"));
  root.innerHTML = { home, family, market, weekly, library, lab, replay }[
    page
  ]();
  if (page === "replay") mountExperiment();
  if (page === "lab") {
    mountLabTime("#market-lab", state.evolution?.history);
    if (onHost) mountLabTime("#family-lab", priv?.council?.evolution?.history);
  }
  draw();
  if (page === "library") measureEconomics();
  topics();
  if (!onHost)
    document.querySelector("footer span").textContent =
      "HomeFinance · 公开研究";
  $("#foot").textContent = "日期以各来源为准 · 不连接交易账户";
}
function profile() {
  const p = priv.profile || {};
  const fields = {
    cash: "可用现金",
    monthly: "月必要支出",
    due: "单列应付款",
    months: "自定储备月数",
    assets: "可投资资产总额",
    debt: "负债余额",
    direct: "最大发行人直持",
    indirect: "同一发行人间接敞口",
    equity: "权益总额（含直持和间接）",
    cap: "该发行人上限（%）",
    target: "权益目标（%）",
    band: "容忍偏离（百分点）",
  };
  popup(
    `<h2>同日家庭快照</h2><p class="copy">金额统一为人民币。先扣除已重复统计的归属股，未归属权益和自住房不计入。单列应付款排除月开支中已包含的项目。阈值由家庭确定。</p><form id="profile"><div class="pair formgrid space"><label>核对日期<input name="date" type="date" required max="${state.now.slice(0, 10)}" value="${esc(p.date || state.now.slice(0, 10))}"></label>${Object.entries(
      fields,
    )
      .map(
        ([k, t]) =>
          `<label>${t}<input name="${k}" type="number" required step="any" min="0" value="${esc(p[k])}"></label>`,
      )
      .join(
        "",
      )}</div><label class="space"><input type="checkbox" name="checked"> 已按同一天核对所有账户、汇率和穿透持仓</label><p id="err"></p><button class="pill primary">加密保存并复核</button></form>`,
  );
}
function journal() {
  popup(
    `<h2>新增决策记录</h2><form id="journal">${[
      ["action", "执行动作或复盘结论"],
      ["why", "依据、基准和成本"],
      ["kill", "什么证据将推翻决定"],
    ]
      .map(
        ([k, t]) =>
          `<label class="space">${t}<textarea rows="2" name="${k}" maxlength="1000" required></textarea></label>`,
      )
      .join(
        "",
      )}<label class="space">下次复盘<input type="date" name="review" required></label><p id="err"></p><button class="pill primary">加密保存</button></form>`,
  );
}
function clearPrivate() {
  priv = null;
  token = "";
  dlg.close();
  $("#dialogBody").replaceChildren();
}
function lock() {
  clearPrivate();
  history.replaceState(null, "", "/");
  navigate("home");
}
window.addEventListener("pagehide", () => {
  // The browser may keep this document alive in its back/forward cache.
  if (!token && !priv) return;
  clearPrivate();
  navigate(publicRoute(), false);
});
async function load() {
  state = await request("research");
  if (token) {
    const session = token;
    try {
      const result = await request("private");
      if (session !== token) return;
      priv = result;
    } catch (e) {
      if (session !== token) return;
      clearPrivate();
      notify(e.message);
    }
  }
  render();
}
document.addEventListener("click", async (e) => {
  lastUse = Date.now();
  const b = e.target.closest("button");
  if (!b) return;
  const k = b.dataset.act;
  if (k === "retry-week") {
    $("#edition").focus({ preventScroll: true });
    return selectWeek(b.dataset.date);
  }
  if (b.dataset.study) return selectStudy(b);
  if (k?.startsWith("read-")) {
    const target = [...document.querySelectorAll("[data-study]")].find(
      (el) => el.dataset.study === k.slice(5),
    );
    if (target?.getAttribute("aria-expanded") === "true")
      $("#reading").scrollIntoView({ block: "start" });
    else if (target) selectStudy(target);
    return;
  }
  if (k === "close-study")
    return selectStudy($('.study-shelf button[aria-expanded="true"]'));
  if (k === "reset-study") {
    document
      .querySelectorAll(".economics input")
      .forEach((i) => (i.value = i.defaultValue));
    return measureEconomics();
  }
  if (k === "study-note" && priv && state.study) {
    const q = state.study;
    journal();
    const fields = $("#journal").elements;
    fields.namedItem("action").value =
      `[${q.code} · ${q.week} · ${q.version}] ${q.question}`;
    fields.namedItem("why").value = q.evidence;
    fields.namedItem("kill").value = q.counter;
    fields.namedItem("action").focus();
    return;
  }
  if (b.dataset.experiment) return navigate(b.dataset.experiment);
  if (b.dataset.page)
    return navigate(b.dataset.page === "replay" ? scenario : b.dataset.page);
  if (k === "theme") {
    theme = theme === "light" ? "dark" : "light";
    document.documentElement.dataset.theme = theme;
    b.innerHTML = icon(theme === "dark" ? "sun" : "moon");
    b.title = themeLabel();
    b.setAttribute("aria-label", themeLabel());
    localStorage.setItem("theme", theme);
    return;
  }
  if (k === "close") dlg.close();
  if (k === "lock") lock();
  if (k === "unlock") popup(locked());
  if (k === "profile" && priv) profile();
  if (k === "terms" && priv?.council.current) terms();
  if (k === "retire" && priv) retirement();
  if (k === "entry" && priv) journal();
  if (k === "hypothesis" && priv?.review?.thesis) {
    journal();
    const t = priv.review.thesis,
      f = $("#journal").elements;
    f.namedItem("action").value = t.question + " " + t.basis;
    f.namedItem("why").value = t.proofs
      .map(([title, detail, url]) => title + " · " + detail + " " + url)
      .join("\n");
    f.namedItem("kill").value = t.test;
    f.namedItem("review").focus();
  }
  if (k?.startsWith("nav-") && priv) {
    const v = priv.bank[k.slice(4)];
    popup(
      `<h2>${esc(v.name)}</h2><p class="sub">${esc(v.checked)} 采集</p>${table(
        ["日期", "净值", "标签", "来源"],
        v.history
          .slice()
          .reverse()
          .map((r) => [
            r.asof,
            r.price,
            esc(r.labels.join("/")),
            ext(r.url, "官方"),
          ]),
      )}<h3>申赎状态变更</h3>${table(
        ["首次观察", "申购", "赎回"],
        (v.dealingHistory ?? [])
          .slice()
          .reverse()
          .map((r) => [
            esc(r.fetched.slice(0, 10)),
            ...r.dealing.map((s) => esc(s || "待核实")),
          ]),
      )}<p class="sub">仅按资料列示。交易前核对银行当日限额、暂停公告及到账规则。</p>`,
    );
  }
  if (k?.startsWith("span-")) {
    span = Number(k.slice(5));
    return updateQuotes(b);
  }
  if (k?.startsWith("asset-")) return chooseAsset(k.slice(6), b);
  if (k === "refresh") {
    try {
      await load();
      notify("已读取本地最新归档");
    } catch (e) {
      notify(e.message);
    }
  }
});
document.addEventListener("change", async (e) => {
  const el = e.target;
  if (el.id === "edition") return selectWeek(el.value);
  if (el.id === "feed") {
    filter = el.value;
    $("#news").innerHTML = headlines(
      state.news
        .filter((x) => filter === "全部" || x.source === filter)
        .slice(0, 20),
    );
  }
  if (el.id === "topic") topics();
});
document.addEventListener("input", (e) => {
  if (e.target.closest(".economics")) measureEconomics();
  lastUse = Date.now();
  if (e.target.id === "search") topics();
});
document.addEventListener("submit", async (e) => {
  e.preventDefault();
  const f = e.target;
  let data = Object.fromEntries(new FormData(f));
  if (f.id === "retirement") return compareRetirement(data);
  if (f.id === "paper-settings") return;
  if (f.id === "terms") {
    for (const input of f.elements) {
      if (input.type === "number") data[input.name] = Number(input.value);
      if (input.type === "checkbox") data[input.name] = input.checked;
    }
    data.basis = priv.council.basis;
    data.venue = data.currency === "USD" ? "offshore" : "onshore";
    data.fundingDate = priv.profile.date;
    data.pockets = pocketList.map(([venue, currency], i) => {
      const key = (j) => "pool-" + i + "-" + j;
      const r = {
        venue,
        currency,
        settled: data[key(0)],
        reserve: data[key(1)],
        pending: data[key(2)],
        authorized: data[key(3)] === true,
      };
      for (let j = 0; j <= 3; j++) delete data[key(j)];
      return r;
    });
  }
  if (f.id === "profile") {
    for (let k in data) if (k !== "date") data[k] = Number(data[k]);
    data.checked = f.elements.checked.checked;
  }
  const session = token;
  if (!session || !priv) return;
  f.querySelector("button").disabled = true;
  try {
    await request(f.id, data);
    if (session !== token) return;
    const result = await request("private");
    if (session !== token) return;
    priv = result;
    if (f.isConnected) dlg.close();
    render();
    notify("已保存至本机加密记录");
  } catch (err) {
    if (session !== token || !f.isConnected) return;
    const message = f.querySelector("#err");
    if (message) message.textContent = err.message;
    else notify(err.message);
    f.querySelector("button").disabled = false;
  }
});
setInterval(() => {
  if (priv && Date.now() - lastUse > 900000) lock();
}, 10000);
window.addEventListener("resize", draw);
load().catch(() => {
  root.innerHTML =
    '<div class="card space">无法读取本机服务。请检查服务状态并刷新页面。</div>';
});

function retirement() {
  const p = priv.profile;
  const fields = [
    [
      "investable",
      "可用于提款的净资金（元）",
      p ? Math.max(0, priv.decision.net - p.due) : "",
    ],
    ["annual", "每年总开支（元）", p ? p.monthly * 12 : ""],
    ["income", "每年稳定税后收入（元）", ""],
    ["real", "年实际净回报（%）", ""],
    ["horizon", "提款年数", ""],
    ["shock", "首年额外跌幅（%）", ""],
  ];
  popup(
    `<h2>退休现金流压力测试</h2><p class="copy">用今天的购买力衡量。净资金扣除负债和专项用款，开支包含保险、税费和可选消费。仅在此页试算，关闭后不保存。</p><form id="retirement"><div class="pair formgrid space">${fields.map(([k, label, initial]) => `<label>${label}<input name="${k}" type="number" step="${k === "horizon" ? "1" : "any"}" required min="${k === "real" ? -99 : k === "horizon" ? 1 : 0}" max="${["real", "horizon", "shock"].includes(k) ? 100 : 1e13}" value="${initial}"></label>`).join("")}</div><button class="pill primary space">比较两条路径</button></form><div id="paths" aria-live="polite"></div>`,
  );
}
function compareRetirement(data) {
  const a = Object.fromEntries(
    Object.entries(data).map(([k, v]) => [k, Number(v)]),
  );
  const gap = Math.max(0, a.annual - a.income);
  function run(loss) {
    let balance = a.investable * (1 - loss / 100),
      exhaustion;
    for (let y = 1; y <= a.horizon; y++) {
      if (balance < gap) {
        exhaustion = y;
        balance = 0;
        break;
      }
      balance = (balance - gap) * (1 + a.real / 100);
    }
    return [
      loss ? "开局下跌 " + loss + "%" : "无额外冲击",
      exhaustion ? "第 " + exhaustion + " 年" : "期内无缺口",
      money(balance),
    ];
  }
  $("#paths").innerHTML =
    `<div class="space">${table(["情景", "首次资金缺口", "期末余额"], [run(0), run(a.shock)])}</div>${item("年度提款缺口 · " + money(gap), "每年年初提款，余款按固定实际净回报复利。稳定收入高于开支的部分不再投入。压力路径先扣除一次额外跌幅。两条路径均为情景演练，不能据此认定退休目标已达成。")}`;
}

function reviewPanel({ review: r, ledger, receipts }) {
  if (!r) return "";
  const changed = receipts !== r.imports || r.ledgerAsOf !== ledger.asof;
  return (
    section("凭证核对", act("refresh", "重新读取", "link")) +
    `<article class="card evidence"><div class="row stack"><div><h2>${esc(r.checked.slice(0, 10))} 核对记录</h2><p class="copy">${changed ? "账簿或归档已更新，以下是上次结果，需重新核实。" : "历史记录用于追溯，未计入当前家庭快照。"}</p></div>${pill(`本机已归档 ${receipts} 份`)}</div>
 <div class="triple space">${r.checks.map(([title, known, missing]) => `<div class="evidence-row"><h3>${esc(title)}</h3><p>${esc(known)}</p><p><b>还缺什么</b>${esc(missing)}</p></div>`).join("")}</div>
 <details class="space"><summary>${esc(r.title)} · 点击核对分项</summary>${table(
   ["资料日期", "证据位置", "原文数量", "范围与处理"],
   r.versions.map((row) => row.map(esc)),
 )}
 ${r.documents.map((f) => `<div class="sub space">${esc(f.title)} · ${esc(f.pages)} 页 · ${esc(f.id)}</div>`).join("")}
 </details>
 <div class="row section stack"><small>用本机「导入历史资料.command」归档新回单。归档不自动确认余额。</small><button class="textlink" data-experiment="exposure">试算持仓重叠 ${icon("go")}</button></div></article>`
  );
}

// A budget unit represents one year of spending. Cash is carved out of the
// initial balance. Weekly flows settle after the market move, never before it.
function runPath(factors, initial, reserve, flow) {
  let cash = reserve,
    invested = initial - reserve;
  const points = [initial];
  let missed = null;
  for (const factor of factors) {
    invested *= factor;
    const need = Math.max(0, -flow / 52);
    const used = Math.min(cash, need);
    cash -= used;
    invested += flow / 52 + used;
    if (invested < -1e-10 && missed === null) missed = points.length;
    invested = Math.max(0, invested);
    points.push(invested + cash);
  }
  return { points, missed, end: points.at(-1) };
}
function weekFactors(rows) {
  if (
    rows.length !== 261 ||
    rows.some(
      ([d, v], i) =>
        !Number.isFinite(v) ||
        v <= 0 ||
        !Number.isFinite(Date.parse(d)) ||
        (i && Date.parse(d) - Date.parse(rows[i - 1][0]) !== 604800000),
    )
  )
    return null;
  return rows.slice(1).map(([, v], i) => v / rows[i][1]);
}
function startingNeed(factors, cash) {
  // Discount only the withdrawals left after spending the cash reserve.
  let required = 0;
  for (let i = factors.length - 1; i >= 0; i--) {
    const withdrawal = Math.min(1, Math.max(0, i + 1 - cash * 52)) / 52;
    required = (required + withdrawal) / factors[i];
  }
  return required + cash;
}
function compareFunding({ direct, fund, overlap, move }) {
  const w = overlap / 100;
  const cash = 100 - direct - fund;
  return [
    ["保持原样", direct, fund, cash],
    ["动用现金", direct, fund + move, cash - move],
    ["新增储蓄", direct, fund + move, cash],
    ["卖出单股", direct - move, fund + move, cash],
  ].map(([name, d, f, c]) => {
    const total = d + f + c;
    return {
      name,
      total,
      cash: c,
      direct: (100 * d) / total,
      inside: (100 * f * w) / total,
      share: (100 * (d + f * w)) / total,
    };
  });
}
// End of deterministic examples.
function replay() {
  return (
    heading(
      "家庭推演",
      "收益顺序 · 资产穿透 · 原币资金",
      `<div class="seg experiment-tabs">${[
        ["replay", "收益顺序"],
        ["exposure", "持仓重叠"],
        ["portfolios", "六组合"],
      ]
        .map(
          ([k, v]) =>
            `<button class="${scenario === k ? "active" : ""}" aria-pressed="${scenario === k}" data-experiment="${k}">${v}</button>`,
        )
        .join("")}</div>`,
    ) + `<div id="experiment"></div>`
  );
}
function mountExperiment() {
  const host = $("#experiment");
  if (scenario === "portfolios") mountPortfolios(host);
  else if (scenario === "exposure") mountExposure(host);
  else mountSequence(host, state.market.rows);
}
function control(id, name, min, max, step, value) {
  return `<label class="dial" for="${id}"><span>${name}<output id="${id}-out"></output></span><input type="range" id="${id}" min="${min}" max="${max}" step="${step}" value="${value}"></label>`;
}
function mountExposure(host) {
  host.innerHTML = `<article class="card experiment">
 <div class="experiment-header"><div><div class="eyebrow">02 &nbsp; / &nbsp; 资金来源</div><h2>买了宽基，单股风险就降了吗？</h2></div>${pill("假设组合 · 100 份")}</div>
 <div class="experiment-body"><div class="visual">
 <p class="exp-lead">起点有 30 份单股、20 份宽基和 50 份现金。三种做法买入相同金额的宽基。</p>
 <div class="line-key"><span>直接持有</span><span>基金内持有</span></div>
 <div id="bars" aria-live="polite"></div>
 <small>条长表示占总资产比例，刻度上限 50%。浅灰区是余下刻度。</small>
 </div>
 <div class="experiment-aside">
 <div class="exp-finding" id="fund-result" aria-live="polite"></div>
 ${control("overlap", "该股在宽基中的权重", 0, 35, 0.5, 5)}
 ${control("move", "买入宽基的金额", 1, 30, 1, 10)}
 <button class="exp-action" id="zero-overlap">试试完全不重叠的基金</button></div></div>
 <details class="method"><summary>查看计算过程与假设</summary><p>穿透比例 =（直接持有 ＋ 宽基金额 × 该股权重）÷ 总资产。动用存量现金或卖股换基时总额不变。只有从家庭外部新增储蓄，分母才会增加。模型忽略税费、交易限制和价格变化，只检查单一发行人的持有比例。假设权重不代表任何基金的实际披露。</p><div id="exp-book"></div></details></article>`;
  const overlap = $("#overlap"),
    move = $("#move");
  function update() {
    const w = +overlap.value,
      amt = +move.value;
    $("#overlap-out").textContent = fmt(w, 1) + "%";
    $("#move-out").textContent = amt + " 份";
    $("#zero-overlap").textContent = w
      ? "试试完全不重叠的基金"
      : "恢复 5% 假设权重";
    const rows = compareFunding({
      direct: 30,
      fund: 20,
      overlap: w,
      move: amt,
    });
    $("#bars").innerHTML = rows
      .map((r, i) => {
        const difference = r.share - rows[0].share;
        return `<div class="exp-bar"><div><b>${r.name}</b><span>${i ? (Math.abs(difference) < 1e-9 ? "持平" : (difference > 0 ? "+" : "−") + fmt(Math.abs(difference), 2) + " 个百分点") : "起点"}</span><strong>${fmt(r.share)}%</strong></div>
     <div class="exp-track"><i style="width:${2 * r.direct}%"></i><i style="width:${2 * r.inside}%"></i></div></div>`;
      })
      .join("");
    $("#fund-result").innerHTML =
      `<div>用现金买入后，单股占比</div><strong>${w ? "+" + fmt(rows[1].share - rows[0].share) : "不变"}</strong>${w ? " 个百分点" : ""}<p>${w ? "原来的股票还在，基金里又多了一份。" : "即使基金里没有这只股票，现金换成基金也没有扩大分母。"}从外部存入 ${amt} 份，分母才从 100 增至 ${100 + amt}。</p>`;
    $("#exp-book").innerHTML = table(
      ["方式", "总额", "现金", "直接占比", "间接占比", "合计占比"],
      rows.map((r) => [
        r.name,
        r.total,
        r.cash,
        ...[r.direct, r.inside, r.share].map((x) => fmt(x) + "%"),
      ]),
    );
  }
  host.oninput = update;
  $("#zero-overlap").onclick = () => {
    overlap.value = +overlap.value ? 0 : 5;
    update();
  };
  update();
}
function drawSequence(target, a, b, initial) {
  const w = Math.max(245, target.clientWidth),
    h = 246,
    left = 37,
    right = w - 10,
    top = 13,
    bottom = h - 29;
  const min = Math.max(0, Math.floor(Math.min(...a.points, ...b.points) - 0.4));
  const max = Math.ceil(Math.max(...a.points, ...b.points) + 0.4);
  const x = (i) => left + (i / 260) * (right - left),
    y = (v) => bottom - ((v - min) / (max - min)) * (bottom - top);
  const line = (points) =>
    points
      .map((v, i) => `${i ? "L" : "M"}${x(i).toFixed(1)} ${y(v).toFixed(2)}`)
      .join(" ");
  const marks = Array.from({ length: 5 }, (_, i) => {
    const v = min + ((max - min) * i) / 4;
    return `<line x1="${left}" x2="${right}" y1="${y(v)}" y2="${y(v)}"/><text x="${left - 8}" y="${y(v) + 4}" text-anchor="end">${fmt(v, 1)}</text>`;
  }).join("");
  const ticks = Array.from(
    { length: 6 },
    (_, i) =>
      `<text x="${x(i * 52)}" y="${h - 6}" text-anchor="${i === 0 ? "start" : i === 5 ? "end" : "middle"}">${i ? i + " 年" : "起点"}</text>`,
  ).join("");
  const curve = (r, cls) =>
    `<path d="${line(r.points)}" class="${cls}" fill="none"/><circle cx="${right}" cy="${y(r.end)}" r="4.5" class="${cls}"/>`;
  target.innerHTML = `<svg width="100%" height="${h}" viewBox="0 0 ${w} ${h}" role="img" aria-label="横轴为经过的时间，纵轴为余额相当于多少年支出。起点 ${initial} 年，原序终值 ${fmt(a.end)} 年，倒序终值 ${fmt(b.end)} 年"><g class="exp-axis">${marks}${ticks}</g><path class="exp-area" d="${line(a.points)} ${line(
    b.points,
  )
    .replace("M", "L")
    .split("L")
    .slice(1)
    .reverse()
    .map((p) => "L" + p)
    .join(
      "",
    )}Z"/>${curve(b, "alt")}${curve(a, "base")}<g id="scrub" visibility="hidden"><line y1="${top}" y2="${bottom}"/><circle r="5" class="base"/><circle r="5" class="alt"/></g></svg>`;
  const g = target.querySelector("#scrub");
  let pos = 260;
  function point(i) {
    pos = Math.min(260, Math.max(0, i));
    g.setAttribute("visibility", "visible");
    g.setAttribute("transform", `translate(${x(pos)},0)`);
    g.children[1].setAttribute("cy", y(a.points[pos]));
    g.children[2].setAttribute("cy", y(b.points[pos]));
    $("#read-week").textContent = `第 ${pos} 周`;
    $("#read-a").textContent = fmt(a.points[pos]) + " 年";
    $("#read-b").textContent = fmt(b.points[pos]) + " 年";
  }
  function reset() {
    point(260);
    g.setAttribute("visibility", "hidden");
    $("#read-week").textContent = "期末余额";
  }
  target.onpointermove = target.onpointerdown = (e) =>
    point(
      Math.round(
        ((e.clientX - target.getBoundingClientRect().left - left) * 260) /
          (right - left),
      ),
    );
  target.onpointerleave = target.onblur = reset;
  target.onkeydown = (e) => {
    if (["ArrowLeft", "ArrowRight", "Home", "End"].includes(e.key)) {
      e.preventDefault();
      point(
        e.key === "Home"
          ? 0
          : e.key === "End"
            ? 260
            : pos + (e.key === "ArrowLeft" ? -1 : 1),
      );
    }
  };
  reset();
}
function mountSequence(host, markets) {
  const available = markets.filter(
    (r) => ["VT", "SPY", "QQQ"].includes(r.code) && weekFactors(r.data),
  );
  if (!available.length) {
    host.innerHTML =
      '<article class="card">暂缺连续 261 个周收盘价。补齐周线后再推演，不插值。</article>';
    return;
  }
  host.innerHTML = `<article class="card experiment">
 <div class="experiment-header"><div><div class="eyebrow">01 &nbsp; / &nbsp; 收益顺序</div><h2>同样的涨跌，换个顺序会怎样？</h2></div>
 <select id="proxy" aria-label="选择市场代理">${available.map((r) => `<option value="${esc(r.code)}">${esc(r.name)} · ${esc(r.code)}</option>`).join("")}</select></div>
 <div class="experiment-body"><div class="visual">
 <div class="seg exp-mode" role="group" aria-label="现金流方向">${["退休提款", "不存不取", "持续定投"].map((t, i) => `<button data-flow="${i - 1}">${t}</button>`).join("")}</div>
 <div class="line-key"><span>原序 <b id="read-a"></b></span><span>倒序 <b id="read-b"></b></span><small id="read-week"></small></div>
 <div id="timeline" tabindex="0" aria-label="用左右键或在图上滑动查看每周余额"></div>
 <p class="sub" id="period"></p></div>
 <div class="experiment-aside">
 <div class="exp-finding" id="outcome" aria-live="polite"></div>
 ${control("wealth", "起始资产 · 按年支出计", 3, 40, 0.1, 20)}
 ${control("buffer", "从本金中预留现金", 0, 3, 0.5, 0)}
 <button class="exp-action" id="threshold">试试刚好够用的本金</button>
 </div></div>
 <div class="exp-lesson" id="insight"></div>
 <details class="method"><summary>核对口径与逐年余额</summary><p>同一只 ETF 连续 261 个周收盘价，换算成 260 个涨跌倍数。倒序逐周反向排列这些倍数。按 52 周为一年，先计市场涨跌，再于每周末取出或投入全年支出的 1/52。现金零收益，提款时先花现金，不补回，定投只买入 ETF。首次无法足额支付时标记缺口，余额下限为零。</p><p>以固定年支出为单位，未计股息再投、通胀、汇率、税费与交易成本。两条路径都只用于演示，不能估计退休成功率。临界值按选中样本逐周倒推，只覆盖这五年。</p><div id="yearly"></div></details></article>`;
  const wealth = $("#wealth"),
    buffer = $("#buffer"),
    proxy = $("#proxy"),
    target = $("#timeline");
  let flow = -1,
    chart;
  function update() {
    const current = available.find((r) => r.code === proxy.value);
    const f = weekFactors(current.data),
      rev = f.slice().reverse();
    const initial = +wealth.value,
      cash = +buffer.value;
    $("#wealth-out").textContent = fmt(initial, 1) + " 年";
    $("#buffer-out").textContent = fmt(cash * 12, 0) + " 个月";
    for (const el of host.querySelectorAll("[data-flow]")) {
      el.classList.toggle("active", +el.dataset.flow === flow);
      el.setAttribute("aria-pressed", String(+el.dataset.flow === flow));
    }
    const a = runPath(f, initial, cash, flow),
      b = runPath(rev, initial, cash, flow);
    chart = () => drawSequence(target, a, b, initial);
    chart();
    const price = (current.data.at(-1)[1] / current.data[0][1] - 1) * 100;
    $("#period").textContent =
      `${current.stale ? "旧样本 · " : ""}${current.data[0][0]} 至 ${current.data.at(-1)[0]} 当周 · 两组价格累计变化均为 ${price > 0 ? "+" : ""}${fmt(price)}% · TradingView 周线`;
    const gap = (a.end - b.end) * 12,
      equal = Math.abs(gap) < 1e-8;
    const short = a.missed || b.missed;
    const result = short
      ? `<div>第一笔未能付清的支出</div><strong>第 ${Math.min(a.missed ?? Infinity, b.missed ?? Infinity)} 周</strong>`
      : `<div>${equal ? "两条路径期末相差" : "与倒序相比，原序期末" + (gap > 0 ? "多" : "少")}</div><strong>${fmt(Math.abs(gap), 1)}</strong> 个月开支`;
    const miss = (r) => (r.missed ? `第 ${r.missed} 周首次不足` : "全程付清");
    const explanation = short
      ? `原序${miss(a)}，倒序${miss(b)}。`
      : flow === 0
        ? "没有进出资金，同一组涨跌倍数无论怎样排列，终值相同。"
        : flow === 1
          ? "每周定投，全年投入等于一年开支。价格低时买到的份额更多，后续涨跌决定它们的终值。"
          : "每周提取生活费，全年合计一年的开支。现金用完后，低价时需要卖出更多份额。";
    $("#outcome").innerHTML = result + `<p>${explanation}</p>`;
    const bound = [startingNeed(f, cash), startingNeed(rev, cash)];
    $("#insight").innerHTML =
      flow === -1
        ? `<b>只看这五年，起步要多少？</b><span>付清 260 笔开支所需的最低本金，原序约为 ${fmt(bound[0])} 年支出，倒序约为 ${fmt(bound[1])} 年。${cash ? "其中已包含预留的现金。" : "试着改变现金预留量，观察两条门槛怎么移动。"}</span>`
        : `<b>换个角色再看</b><span>把预留现金调到零，分别选择定投和提款。只要两条路径都能付清开支，资金方向对调，期末差额大小相同、方向相反。</span>`;
    $("#yearly").innerHTML = table(
      ["年末", "原序余额 / 年", "倒序余额 / 年"],
      [1, 2, 3, 4, 5].map((i) => [
        i,
        ...[a, b].map((r) =>
          r.missed && r.missed <= 52 * i ? "已有缺口" : fmt(r.points[52 * i]),
        ),
      ]),
    );
    const threshold = $("#threshold");
    const midpoint = Number(((bound[0] + bound[1]) / 2).toFixed(1));
    const canSplit =
      midpoint >= +wealth.min &&
      midpoint <= +wealth.max &&
      midpoint > Math.min(...bound) &&
      midpoint < Math.max(...bound);
    const atStart = initial === 20 && cash === 0;
    threshold.hidden = atStart && !canSplit && flow === -1;
    threshold.textContent =
      atStart && canSplit ? "试试只有一条路径够用的本金" : "恢复初始条件";
    threshold.onclick = () => {
      if (atStart && canSplit) {
        flow = -1;
        wealth.value = midpoint;
      } else {
        wealth.value = 20;
        buffer.value = 0;
        flow = -1;
      }
      update();
    };
  }
  for (const el of host.querySelectorAll("[data-flow]"))
    el.onclick = () => {
      flow = +el.dataset.flow;
      update();
    };
  host.oninput = update;
  proxy.onchange = update;
  update();
  const observer = new ResizeObserver(() => {
    if (target.isConnected) chart();
    else observer.disconnect();
  });
  observer.observe(target);
}

function mountPortfolios(host) {
  const data = state.portfolios,
    forward = data.forward;
  let local = priv?.portfolios;
  const modes = [
    ["weekly", "公开周线"],
    ["forward", "前瞻记账"],
  ];
  if (local?.scenarios?.base) modes.unshift(["history", "家庭研究回放"]);
  const names = sleeveNames;
  const conditions = {
    base: "基础",
    locked: "美元不可投",
    restricted: "集中仓锁定",
    payment: "美元应付增加",
    weaker: "美元升值 10%",
    stronger: "美元贬值 10%",
  };
  let mode = modes[0][0],
    condition = "base",
    selected = "E";
  const buttons = (list, active, attr) =>
    list
      .map(
        ([key, label]) =>
          `<button data-${attr}="${key}" aria-pressed="${key === active}" class="${key === active ? "active" : ""}">${label}</button>`,
      )
      .join("");
  const spread = (x) => (x == null ? "不可比" : (x > 0 ? "+" : "") + fmt(x));
  function paint() {
    const live = mode === "forward",
      hidden = mode === "history";
    const run = live
      ? forward.result
      : (hidden ? local.scenarios : data.weekly)?.[condition];
    const status = forward.invalid
      ? "行情或规则变化，冻结原版"
      : forward.gap
        ? "缺少 " + forward.gap + " 周报价"
        : forward.result
          ? `已记 ${forward.result.dates.length} 个收盘，${Math.max(0, forward.result.dates.length - 1)} 个收益区间`
          : forward.first
            ? `已冻结规则，等待 ${forward.first} 当周收盘`
            : "待初始化";
    const prereg = `<article class="card space"><div class="row"><b>六组合前瞻演练 · 固定版</b>${pill(data.version)}</div><p class="copy">${esc(status)}。按完整周记账，价格缺失时暂停。历史回放不计入实测。</p><p class="sub">独立的 L3 行情预测已结算 ${Number(state.evolution.live || 0)} 周。该计数只用于研究复核。</p>${go("lab", "检查前瞻样本与算法版本")}</article>`;
    host.innerHTML = `<div class="row stack"><div class="seg paper-controls">${buttons(modes, mode, "book")}</div>${pill("不交易 · 不换汇 · 禁止期权")}</div>`;
    if (!hidden) host.innerHTML += shadowPanel(state.evolution?.shadow);
    if (!run) {
      host.innerHTML += prereg;
      return;
    }
    const c = run.settings,
      p = run.paths.find((x) => x.code === selected),
      base = run.paths[2];
    const metrics = run.shortUSD || run.shortCNY;
    const draw = (r) => {
      const all = [0, ...base.points, ...p.points],
        max = Math.max(0.1, ...all),
        min = Math.min(-0.1, ...all);
      const y = (x) => Math.round(12 + (122 * (max - x)) / (max - min)),
        x = (i) => 12 + (616 * (i + 1)) / r.points.length;
      return `<polyline points="12,${y(0)} ${r.points.map((val, i) => x(i) + "," + y(val)).join(" ")}" fill="none" stroke="${r === base ? "var(--muted)" : "var(--blue)"}" stroke-width="2.6" vector-effect="non-scaling-stroke" stroke-linejoin="round" />`;
    };
    host.innerHTML += `<article class="card space"><div class="eyebrow">${esc(run.start)} — ${esc(run.end)} · ${run.dates.length} 个${hidden ? "共同交易日" : "共同周，日期标示周一"}</div>
 <h2>同一笔钱，能在哪里用？</h2>
 <p class="copy">六条路径采用相同的假设起点。A、B 和 F 均为演练，尚无核对完成的家庭成交、正式或否决订单供归因。所有收盘价只用于模拟。</p>
 ${live ? "" : `<div class="seg paper-controls space">${buttons(Object.entries(conditions), condition, "shock")}</div>`}
 <div class="triple space">
 ${summary("合并现金减储备 · 折合元", fmt(run.consolidated, 0), "含异地受限资金，仅用于估值")}
 ${summary("境内人民币缺口", fmt(run.shortCNY, 0), "仅用境内人民币覆盖")}
 ${summary("境外美元缺口", fmt(run.shortUSD, 0), "境内美元不能自动补位")}
 </div>
 <p class="${metrics ? "amber" : "sub"}">${metrics ? "存在当地缺口。六条路径暂停增加风险，合并余额不能替代支付能力。" : "境内人民币与境外美元分别扣除储备和费用，不发生跨境调拨。"} 汇率按每美元人民币 ${fmt(run.openFX, 4)} → ${fmt(run.endFX, 4)} 估值。</p>
 ${
   hidden
     ? `<details class="debate"><summary>带入自己的假设 · 仅本次演练</summary>
 <p class="sub">原币填报。锁定或离开此页即清空，未勾选的权限不会自动放开。系统不会将假设写入家庭快照。</p>
 <form id="paper-settings"><div class="pair formgrid">
 ${Object.entries({
   cny: "境内人民币",
   usd: "境外美元",
   onshoreUSD: "境内美元（锁定）",
   offshoreCNY: "境外人民币（锁定）",
   reserveCNY: "境内人民币储备",
   reserveUSD: "境外美元储备",
   depositCNY: "境内新增人民币",
   depositUSD: "境外新增美元",
   localUnits: "境内宽基份数",
   broadUnits: "境外宽基份数",
   singleUnits: "集中仓股数",
   feeBps: "费用（基点）",
   lookThrough: "美元宽基内同发行人（% · 未知留空）",
 })
   .map(
     ([k, v]) =>
       `<label>${v}<input type="number" name="${k}" min="0" step="${k.endsWith("Units") ? 1 : 0.01}" value="${esc(local.scenarios.base.settings[k])}" ${k === "lookThrough" ? 'max="100"' : "required"}></label>`,
   )
   .join("")}
 </div><label class="space"><input type="checkbox" name="usdAuthorized" ${local.scenarios.base.settings.usdAuthorized ? "checked" : ""}> 假设境外美元可合规投资</label>
 <label class="space"><input type="checkbox" name="saleAllowed" ${local.scenarios.base.settings.saleAllowed ? "checked" : ""}> 假设集中仓可出售</label>
 <p id="paper-error" class="amber"></p><button class="pill primary">重算六条路径</button> <button class="pill" data-reset-paper type="button">恢复演练数据</button></form></details>`
     : ""
 }
 <details class="debate"><summary>资金来源与计算口径</summary>
 <p>初始境内现金 ¥${fmt(c.cny, 0)}，另有境内美元 ${fmt(c.onshoreUSD, 0)} 不参与境外投资。境外美元现金 ${fmt(c.usd, 0)}。期初各自到账 ¥${fmt(c.depositCNY, 0)} 与 US$${fmt(c.depositUSD, 0)}。人民币储备 ${fmt(c.reserveCNY, 0)}，境外美元储备 ${fmt(c.reserveUSD, 0)}。按当期价格估值的期初净值 ¥${fmt(run.initial)}。</p>
 <p>初始境内宽基 ${c.localUnits} 份、境外宽基 ${c.broadUnits} 份、集中仓 ${c.singleUnits} 份。每笔费用 ${c.feeBps} 个基点，境内整百份、境外整份。未计股息、个税和利息，未取得同日穿透权重时留空。</p>
 <p>${hidden ? esc(Object.values(local.symbols).join(" · ")) + "，TradingView 日线及美元兑人民币历史汇率。" : "境内宽基 510300，境外宽基 SPY，集中仓由 QQQ 代理，不代表雇主股。基准估值汇率固定为 7。"} 汇率冲击只改变终点估值。价格回报与回撤均按人民币计。日期为各自市场收盘标签，非同步成交价。</p>
 <p>A 用两地新增款各一半模拟回单。B 只用境内新增款。C 不干预。D 各用本地新增款买宽基。E 在允许时变现集中仓，等到下一个共同观察点结算再买入美元宽基。F 只用境外新增款，不能投资时不计错失收益。</p>
 </details></article>
 <article class="card space"><h2>逐条与不干预对照</h2>
 <p class="sub">选择路径查看价格轨迹和模拟成交。每条只与同一窗口的 C 比较。</p>
 <div class="seg paper-controls">${buttons(
   run.paths.map((r, i) => [r.code, r.code + " " + names[i]]),
   selected,
   "track",
 )}</div>
 <div class="row space"><b>${selected} ${pct(p.change)}</b><span class="muted">C ${fmt(base.change)}%</span><b>差额 · ${spread(p.diff)} 元</b></div>
 <svg class="paper-chart" viewBox="0 0 640 146" preserveAspectRatio="none" role="img" aria-label="所选路径与不干预的人民币估值变化，蓝色为所选组合，灰色为不干预">${draw(base)}${p === base ? "" : draw(p)}</svg>
 <div class="row muted"><small>${esc(run.start)}</small><small>${esc(run.end)}</small></div>
 ${table(
   ["组合", "期末折人民币", "价格回报", "最大回撤", "相对 C（元）", "状态"],
   run.paths.map((r, i) => [
     r.code + " " + names[i],
     fmt(r.nav),
     pct(r.change),
     fmt(r.drawdown) + "%",
     spread(r.diff),
     esc(r.status),
   ]),
 )}
 <p class="sub">${selected} · 期末可见现金 ¥${fmt(p.cashCNY)} 和 US$${fmt(p.cashUSD)}，待结算 US$${fmt(p.pendingUSD)}。按终值美元资产计算的折算差 ¥${spread(p.fxEffect)}。集中仓直持 US$${fmt(p.directUSD)}，基金残余敞口 ${p.insideUSD == null ? "待核" : fmt(p.insideUSD)}。</p>
 ${
   p.trades.length
     ? table(
         ["观察日", "模拟动作", "份额", "原币毛额", "费用"],
         p.trades.map(([day, action, n, value, fee]) => [
           esc(day),
           esc(action),
           n,
           fmt(value),
           fmt(fee),
         ]),
       )
     : "<p>本路径无新增模拟成交。</p>"
 }
 <p class="sub">C 中集中仓的直接价格贡献为 US$${fmt(base.directDeltaUSD)}。E 的差额还含替代资产表现、结算等待和费用。</p>
 </article>${prereg}`;
  }
  host.onsubmit = async (ev) => {
    ev.preventDefault();
    const form = ev.target;
    if (form.id !== "paper-settings" || !priv) return;
    const config = {};
    for (const input of form.querySelectorAll("input")) {
      config[input.name] =
        input.type === "checkbox"
          ? input.checked
          : input.value === ""
            ? null
            : Number(input.value);
    }
    try {
      const reply = await request("simulation", config);
      if (!priv || !host.isConnected || !form.isConnected) return;
      local = reply;
      condition = "base";
      paint();
    } catch (err) {
      if (form.isConnected)
        form.querySelector("#paper-error").textContent =
          "请核对份额、费用、有效余额与输入精度。";
    }
  };
  host.onclick = (ev) => {
    const b = ev.target.closest("button");
    if (!b) return;
    if (b.hasAttribute("data-reset-paper")) {
      local = priv.portfolios;
      condition = "base";
    } else if (b.dataset.book) {
      mode = b.dataset.book;
      condition = "base";
    } else if (b.dataset.shock) condition = b.dataset.shock;
    else if (b.dataset.track) selected = b.dataset.track;
    else return;
    paint();
  };
  paint();
}
