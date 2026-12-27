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
  up: "m5 15 5-5 4 4 6-8m-5 0h5v5",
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
    market: "市场",
    weekly: "周报",
    lab: "复盘",
    library: "资料库",
  };
const onHost = location.hostname === "127.0.0.1";
let state,
  priv,
  token = onHost ? location.hash.slice(1) : "",
  page = token ? "family" : "home",
  code = "VT",
  span = 52,
  chosen,
  filter = "全部",
  lastUse = Date.now(),
  theme =
    localStorage.getItem("theme") ||
    (matchMedia("(prefers-color-scheme:dark)").matches ? "dark" : "light");
if (location.hash) history.replaceState(null, "", "/");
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
let chartInfo;
function plot(values, w, h, big, id) {
  const seq = values.map((v) => v[1]),
    max = Math.max(...seq),
    min = Math.min(...seq),
    pad = (max - min || 1) * 0.09,
    hi = max + pad,
    lo = min - pad;
  const width = w - (big ? 59 : 0),
    height = h - (big ? 30 : 1),
    pts = seq.map((v, i) => [
      1 + (i * (width - 4)) / Math.max(1, seq.length - 1),
      3 + ((hi - v) / (hi - lo)) * (height - 6),
    ]);
  const d = pts
    .map(([x, y], i) => (i ? "L" : "M") + x.toFixed(1) + " " + y.toFixed(1))
    .join(" ");
  const color = big
    ? "var(--blue)"
    : seq.at(-1) >= seq.at(-2)
      ? "var(--up)"
      : "var(--down)";
  const [x, y] = pts.at(-1),
    grid = big
      ? Array.from({ length: 5 }, (_, i) => {
          const yy = 5 + ((height - 9) * i) / 4;
          return `<line x1="1" x2="${width}" y1="${yy}" y2="${yy}" stroke="var(--border)" stroke-dasharray="3 3"/><text x="${w - 1}" y="${yy + 4}" text-anchor="end">${fmt(hi - ((hi - lo) * (yy - 3)) / (height - 6), max < 10 ? 3 : 1)}</text>`;
        }).join("")
      : "";
  const count = w < 440 ? 4 : 6;
  const ticks = big
    ? Array.from({ length: count }, (_, i) => {
        let j = Math.round((i * (seq.length - 1)) / (count - 1)),
          dt = values[j][0];
        return `<text x="${pts[j][0]}" y="${h - 5}" text-anchor="${i === 0 ? "start" : i === count - 1 ? "end" : "middle"}">${seq.length > 80 ? dt.slice(2, 7).replace("-", "/") : dt.slice(5).replace("-", "/")}</text>`;
      }).join("")
    : "";
  if (big) chartInfo = { pts, values, w, h };
  return `<svg role="img" aria-label="${esc(id)} 价格走势" viewBox="0 0 ${w} ${h}" preserveAspectRatio="none"><defs><linearGradient id="fill${id}" x1="0" y1="0" x2="0" y2="1"><stop stop-color="${color}" stop-opacity=".21"/><stop offset="1" stop-color="${color}" stop-opacity="0"/></linearGradient></defs>${grid}${ticks}<path d="${d} L${x} ${height} L1 ${height}Z" fill="url(#fill${id})"/><path d="${d}" fill="none" stroke="${color}" stroke-width="${big ? 2.6 : 1.75}" vector-effect="non-scaling-stroke" stroke-linecap="round" stroke-linejoin="round"/>${big ? `<circle cx="${x}" cy="${y}" r="5" fill="${color}" stroke="var(--paper)" stroke-width="2"/>` : ""}</svg>`;
}
function draw() {
  const el = $("#plot");
  if (!el || !state) return;
  const seq = state.market.rows
    .find((r) => r.code === code)
    .data.slice(-span - 1);
  const w = el.clientWidth,
    h = matchMedia("(max-width:590px)").matches ? 160 : 198;
  el.innerHTML =
    plot(seq, w, h, true, "main") +
    '<div class="cursor" hidden></div><div class="point" hidden></div><div class="hover" hidden></div>';
  let idx = seq.length - 1;
  function show(i) {
    idx = Math.max(0, Math.min(seq.length - 1, i));
    const [x, y] = chartInfo.pts[idx],
      v = seq[idx],
      label = el.lastElementChild;
    for (let t of el.querySelectorAll("div")) {
      t.hidden = false;
      t.style.left = x + "px";
    }
    el.querySelector(".point").style.top = y + "px";
    label.textContent = v[0] + " 周 · " + fmt(v[1], v[1] < 10 ? 3 : 2);
    label.style.left =
      Math.max(0, Math.min(w - label.offsetWidth, x - label.offsetWidth / 2)) +
      "px";
  }
  el.onpointermove = (e) =>
    show(
      Math.round(
        ((e.clientX - el.getBoundingClientRect().left) / (w - 63)) *
          (seq.length - 1),
      ),
    );
  el.onpointerleave = el.onblur = () =>
    el.querySelectorAll("div").forEach((t) => (t.hidden = true));
  el.onkeydown = (e) => {
    if (["ArrowLeft", "ArrowRight"].includes(e.key)) {
      e.preventDefault();
      show(idx + (e.key === "ArrowLeft" ? -1 : 1));
    }
  };
}
function chart() {
  const r =
    state.market.rows.find((r) => r.code === code) ?? state.market.rows[0];
  if (!r) return '<article class="card">等待周线数据</article>';
  code = r.code;
  const seq = r.data.slice(-span - 1),
    gain = (r.close / seq[0][1] - 1) * 100;
  return `<article class="card chart"><div class="row toprow"><div class="flex"><h2>${r.name}</h2>${pill(code)}</div><div class="seg">${[
    [13, "3 个月"],
    [26, "半年"],
    [52, "1 年"],
    [156, "3 年"],
    [260, "5 年"],
  ]
    .map(([n, t]) => act("span-" + n, t, span === n ? "active" : ""))
    .join(
      "",
    )}</div></div><div class="numrow"><strong class="price">${fmt(r.close, r.close < 10 ? 3 : 2)}</strong>${pct(gain)}<small>区间涨跌</small></div><div class="sub">${r.symbol} · ${r.code === "2800" ? "HKD" : r.code === "510300" ? "CNY" : "USD"} · ${r.week} 当周收盘 ${r.stale ? " · 已过期" : ""}</div><div id="plot" tabindex="0" aria-label="用左右方向键浏览周线" class="plot"></div></article>`;
}
const tile = (r) =>
  `<button class="card tile" data-act="asset-${r.code}"><div class="row"><h3>${r.name}</h3>${pill(r.code)}</div><div class="numrow"><b class="metric">${fmt(r.close, r.close < 10 ? 3 : 2)}</b>${pct(r.change)}</div><div class="spark">${plot(r.data.slice(-26), 240, 46, false, r.code)}</div><small>${r.stale ? "已过期 · " : ""}周 RSI &nbsp; ${r.rsi} &nbsp; · &nbsp; ${r.week.slice(5)} 当周</small></button>`;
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
  const dt = new Date(state.now),
    date = dt.toLocaleDateString("zh-CN", {
      month: "long",
      day: "numeric",
      weekday: "long",
    });
  return (
    heading(
      "投资总览",
      date,
      `<span class="dotlabel"><i class="dot"></i>${onHost ? "本机在线" : "研究只读"} &nbsp; · &nbsp; ${state.market.rows.length} 个市场代理</span>`,
    ) +
    `<div class="grid">${chart()}${focus()}</div>${section("全球市场", go("market", "查看全部"))}<div class="tiles">${state.market.rows
      .filter((r) => ["SPY", "510300", "2800", "GLD"].includes(r.code))
      .map(tile)
      .join("")}</div>
 ${section("本周研究", go("weekly", "完整周报"))}<div class="grid"><article class="card"><h2>${esc(state.digest.lead)}</h2><p class="copy">${esc(state.digest.detail)}</p>${headlines(state.digest.items.slice(0, 2))}</article><article class="card"><div class="row"><h2>模型跟踪</h2>${go("lab", "复盘")}</div>${item(state.market.lab.state, "每周保存预测，下一周用实际收盘价评分。")}${item("决策边界", "市场研究不直接改变家庭配置，阈值调整须经家庭确认。")}</article></div>`
  );
}
function market() {
  return (
    heading("全球市场", "TradingView · 已完成周线") +
    `<div class="grid">${chart()}<div class="card"><h2>读图口径</h2>${item("价格变化", "大图显示区间价格变化，卡片显示最近两个可用周收盘之间的变化。均为各自交易货币，未加计分红、汇率与费用。")}${item("周线相对强弱", "按 Wilder 法计算最近 14 周的 RSI。高位和低位都不构成独立的交易指令。")}${item("代表性", "ETF 用于观察市场。上市地、汇率对冲和跟踪偏差都会影响产品比较。")}</div></div>${section("切换观察标的")}<div class="triple">${state.market.rows.map(tile).join("")}</div>`
  );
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
    (p
      ? `${section("同日快照 · " + esc(p.date))}<div class="triple">${summary("可投资资产减负债", money(d.net), "仅含手工核对的范围")}${summary("现金覆盖", fmt(d.coverage, 1) + " 个月", "扣除单列应付款")}${summary("发行人穿透", fmt(d.concentration) + "%", "上限 " + p.cap + "%")}${summary("权益占比", fmt(d.weight) + "%", "目标 " + p.target + "% ± " + p.band + " 个百分点")}${summary("压力情景净值", money(d.stress), "集中发行人 −50%，其余权益 −30%")}${summary("待复核资金上限", money(d.limit), "不自动下单")}</div>`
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
function weekly() {
  const d = chosen || state.digest;
  return (
    heading(
      "每周研究",
      "最近七天 · 按首次归档保留周日版本",
      `<select aria-label="选择周报" id="edition"><option value="">滚动七天</option>${state.editions.map((t) => `<option ${chosen?.end === t ? "selected" : ""}>${esc(t)}</option>`).join("")}</select>`,
    ) +
    `<article class="card hero"><div class="eyebrow">${d.start} — ${d.end} &nbsp; · &nbsp; ${d.newsCount} 条原文</div><h2>${esc(d.lead)}</h2><p class="copy">${esc(d.detail)} 本期模型状态为「${esc(d.lab)}」。</p></article>
 <div class="grid space"><div class="card"><h2>本期原文精选</h2>${headlines(d.items)}</div><article class="card"><h2>市场收盘</h2>${table(
   ["代理", "周变化", "周 RSI"],
   d.assets.map((r) => [esc(r.code), pct(r.change), r.rsi]),
 )}</article></div>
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
function lab() {
  const l = state.market.lab,
    h = l.history;
  return (
    heading("复盘实验室", "全球股票 · 收盘方向检验") +
    `<div class="card hero"><span class="badge">${esc(l.state)}</span><h2>RSI 能改善下一周的判断吗？</h2><p class="copy">周末确认收盘后，用全球股票 ETF 的周线估计下周收涨频率。和只使用历史涨跌频率的基准比较，Brier 分数越低越好。价格方向不等于投资回报，检验结果不触发交易。</p></div>
 <div class="triple space">${summary("逐期历史样本", h.n + " 周", "先积累 156 条已结算样本")}${summary("候选模型", fmt(h.model, 6), "基准 " + fmt(h.base, 6))}${summary("前瞻已结算", l.live.n + " 周", "至少 52 周才进入复核")}</div>
 ${section("检验分段")}<div class="grid"><article class="card">${table(
   ["区段 · 近到远", "候选", "基准", "改善值"],
   l.blocks.map((s, i) => [
     i * 52 + 1 + "–" + (i + 1) * 52 + " 周",
     fmt(s.model, 5),
     fmt(s.base, 5),
     `<span class="${s.edge > 0 ? "up" : "down"}">${fmt(s.edge, 5)}</span>`,
   ]),
 )}<p class="sub">每段 52 个已结算样本，历史总分另含最早的不完整分段。</p></article><article class="card"><h2>升级条件</h2>${item("01  历史一致性", "总分优于基准，最近三段至少两段胜出。")}${item("02  真实前瞻", "提前固化预测。至少 52 周结算后分数仍优于基准。")}${item("03  家庭复核", "重算费用、回撤、税费和汇率。人工签字后才能新建规则版本。")}</article></div>
 ${onHost ? section("家庭决策日志", priv ? act("entry", "记录决策", "pill primary") : "") : ""}${
   priv
     ? `<article class="card">${
         priv.journal.length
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
function library() {
  return (
    heading("研究资料库", "投资方法 · 原始出处与适用边界") +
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
function render() {
  $("#nav").innerHTML = Object.entries(pages)
    .filter(([key]) => onHost || key !== "family")
    .map(
      ([k, t]) =>
        `<button data-page="${k}" ${page === k ? 'class="active" aria-current="page"' : ""}>${t}</button>`,
    )
    .join("");
  $("#tools").innerHTML =
    `<button data-act="theme" aria-label="切换明暗模式" class="icon">${icon(theme === "dark" ? "sun" : "moon")}</button>` +
    (onHost
      ? act(priv ? "lock" : "unlock", icon("lock") + (priv ? "锁定" : "解锁"))
      : pill("只读"));
  root.innerHTML = { home, family, market, weekly, library, lab }[page]();
  draw();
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
function lock() {
  priv = null;
  token = "";
  dlg.close();
  $("#dialogBody").replaceChildren();
  page = "home";
  render();
  scrollTo(0, 0);
}
async function load() {
  state = await request("research");
  if (token) {
    try {
      priv = await request("private");
    } catch (e) {
      token = "";
      priv = null;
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
  if (b.dataset.page) {
    page = b.dataset.page;
    render();
    scrollTo(0, 0);
    return;
  }
  if (k === "theme") {
    theme = theme === "light" ? "dark" : "light";
    document.documentElement.dataset.theme = theme;
    localStorage.setItem("theme", theme);
  }
  if (k === "close") dlg.close();
  if (k === "lock") lock();
  if (k === "unlock") popup(locked());
  if (k === "profile" && priv) profile();
  if (k === "retire" && priv) retirement();
  if (k === "entry" && priv) journal();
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
    render();
  }
  if (k?.startsWith("asset-")) {
    code = k.slice(6);
    render();
    scrollTo(0, 0);
  }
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
  if (el.id === "edition") {
    chosen = el.value ? await request("week/" + el.value) : null;
    render();
  }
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
  lastUse = Date.now();
  if (e.target.id === "search") topics();
});
document.addEventListener("submit", async (e) => {
  e.preventDefault();
  const f = e.target;
  let data = Object.fromEntries(new FormData(f));
  if (f.id === "retirement") return compareRetirement(data);
  if (f.id === "profile") {
    for (let k in data) if (k !== "date") data[k] = Number(data[k]);
    data.checked = f.elements.checked.checked;
  }
  f.querySelector("button").disabled = true;
  try {
    await request(f.id, data);
    priv = await request("private");
    dlg.close();
    render();
    notify("已保存至本机加密记录");
  } catch (err) {
    $("#err").textContent = err.message;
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
