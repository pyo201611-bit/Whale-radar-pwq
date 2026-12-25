/* 🐋 고래 포지션 레이더 + ☀️ 아침 브리핑 — 독립 PWA 프런트엔드 (의존성 없음) */
(function () {
  "use strict";

  var APP_VERSION = "1.2.0";
  var HORIZONS = [1, 4, 12, 24, 48];
  var TF_LIST = ["1H", "4H"];
  var VIEWS = ["ALL", "BTC", "ETH"];
  var DISCLAIMER = "공개 온체인·거래소 데이터 기반 참고 지표이며 투자 권유가 아닙니다.";

  var SIG_ROW = {
    oi1h_trend: "1H OI 급변(±3.5%)",
    oi4h_trend: "4H OI 급변(±6.0%)",
    taker_buy: "테이커 매수(≥1.60 → 롱)",
    taker_sell: "테이커 매도(≤0.62 → 숏)",
    ls_surge: "계정비 +10% 급등(→ 숏)",
    ls_drop: "계정비 −10% 급락(→ 롱)",
    fund_surge: "펀딩 급등(→ 숏)",
    fund_drop: "펀딩 급락(→ 롱)",
    fund_high: "펀딩 고수준(→ 숏)",
    fund_neg: "펀딩 마이너스(→ 롱)",
    whale_net: "고래 순포지션"
  };
  var SIG_PHRASE = {
    oi1h_trend: "1H OI 급변 시 추세 추종",
    oi4h_trend: "4H OI 급변 시 추세 추종",
    taker_buy: "테이커 매수 시 롱",
    taker_sell: "테이커 매도 시 숏",
    ls_surge: "계정비 급등 시 숏",
    ls_drop: "계정비 급락 시 롱",
    fund_surge: "펀딩 급등 시 숏",
    fund_drop: "펀딩 급락 시 롱",
    fund_high: "펀딩 고수준 시 숏",
    fund_neg: "펀딩 마이너스 시 롱",
    whale_net: "고래 순포지션"
  };
  var VIEW_LABEL = { ALL: "BTC+ETH 합산", BTC: "BTC", ETH: "ETH" };

  var state = {
    tab: "radar",
    S: null, HR: null, B: null, LQ: null,
    horizon: 24, coin: "BTC", tf: "1H",
    hitCoin: "ALL", hitHorizon: 24,
    lqCoin: "BTC",
    radarOffline: false, briefingOffline: false, lqOffline: false,
    radarMock: false, briefingMock: false,
    radarLoading: false, briefingLoading: false, lqLoading: false,
    lastRadarFetch: 0, lastBriefingFetch: 0, lastLqFetch: 0
  };
  try {
    var saved = JSON.parse(localStorage.getItem("wr_state") || "{}");
    if (saved.horizon && HORIZONS.indexOf(+saved.horizon) >= 0) state.horizon = +saved.horizon;
    if (saved.coin === "BTC" || saved.coin === "ETH") state.coin = saved.coin;
    if (saved.tf === "1H" || saved.tf === "4H") state.tf = saved.tf;
    if (saved.hitCoin && VIEWS.indexOf(saved.hitCoin) >= 0) state.hitCoin = saved.hitCoin;
    if (saved.hitHorizon && HORIZONS.indexOf(+saved.hitHorizon) >= 0) state.hitHorizon = +saved.hitHorizon;
    if (saved.tab === "briefing") state.tab = "briefing";
    if (saved.tab === "liqmap") state.tab = "liqmap";
    if (saved.lqCoin === "BTC" || saved.lqCoin === "ETH" || saved.lqCoin === "SOL") state.lqCoin = saved.lqCoin;
  } catch (e) {}
  try { sessionStorage.removeItem("wr_coin"); } catch (e) {}
  // 고래 보기 방식(고래별 / 최신 변화순)과 코인 필터는 탭을 닫을 때까지만 기억한다.
  var whaleView = "whale";
  var whaleCoinFilter = "ALL";
  try {
    var swv = sessionStorage.getItem("wr_wview");
    if (swv === "whale" || swv === "recent") whaleView = swv;
    var swc = sessionStorage.getItem("wr_wcoin");
    if (swc) whaleCoinFilter = swc;
  } catch (e) {}
  function saveState() {
    try {
      localStorage.setItem("wr_state", JSON.stringify({
        horizon: state.horizon, coin: state.coin, tf: state.tf,
        hitCoin: state.hitCoin, hitHorizon: state.hitHorizon, tab: state.tab, lqCoin: state.lqCoin
      }));
    } catch (e) {}
  }

  function $(id) { return document.getElementById(id); }
  function esc(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }
  function isNum(v) { return typeof v === "number" && isFinite(v); }
  function fmtUsd(v) {
    if (!isNum(v)) return "—";
    var a = Math.abs(v), s = v < 0 ? "−" : "";
    if (a >= 1e9) return s + "$" + (a / 1e9).toFixed(2) + "B";
    if (a >= 1e6) return s + "$" + (a / 1e6).toFixed(a >= 1e8 ? 0 : 1) + "M";
    if (a >= 1e3) return s + "$" + (a / 1e3).toFixed(a >= 1e5 ? 0 : 1) + "K";
    return s + "$" + a.toFixed(2);
  }
  function fmtPrice(v) {
    if (!isNum(v)) return "—";
    if (v >= 1000) return v.toLocaleString("en-US", { maximumFractionDigits: 1 });
    if (v >= 1) return v.toLocaleString("en-US", { maximumFractionDigits: 2 });
    return v.toLocaleString("en-US", { maximumFractionDigits: 6 });
  }
  function fmtPx(v) {
    if (!isNum(v)) return "—";
    if (v >= 1000) return Math.round(v).toLocaleString("en-US");
    return fmtPrice(v);
  }
  function fmtUsdShort(v) { return fmtUsd(v).replace(/\.0(M|K|B)$/, "$1"); }
  function fmtSize(v) {
    if (!isNum(v)) return "—";
    var a = Math.abs(v);
    return v.toLocaleString("en-US", { maximumFractionDigits: a >= 1000 ? 1 : a >= 10 ? 2 : 4 });
  }
  function fmtPct(v, d) {
    if (!isNum(v)) return "—";
    return (v > 0 ? "+" : v < 0 ? "−" : "") + Math.abs(v).toFixed(d == null ? 2 : d) + "%";
  }
  function fmtSignedPct(v, d) { return fmtPct(v, d == null ? 1 : d); }
  function fmtWon(v) {
    if (!isNum(v)) return "—";
    return v.toLocaleString("ko-KR", { maximumFractionDigits: 0 }) + "원";
  }
  function fmtKst(epochSec) {
    if (!epochSec) return "—";
    try {
      return new Date(epochSec * 1000).toLocaleString("ko-KR", {
        timeZone: "Asia/Seoul", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hour12: false
      });
    } catch (e) { return new Date(epochSec * 1000).toISOString().slice(5, 16).replace("T", " "); }
  }
  function fmtBarKst(ms) { return fmtKst(Math.floor(ms / 1000)) + " KST"; }
  // 고래 포지션 변경 시각 표시: 방금 전 / N분 전 / N시간 전 / N일 전
  function fmtRelTime(tsSec) {
    if (!isNum(tsSec) || tsSec <= 0) return "";
    var diff = Math.max(0, Math.floor(Date.now() / 1000 - tsSec));
    if (diff < 60) return "방금 전";
    if (diff < 3600) return Math.floor(diff / 60) + "분 전";
    if (diff < 86400) return Math.floor(diff / 3600) + "시간 전";
    return Math.floor(diff / 86400) + "일 전";
  }
  function fmtAbsKst(tsSec) {
    if (!isNum(tsSec) || tsSec <= 0) return "";
    try {
      var k = new Date((tsSec * 1000) + 9 * 3600 * 1000);
      var mm = k.getUTCMonth() + 1;
      var dd = k.getUTCDate();
      var hh = String(k.getUTCHours()).padStart(2, "0");
      var mi = String(k.getUTCMinutes()).padStart(2, "0");
      return mm + "/" + dd + " " + hh + ":" + mi + " KST";
    } catch (e) { return ""; }
  }
  function posActionLabel(ca, cs) {
    var m = { new: "신규", add: "추가", trim: "일부청산", flip: "반전", chg: "변경" };
    var lbl = m[ca] || "변경";
    return cs === "s" ? "관측 " + lbl : lbl;
  }
  function copyAddr(addr) {
    if (!addr) return;
    var done = function () { toast("주소를 복사했습니다"); };
    var fail = function () { toast("복사하지 못했습니다"); };
    try {
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(addr).then(done).catch(fail);
        return;
      }
    } catch (e) {}
    try {
      var ta = document.createElement("textarea");
      ta.value = addr; ta.style.position = "fixed"; ta.style.opacity = "0";
      document.body.appendChild(ta); ta.select(); document.execCommand("copy"); document.body.removeChild(ta); done();
    } catch (e2) { fail(); }
  }
  function ageText(epochSec) {
    if (!epochSec) return "";
    var sec = Math.max(0, Math.floor(Date.now() / 1000) - epochSec);
    if (sec < 60) return sec + "초 전 갱신";
    if (sec < 3600) return Math.floor(sec / 60) + "분 전 갱신";
    return Math.floor(sec / 3600) + "시간 " + Math.floor((sec % 3600) / 60) + "분 전 갱신";
  }
  function retCls(v) { return !isNum(v) ? "ret-zero" : v > 0 ? "up" : v < 0 ? "down" : ""; }
  function retHtml(v) { return '<span class="mono ' + retCls(v) + '">' + fmtPct(v) + "</span>"; }

  // ───────────── 과거 적중률 도우미 ─────────────
  function hrBook() { return (state.HR && state.HR.signals) ? state.HR : null; }
  function sigById(id) {
    var HR = hrBook();
    if (!HR || !id) return null;
    for (var i = 0; i < HR.signals.length; i++) if (HR.signals[i].id === id) return HR.signals[i];
    return null;
  }
  function rawCell(sig, view, h) {
    if (!sig || sig.unverified) return null;
    var c = ((sig.coins || {})[view] || {})[String(h)];
    return c || { n: 0 };
  }
  function shortWinOf(sig, view, key) {
    if (!sig || sig.unverified || !sig.coins) return null;
    var c = sig.coins[view];
    return (c && c.short_win_avg) ? (c.short_win_avg[key] || null) : null;
  }
  function swValid(sw) {
    return !!(sw && sw.n_total && sw.n_win > 0 && isNum(sw.win_mfe_avg_pct) && isNum(sw.win_close_avg_pct));
  }
  function winsOf(c) {
    if (!c || !c.n) return null;
    if (c.excursion && c.excursion.wins_only && isNum(c.excursion.wins_only.n)) return c.excursion.wins_only.n;
    return Math.round(c.n * c.hit_pct / 100);
  }
  function accCls(pct) {
    if (!isNum(pct)) return "a-none";
    if (pct >= 70) return "a-good";
    if (pct >= 55) return "a-mid";
    if (pct > 45) return "a-half";
    return "a-bad";
  }
  function accState(c) {
    if (!c || !c.n) return { cls: "a-none", bar: "none", emoji: "—", label: "표본 없음" };
    var pr = Math.round(c.hit_pct), k = accCls(pr);
    if (k === "a-good") return { cls: k, bar: "good", emoji: "🟢", label: "정확도 높음" };
    if (k === "a-mid") return { cls: k, bar: "mid", emoji: "🟠", label: "보통" };
    if (k === "a-half") return { cls: k, bar: "low", emoji: "⚪", label: "반반" };
    return { cls: k, bar: "bad", emoji: "🔴", label: "역지표", reverse: true };
  }
  function accPctTxt(c) { return Math.round(c.hit_pct) + "%"; }
  function revTxt(c) { return "반대로 갈 확률 " + Math.round(100 - c.hit_pct) + "%"; }
  function countTxt(c) {
    if (!c || !c.n) return "표본 없음";
    if (c.n < 10) return "표본 " + c.n + "번";
    var w = winsOf(c);
    return c.n + "번 중 " + (w == null ? "?" : w) + "번";
  }
  function excP90(a) {
    return (a && a.cell && a.cell.excursion && a.cell.excursion.all && isNum(a.cell.excursion.all.mae_p90))
      ? a.cell.excursion.all.mae_p90 : null;
  }
  function metaJoin(items) {
    return items.map(function (t, i) {
      return '<span class="meta-item">' + t + (i < items.length - 1 ? '<span class="meta-sep"> · </span>' : "") + "</span>";
    }).join("");
  }

  // ───────────── 판단 점수 + 적중률 가중 ─────────────
  function adjForCoin(coin, horizon) {
    var sc = state.S && state.S.scores && state.S.scores[coin];
    if (!sc) return null;
    var items = (sc.components || []).map(function (c) {
      var sigId = c.signal_id || null;
      var sig = sigById(sigId);
      var out = { comp: c, sigId: sigId, sig: sig, weight: c.weight || 0, base: (c.value || 0) * (c.weight || 0), included: false, adj: 0 };
      if (!sig) { out.missing = true; return out; }
      if (sig.unverified) { out.unverified = true; return out; }
      var cell = rawCell(sig, "ALL", horizon);
      if (!cell || !cell.n) { out.empty = true; return out; }
      out.cell = cell;
      out.p = cell.hit_pct / 100;
      out.e = (out.p - 0.5) * 2;
      out.d = Math.min(1, cell.n / 20);
      out.adj = out.base * out.e * out.d;
      out.included = true;
      return out;
    });
    var tot = 0, wsum = 0;
    items.forEach(function (a) {
      if (a.included) { tot += a.adj; wsum += a.weight * Math.abs(a.e) * a.d; }
    });
    if (!(wsum > 0)) return { score: null, score100: null, items: items, wsum: 0 };
    var score = tot / wsum;
    return { score: score, score100: Math.round(score * 100), items: items, wsum: wsum };
  }
  function accSummary(adjRes) {
    if (!adjRes || !adjRes.items) return null;
    var wsum = 0, psum = 0, hits = 0, nsum = 0, cnt = 0;
    var tp3 = { mfe: 0, close: 0, w: 0 }, tp12 = { mfe: 0, close: 0, w: 0 };
    adjRes.items.forEach(function (a) {
      if (!a || a.unverified || a.missing || a.empty || !a.cell || !a.cell.n) return;
      var w = (a.weight || 0) * (a.d || 0);
      if (!(w > 0) || !isNum(a.cell.hit_pct)) return;
      wsum += w; psum += a.cell.hit_pct * w;
      hits += (winsOf(a.cell) || 0); nsum += a.cell.n; cnt++;
      [["w3h", tp3], ["w12h", tp12]].forEach(function (pair) {
        var sw = shortWinOf(a.sig, "ALL", pair[0]);
        var acc = pair[1];
        if (sw && sw.n_win > 0 && isNum(sw.win_mfe_avg_pct) && isNum(sw.win_close_avg_pct)) {
          acc.mfe += sw.win_mfe_avg_pct * w; acc.close += sw.win_close_avg_pct * w; acc.w += w;
        }
      });
    });
    if (!(wsum > 0)) return null;
    function pack(t) { return t.w > 0 ? { mfe: Math.round(t.mfe / t.w * 100) / 100, close: Math.round(t.close / t.w * 100) / 100 } : null; }
    return { pct: Math.round(psum / wsum), hits: hits, n: nsum, count: cnt, tp3: pack(tp3), tp12: pack(tp12) };
  }
  function stanceInfo(score) {
    if (!isNum(score)) return { stance: "neutral", label: "과거 통계 부족", strong: false };
    if (score >= 0.15) return { stance: "long", label: "수급 우위 · 롱 쪽", strong: score >= 0.45 };
    if (score <= -0.15) return { stance: "short", label: "수급 우위 · 숏 쪽", strong: score <= -0.45 };
    return { stance: "neutral", label: "뚜렷한 우위 없음", strong: false };
  }
  // OI 방향 배지: 같은 기간 OI 변화율 + 같은 완료봉 가격 변화율 조합으로 롱/숏 우세를 추정.
  // OI 자체는 롱+숏 합산 잔고라 가격 방향과 함께 해석한다(±0.05% 미만 또는 값 없음 → 중립/보합).
  function oiDirInfo(oiChg, pxChg) {
    var EPS = 0.05;
    if (!isNum(oiChg) || !isNum(pxChg)) {
      return { cls: "neutral", badge: "중립 · 데이터 없음", line: "같은 기간 가격 변화율이 없어 롱/숏 우세를 판단하지 않습니다." };
    }
    if (Math.abs(oiChg) < EPS || Math.abs(pxChg) < EPS) {
      return { cls: "neutral", badge: "중립 · 보합", line: "OI 또는 가격 변화가 ±0.05% 미만이라 롱/숏 우세를 보류합니다." };
    }
    if (oiChg > 0 && pxChg > 0) return { cls: "up", badge: "롱 우세", line: "신규 롱 유입 · 상승 추종" };
    if (oiChg > 0 && pxChg < 0) return { cls: "down", badge: "숏 우세", line: "신규 숏 유입 · 하락 추종" };
    if (oiChg < 0 && pxChg > 0) return { cls: "neutral", badge: "롱/숏 중립 · 숏 청산", line: "숏 커버 반등" };
    return { cls: "neutral", badge: "롱/숏 중립 · 롱 청산", line: "롱 스퀴즈 하락" };
  }
  // 요약 리스트의 OI 급변 행 라벨용: 현재 코인·같은 기간의 OI 변화율 + 가격 변화율로 방향을 짧게
  // →롱 / →숏 / →숏청산 / →롱청산 / →중립
  function oiDirShort(coin, sigId) {
    var tfKey = sigId === "oi4h_trend" ? "4H" : "1H";
    var okx = (state.S && state.S.okx ? state.S.okx[coin] : null) || {};
    var oi = (okx.oi || {})[tfKey] || {};
    var pxRef = tfKey === "4H" ? (okx.price_4h || null) : (okx.price_1h || null);
    var oc = isNum(oi.change_pct) ? oi.change_pct : null;
    var pc = pxRef && isNum(pxRef.change_pct) ? pxRef.change_pct : null;
    var d = oiDirInfo(oc, pc);
    var sh = "중립";
    if (d.cls === "up") sh = "롱";
    else if (d.cls === "down") sh = "숏";
    else if (d.badge.indexOf("숏 청산") >= 0) sh = "숏청산";
    else if (d.badge.indexOf("롱 청산") >= 0) sh = "롱청산";
    return { short: sh, dir: d };
  }
  function thresholdState(coin, c) {
    var okx = (state.S.okx || {})[coin] || {};
    var ctx = (state.S.ctx || {})[coin] || {};
    if (c.key === "taker") {
      var tk = (okx.taker || {})["1H"];
      if (!tk || !isNum(tk.ratio)) return null;
      return { met: tk.ratio >= 1.6 || tk.ratio <= 0.62, sid: tk.ratio >= 1.6 ? "taker_buy" : "taker_sell" };
    }
    if (c.key === "ls") {
      var ls = (okx.ls || {})["1H"];
      if (!ls || !isNum(ls.change_pct)) return null;
      return { met: Math.abs(ls.change_pct) >= 10, sid: ls.change_pct >= 0 ? "ls_surge" : "ls_drop" };
    }
    if (c.key === "funding") {
      var f = ctx.funding_1h_pct;
      if (!isNum(f)) return null;
      return { met: f >= 0.004 || f <= -0.002, sid: f >= 0 ? "fund_high" : "fund_neg" };
    }
    if (c.key === "oi") {
      var oi = (okx.oi || {})["1H"];
      if (!oi || !isNum(oi.change_pct)) return null;
      return { met: Math.abs(oi.change_pct) >= 3.5, sid: "oi1h_trend" };
    }
    return null;
  }

  // ───────────── SVG 미니 차트 ─────────────
  function svgLine(vals, colorVar) {
    var pts = (vals || []).filter(isNum);
    if (pts.length < 2) return "";
    var w = 120, h = 34, pad = 3;
    var min = Math.min.apply(null, pts), max = Math.max.apply(null, pts);
    var span = (max - min) || 1;
    var d = pts.map(function (v, i) {
      var x = pad + (w - 2 * pad) * i / (pts.length - 1);
      var y = pad + (h - 2 * pad) * (1 - (v - min) / span);
      return (i ? "L" : "M") + x.toFixed(1) + " " + y.toFixed(1);
    }).join(" ");
    return '<svg class="spark" viewBox="0 0 ' + w + " " + h + '" preserveAspectRatio="none" aria-hidden="true">' +
      '<path d="' + d + '" fill="none" stroke="' + (colorVar || "var(--accent)") + '" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/></svg>';
  }

  // ───────────── 오프라인 샘플 데이터 ─────────────
  function mockRadar() {
    var now = Math.floor(Date.now() / 1000);
    function lsSeries(base) {
      var arr = []; for (var i = 0; i < 12; i++) arr.push([(now - (11 - i) * 3600) * 1000, +(base + Math.sin(i) * 0.12).toFixed(2)]); return arr;
    }
    function sparkSeries(base, step) {
      var arr = []; for (var i = 0; i < 12; i++) arr.push([(now - (11 - i) * 3600) * 1000, Math.round(base * (1 + Math.sin(i * 0.7) * step))]); return arr;
    }
    var btcCtx = { mark: 48526, prev_day: 44958, change_24h_pct: 7.94, funding_1h: 0.0000125, funding_1h_pct: 0.00125, funding_8h_pct: 0.01, oi_coin: 49634, oi_usd: 2408965843, day_ntl_vlm: 3752306584, premium: -0.0002 };
    var ethCtx = { mark: 1563.75, prev_day: 1478.6, change_24h_pct: 5.76, funding_1h: 0.0000125, funding_1h_pct: 0.00125, funding_8h_pct: 0.01, oi_coin: 724057, oi_usd: 1132204120, day_ntl_vlm: 818150305, premium: -0.0005 };
    var okxBtc = {
      ls: { "1H": { latest: 2.19, prev: 2.16, change_pct: 1.39, avg30d: 2.31, series: lsSeries(2.2), ts: (now - 1800) * 1000 } },
      taker: { "1H": { buy: 61536791, sell: 80934724, ratio: 0.76, buy_share_pct: 43.2, prev_ratio: 0.81, series: sparkSeries(70e6, 0.25).map(function (p, i) { return [p[0], Math.round(p[1]), Math.round(p[1] * 1.2)]; }), ts: (now - 1800) * 1000 } },
      oi: { "1H": { latest_usd: 1414851341, prev_usd: 1416062807, change_pct: -0.09, series: sparkSeries(1.41e9, 0.01), ts: (now - 1800) * 1000 } },
      price_1h: { ts: (now - 1800) * 1000, open: 47038.1, close: 48018.7, change_pct: 2.08 },
      price_4h: { ts: (now - 14400) * 1000, open: 46200.5, close: 47150.2, change_pct: 2.06 }
    };
    var okxEth = {
      ls: { "1H": { latest: 2.87, prev: 2.97, change_pct: -3.37, avg30d: 2.94, series: lsSeries(2.9), ts: (now - 1800) * 1000 } },
      taker: { "1H": { buy: 38536791, sell: 50034724, ratio: 0.77, buy_share_pct: 43.5, prev_ratio: 0.8, series: sparkSeries(44e6, 0.25).map(function (p, i) { return [p[0], Math.round(p[1]), Math.round(p[1] * 1.2)]; }), ts: (now - 1800) * 1000 } },
      oi: { "1H": { latest_usd: 1132204120, prev_usd: 1123500000, change_pct: 0.77, series: sparkSeries(1.13e9, 0.01), ts: (now - 1800) * 1000 } },
      price_1h: { ts: (now - 1800) * 1000, open: 1520.5, close: 1560.2, change_pct: 2.61 },
      price_4h: { ts: (now - 14400) * 1000, open: 1498.0, close: 1535.0, change_pct: 2.47 }
    };
    function agg(coin) {
      var longU = coin === "BTC" ? 421.5e6 : 182.3e6, shortU = coin === "BTC" ? 155.2e6 : 276.7e6;
      return { long_usd: longU, short_usd: shortU, net_usd: longU - shortU, total_usd: longU + shortU, long_n: 7, short_n: 4, long_share: longU / (longU + shortU), net_ratio: (longU - shortU) / (longU + shortU), mark: coin === "BTC" ? 48526 : 1563.75 };
    }
    var wList = [
      {
        addr: "0xmock0000000000000000000000000000000000001", short: "0xmock…0001", account_value: 42100000, total_ntl: 312000000, long_ntl: 245000000, short_ntl: 67000000, net: 178000000, upnl: 1245000, n_positions: 3, tags: ["month_pnl"],
        style: "day", style_label: "단타", style_note: "일 회전 0.68배 · 방금 활동", last_ct: now - 240,
        positions: [
          { coin: "BTC", side: "long", size: 3200, notional: 155000000, entry: 44100, liq: 38200, lev: 5, upnl: 1420000, roe_pct: 4.8, ct: now - 240, ca: "add", cs: "f", ot: now - 7200 },
          { coin: "ETH", side: "long", size: 42000, notional: 90000000, entry: 1420, liq: 1190, lev: 4, upnl: 600000, roe_pct: 3.1, ct: now - 4200, ca: "new", cs: "f", ot: now - 4200 },
          { coin: "SOL", side: "short", size: 210000, notional: 67000000, entry: 152, liq: 171, lev: 3, upnl: -110000, roe_pct: -1.9 }
        ]
      },
      {
        addr: "0xmock0000000000000000000000000000000000002", short: "0xmock…0002", account_value: 18700000, total_ntl: 168000000, long_ntl: 61000000, short_ntl: 107000000, net: -46000000, upnl: -210000, n_positions: 2, tags: ["week_pnl"],
        style: "swing", style_label: "스윙", style_note: "일 회전 0.12배 · 3h 전 활동", last_ct: now - 10800,
        positions: [
          { coin: "ETH", side: "short", size: 54000, notional: 107000000, entry: 1610, liq: 1790, lev: 5, upnl: -180000, roe_pct: -3.2, ct: now - 10800, ca: "trim", cs: "f" },
          { coin: "BTC", side: "long", size: 1300, notional: 61000000, entry: 46200, liq: 40500, lev: 3, upnl: 120000, roe_pct: 1.1 }
        ]
      }
    ];
    var snap = {
      ok: true, version: "pwa-1", as_of: now, generated_at: new Date(now * 1000).toISOString(),
      ctx: { BTC: btcCtx, ETH: ethCtx },
      okx: { BTC: okxBtc, ETH: okxEth },
      whales: {
        count: 2, list: wList,
        agg: { all: { long_usd: 603.8e6, short_usd: 431.9e6, net_usd: 171.9e6, total_usd: 1035.7e6, long_n: 9, short_n: 5, long_share: 0.583, net_ratio: 0.166, mark: null }, BTC: agg("BTC"), ETH: agg("ETH") }
      },
      scores: {},
      errors: ["sample-data"], __mock: true,
      sources: { note: "오프라인 샘플 데이터", disclaimer: DISCLAIMER }
    };
    ["BTC", "ETH"].forEach(function (coin) {
      var ctx = snap.ctx[coin], okx = snap.okx[coin], w = snap.whales.agg[coin];
      var wv = Math.max(-1, Math.min(1, w.net_ratio));
      var tk = okx.taker["1H"], share = tk.buy / (tk.buy + tk.sell), tv = Math.max(-1, Math.min(1, 2 * share - 1));
      var ls = okx.ls["1H"], rel = ls.latest / ls.avg30d - 1;
      var lv = -0.5 * Math.max(-1, Math.min(1, rel * 2)) - 0.5 * Math.max(-1, Math.min(1, (ls.latest - 1.5) / 1.5));
      var fv = -Math.max(-1, Math.min(1, ctx.funding_1h / 0.00004));
      var oichg = okx.oi["1H"].change_pct, pchg = okx.price_1h.change_pct;
      var mag = Math.max(0, Math.min(1, Math.abs(oichg) / 3.5));
      var ov = (pchg >= 0 ? 1 : -1) * mag * (oichg >= 0 ? 1 : -0.5);
      var comps = [
        { key: "whale", label: "고래 순포지션", value: +wv.toFixed(3), weight: 0.30, contrib: +(wv * 0.30).toFixed(3), raw: "순" + (w.net_usd >= 0 ? "롱 +" : "숏 −") + "$" + Math.abs(w.net_usd / 1e6).toFixed(1) + "M", signal_id: "whale_net" },
        { key: "taker", label: "테이커 수급", value: +tv.toFixed(3), weight: 0.20, contrib: +(tv * 0.20).toFixed(3), raw: "테이커 매수 비중 " + (share * 100).toFixed(1) + "% (매수/매도 " + tk.ratio + ")", signal_id: tv >= 0 ? "taker_buy" : "taker_sell" },
        { key: "ls", label: "계정 과열(역지표)", value: +lv.toFixed(3), weight: 0.20, contrib: +(lv * 0.20).toFixed(3), raw: "롱/숏 계정비 " + ls.latest + " · 30일 평균 " + ls.avg30d, signal_id: lv <= 0 ? "ls_surge" : "ls_drop" },
        { key: "funding", label: "펀딩비(역지표)", value: +fv.toFixed(3), weight: 0.15, contrib: +(fv * 0.15).toFixed(3), raw: "펀딩 " + ctx.funding_1h_pct + "%/h", signal_id: fv <= 0 ? "fund_high" : "fund_neg" },
        { key: "oi", label: "OI·가격 추세", value: +ov.toFixed(3), weight: 0.15, contrib: +(ov * 0.15).toFixed(3), raw: "1H OI " + fmtPct(oichg) + " · 1H 가격 " + fmtPct(pchg), signal_id: "oi1h_trend" }
      ];
      var score = +comps.reduce(function (s, c) { return s + c.contrib; }, 0).toFixed(3);
      var stance = score >= 0.15 ? "long" : score <= -0.15 ? "short" : "neutral";
      snap.scores[coin] = {
        coin: coin, score: score, score_100: Math.round(score * 100), stance: stance,
        label: stance === "long" ? "롱 우세" : stance === "short" ? "숏 우세" : "중립·혼조",
        strength_label: (Math.abs(score) >= 0.45 ? "강한 " : "") + (stance === "long" ? "롱 우세" : stance === "short" ? "숏 우세" : "중립·혼조"),
        reason: comps.map(function (c) { return c.raw; }).join(" · "),
        risk: "반대 리스크: 신호가 엇갈리면 흐름이 뒤집힐 수 있음 — 샘플 문구",
        components: comps, mark: ctx.mark
      };
    });
    return snap;
  }

  function mockBriefing() {
    var now = Date.now();
    return {
      ok: true, version: "pwa-1", __mock: true,
      date_kst: new Date(now).toLocaleDateString("sv-SE", { timeZone: "Asia/Seoul" }),
      generated_at: new Date(now).toISOString(),
      generated_at_kst: "샘플 데이터",
      coins: {
        BTC: { usd: 48526, krw: 64883539, upbit_krw: 65484000, overseas_krw: 64883539, premium_pct: 0.93, usd_24h_pct: 7.94, upbit_24h_pct: 7.22, mark: 48526, funding_1h_pct: 0.00125, funding_8h_pct: 0.01, oi_usd: 2408965843, volume_24h_krw: 1354678012345 },
        ETH: { usd: 1563.75, krw: 2090881, upbit_krw: 2097000, overseas_krw: 2090881, premium_pct: 0.29, usd_24h_pct: 5.76, upbit_24h_pct: 5.4, mark: 1563.75, funding_1h_pct: 0.00125, funding_8h_pct: 0.01, oi_usd: 1132204120, volume_24h_krw: 412345678901 }
      },
      fx: { usd_krw: 1337.0, source: "sample" },
      fear_greed: { value: 12, label: "극단적 공포", label_en: "Extreme Fear", prev_value: 14, source: "alternative.me" },
      liquidations: { source: "OKX 선물 청산 주문(공개, 최근 표본)", count: 400, window_minutes: 48.2, long_usd: 8200000, short_usd: 3100000, total_usd: 11300000, coins: { BTC: { long_usd: 5200000, short_usd: 1900000, total_usd: 7100000, count: 240 }, ETH: { long_usd: 3000000, short_usd: 1200000, total_usd: 4200000, count: 160 } }, note: "샘플" },
      hl: { BTC: { mark: 48526, change_24h_pct: 7.94, funding_1h_pct: 0.00125, funding_8h_pct: 0.01, oi_usd: 2408965843, day_ntl_vlm: 3752306584 }, ETH: { mark: 1563.75, change_24h_pct: 5.76, funding_1h_pct: 0.00125, funding_8h_pct: 0.01, oi_usd: 1132204120, day_ntl_vlm: 818150305 } },
      calendar: [
        { time_kst: "12/23 22:30", country: "USD", title: "Core PCE Price Index m/m", impact: "High", impact_ko: "높음", forecast: "0.2%", previous: "0.3%" },
        { time_kst: "12/24 00:00", country: "USD", title: "Revised UoM Consumer Sentiment", impact: "Medium", impact_ko: "보통", forecast: "52.0", previous: "51.8" }
      ],
      headlines: [
        { title: "비트코인 24시간 7% 반등… 거래소 순유출 이어져", source: "샘플 뉴스", url: "#", time_kst: "12/23 07:10" },
        { title: "이더리움, 1,500달러 회복 시도", source: "샘플 뉴스", url: "#", time_kst: "12/23 06:55" }
      ],
      summary_bullets: [
        "BTC $48,526 (+7.94%, 24h) · ETH $1,563.75 (+5.76%)",
        "김프 BTC +0.93% · ETH +0.29% — 국내 가격이 해외보다 높은 김치 프리미엄 구간",
        "공포·탐욕 지수 12 · 극단적 공포 (전일 14)",
        "OKX 최근 청산 400건(약 48분) $11.3M — 롱 $8.2M / 숏 $3.1M (롱 청산 우세)",
        "주요 일정: 12/23 22:30 Core PCE Price Index m/m (높음) / 12/24 00:00 Revised UoM Consumer Sentiment (보통)"
      ],
      ai_summary: null, errors: ["sample-data"], disclaimer: DISCLAIMER
    };
  }

  // ───────────── 데이터 불러오기 ─────────────
  function fetchJSON(url, opts) {
    var o = Object.assign({ cache: "no-store", headers: { "Accept": "application/json" } }, opts || {});
    return fetch(url, o).then(function (r) {
      if (!r.ok) throw new Error("HTTP " + r.status);
      return r.json();
    });
  }

  function toast(msg) {
    var el = $("toast");
    el.textContent = msg; el.hidden = false;
    clearTimeout(toast._t);
    toast._t = setTimeout(function () { el.hidden = true; }, 2600);
  }
  function setBusy(busy) {
    var btn = $("refreshBtn");
    btn.disabled = busy;
    btn.textContent = busy ? "갱신 중…" : "새로고침";
  }

  async function loadRadar(force) {
    if (state.radarLoading) return;
    state.radarLoading = true; setBusy(true);
    try {
      var snap = null, off = false, mock = false;
      try {
        var j = await fetchJSON("/api/radar" + (force ? "?refresh=1" : ""));
        if (j && (j.ctx || j.okx)) snap = j; else off = true;
      } catch (e) { off = true; }
      if (!snap) {
        if (state.S && !state.S.__mock) snap = state.S;
        else { snap = mockRadar(); mock = true; }
      }
      state.S = snap; state.radarOffline = off; state.radarMock = mock;
      try {
        var hr = await fetchJSON("/api/hit-rates");
        if (hr && hr.signals) state.HR = hr;
      } catch (e) { /* 이전 HR 유지 */ }
      state.lastRadarFetch = Date.now();
      renderChips();
      renderVerdict();
      renderOkx();
      renderWhales();
      renderHitRates();
      updateHeader();
      renderFoot();
    } finally {
      state.radarLoading = false; setBusy(false);
      maybeOfflineBar();
    }
  }

  async function loadBriefing(force) {
    if (state.briefingLoading) return;
    state.briefingLoading = true; setBusy(true);
    try {
      var b = null, off = false, mock = false;
      try {
        var j = await fetchJSON("/api/briefing" + (force ? "?refresh=1" : ""));
        if (j && j.coins) b = j; else off = true;
      } catch (e) { off = true; }
      if (!b) {
        if (state.B && !state.B.__mock) b = state.B;
        else { b = mockBriefing(); mock = true; }
      }
      state.B = b; state.briefingOffline = off; state.briefingMock = mock;
      state.lastBriefingFetch = Date.now();
      renderBriefing();
      updateHeader();
      renderFoot();
    } finally {
      state.briefingLoading = false; setBusy(false);
      maybeOfflineBar();
    }
  }

  function maybeOfflineBar() {
    var bar = $("offlineBar");
    var msgs = [];
    if (state.tab === "radar" && state.radarOffline) {
      msgs.push(state.radarMock ? "서버에 연결하지 못해 샘플 데이터를 표시 중입니다." : "서버 갱신에 실패해 마지막 데이터를 표시 중입니다.");
    }
    if (state.tab === "briefing" && state.briefingOffline) {
      msgs.push(state.briefingMock ? "서버에 연결하지 못해 샘플 브리핑을 표시 중입니다." : "브리핑 갱신에 실패해 마지막 스냅샷을 표시 중입니다.");
    }
    if (state.tab === "liqmap" && state.lqOffline) {
      msgs.push(state.LQ ? "청산맵 갱신에 실패해 마지막 데이터를 표시 중입니다." : "청산맵을 불러오지 못했습니다.");
    }
    if (msgs.length) { bar.textContent = "⚠ " + msgs.join(" ") + " 연결되면 새로고침을 눌러 주세요."; bar.hidden = false; }
    else bar.hidden = true;
  }

  // ───────────── 청산맵 ─────────────
  async function loadLiqmap(force) {
    if (state.lqLoading) return;
    state.lqLoading = true; setBusy(true);
    try {
      var j = null, off = false;
      try {
        j = await fetchJSON("/api/liqmap" + (force ? "?refresh=1" : ""));
        if (j && j.ok && j.coins && Object.keys(j.coins).length) { /* ok */ } else off = true;
      } catch (e) { off = true; }
      if (j && j.ok && j.coins && Object.keys(j.coins).length) state.LQ = j;
      state.lqOffline = off;
      state.lastLqFetch = Date.now();
      renderLqChips();
      renderLiqmap();
      updateHeader();
      renderFoot();
    } finally {
      state.lqLoading = false; setBusy(false);
      maybeOfflineBar();
    }
  }

  function renderLqChips() {
    var el = $("lqCoinChips");
    if (!el) return;
    el.innerHTML = ["BTC", "ETH", "SOL"].map(function (c) {
      return chipBtn(c, state.lqCoin === c, 'data-lqcoin="' + c + '" aria-pressed="' + (state.lqCoin === c) + '"');
    }).join("");
  }

  function renderLiqmap() {
    var bannerEl = $("lqBanner"), sumEl = $("lqSummary"), ladEl = $("lqLadder"), noteEl = $("lqNote");
    var divEl = $("lqDivCard"), ladNote = $("lqLadderNote");
    if (!bannerEl) return;
    var LQ = state.LQ;
    if (!LQ || !LQ.coins) {
      bannerEl.innerHTML = '<div class="lq-banner-card none"><div class="lq-banner-sub">' + (state.lqOffline ? "청산맵을 불러오지 못했어요. 잠시 후 새로고침을 눌러 주세요." : "청산맵을 불러오는 중…") + '</div></div>';
      sumEl.innerHTML = ""; ladEl.innerHTML = ""; divEl.hidden = true; ladNote.textContent = ""; noteEl.textContent = "";
      return;
    }
    var coin = state.lqCoin;
    var cc = (LQ.coins && LQ.coins[coin]) || {};
    var mark = cc.mark;
    var rangeP = Math.round(cc.range_pct || 60);
    var baseTs = LQ.raw_as_of || LQ.as_of;

    // 1) 결론 배너
    var b = cc.banner || { kind: "none" };
    if (b.kind === "long" || b.kind === "short") {
      var w = b.wall || {};
      var isLong = b.kind === "long";
      var title = isLong ? ("아래 $" + fmtPx(w.price) + "에 롱 청산이 제일 두꺼워요") : ("위 $" + fmtPx(w.price) + "에 숏 청산이 제일 두꺼워요");
      var dirTxt = "현재가보다 " + Math.abs(w.pct).toFixed(1) + "% " + (isLong ? "아래" : "위");
      var cmpTxt = (b.ratio != null)
        ? ((isLong ? "롱 청산이 숏보다 " : "숏 청산이 롱보다 ") + Number(b.ratio).toFixed(1) + "배 많아요")
        : (isLong ? "위쪽엔 숏 청산 벽이 없어요" : "아래쪽엔 롱 청산 벽이 없어요");
      bannerEl.innerHTML = '<div class="lq-banner-card ' + b.kind + '">' +
        '<div class="lq-banner-top"><span class="lq-pill ' + b.kind + '">' + (isLong ? "아래쪽 청산 주의" : "위쪽 청산 주의") + '</span>' +
        '<span class="lq-time">' + esc(fmtKst(baseTs)) + ' 기준</span></div>' +
        '<div class="lq-banner-title">' + esc(title) + '</div>' +
        '<div class="lq-banner-sub">' + esc(dirTxt + " · " + cmpTxt) + '</div></div>';
    } else {
      bannerEl.innerHTML = '<div class="lq-banner-card none">' +
        '<div class="lq-banner-title">' + esc(coin + " 현재가 ±" + rangeP + "% 안에 고래 청산가가 없어요") + '</div>' +
        '<div class="lq-banner-sub">추적 중인 Hyperliquid 상위 고래 계좌의 실제 청산가 기준 · 가짜 분포 없음</div></div>';
    }

    // 2) 위 · 현재 · 아래 3칸 요약
    function wallCard(label, wall, side) {
      if (!wall) {
        return '<div class="lq-sum ' + side + '"><div class="lq-sum-k">' + label + '</div><div class="lq-sum-v">—</div><div class="lq-sum-s">±' + rangeP + '% 안 없음</div></div>';
      }
      return '<div class="lq-sum ' + side + '"><div class="lq-sum-k">' + label + '</div>' +
        '<div class="lq-sum-v">$' + fmtPx(wall.price) + '</div>' +
        '<div class="lq-sum-s">' + fmtPct(wall.pct, 1) + ' · ' + fmtUsdShort(wall.usd) + '</div></div>';
    }
    sumEl.innerHTML = wallCard("위 최대 숏벽", cc.top_short, "short") +
      '<div class="lq-sum now"><div class="lq-sum-k">현재가 ' + esc(coin) + '</div><div class="lq-sum-v">$' + fmtPx(mark) + '</div><div class="lq-sum-s">±' + rangeP + '% 구간</div></div>' +
      wallCard("아래 최대 롱벽", cc.top_long, "long");

    // 3) 가격대별 사다리
    var above = cc.above || [], below = cc.below || [];
    var maxUsd = 0;
    above.concat(below).forEach(function (r) { if (r.usd > maxUsd) maxUsd = r.usd; });
    var globalTop = null;
    if (cc.top_long && cc.top_short) globalTop = cc.top_long.usd >= cc.top_short.usd ? "long" : "short";
    else if (cc.top_long) globalTop = "long";
    else if (cc.top_short) globalTop = "short";
    function rowHtml(r, side) {
      var tp = cc[side === "short" ? "top_short" : "top_long"];
      var isTop = !!(tp && tp.price === r.price && tp.usd === r.usd);
      var badge = "";
      if (isTop) badge = globalTop === side ? "★ 최대 밀집" : (side === "short" ? "★ 위 최대" : "★ 아래 최대");
      var pw = maxUsd > 0 ? Math.max(3, Math.round(r.usd / maxUsd * 100)) : 0;
      return '<div class="lq-row ' + side + (isTop ? " top" : "") + '">' +
        '<div class="lq-px">$' + fmtPx(r.price) + '</div>' +
        '<div class="lq-dist">' + fmtPct(r.pct, 1) + '</div>' +
        '<div class="lq-barwrap"><div class="lq-bar" style="width:' + pw + '%">' + (badge ? '<span class="lq-badge">' + badge + '</span>' : '') + '</div></div>' +
        '<div class="lq-usd">' + fmtUsd(r.usd) + '</div></div>';
    }
    var lad = "";
    if (above.length) lad += above.map(function (r) { return rowHtml(r, "short"); }).join("");
    else lad += '<div class="lq-none">▲ 위쪽 ±' + rangeP + '% 안에 숏 청산 없음</div>';
    lad += '<div class="lq-now"><span>● 지금 ' + esc(coin) + ' $' + fmtPx(mark) + '</span></div>';
    if (below.length) lad += below.map(function (r) { return rowHtml(r, "long"); }).join("");
    else lad += '<div class="lq-none">▼ 아래쪽 ±' + rangeP + '% 안에 롱 청산 없음</div>';
    ladEl.innerHTML = lad;
    ladNote.textContent = "실제 청산가 " + (cc.positions || 0) + "건 · ±" + rangeP + "% 구간 · 구간폭 " + (cc.band_step_pct || 1) + "%";

    // 4) 거래소별 ±5% 줄다리기 (Liqwall)
    var lq = LQ.liqwall || {};
    var now = cc.liqwall_now;
    var rows = [];
    if (now && (now.long_usd || now.short_usd)) rows.push({ name: "전체 합계", long_usd: now.long_usd, short_usd: now.short_usd });
    if (coin === "BTC") {
      (lq.exchanges || []).forEach(function (e) { rows.push({ name: e.name, long_usd: e.long_usd, short_usd: e.short_usd }); });
    }
    if (!rows.length) {
      divEl.hidden = true; divEl.innerHTML = "";
    } else {
      divEl.hidden = false;
      var stTxt = lq.status === "live" ? "Liqwall 실측" : (lq.status === "stale" ? "Liqwall 이전 캐시" : "Liqwall 캐시");
      var rhtml = rows.map(function (e) {
        var tot = (e.long_usd || 0) + (e.short_usd || 0);
        var lp = tot ? Math.round(e.long_usd / tot * 100) : 0;
        return '<div class="lq-div-row"><div class="lq-div-name">' + esc(e.name) + '</div>' +
          '<div class="lq-div-bar"><i class="long" style="width:' + lp + '%"></i><i class="short" style="width:' + (100 - lp) + '%"></i></div>' +
          '<div class="lq-div-pct">' + lp + '%</div>' +
          '<div class="lq-div-usd">' + fmtUsd(e.long_usd) + ' / ' + fmtUsd(e.short_usd) + '</div></div>';
      }).join("");
      divEl.innerHTML = '<div class="card-head"><h2>어느 거래소가 쏠렸나 <span class="muted">±5% 비율</span></h2><span class="caption">' + stTxt + '</span></div>' +
        '<div class="lq-div-list">' + rhtml + '</div>' +
        '<p class="lq-div-note">막대 빨강=롱 청산 · 파랑=숏 청산(±5% 안) · ' + (coin === "BTC" ? "거래소별 비교는 BTC 기준" : "거래소별 비교는 BTC만 제공(Liqwall)") +
        ' · Liqwall ' + esc(fmtKst(lq.as_of_utc || lq.fetched_at)) + ' KST 실측' + (lq.status !== "live" ? " (캐시)" : "") + '</p>';
    }

    noteEl.innerHTML = '출처: <b>Hyperliquid 상위 고래 ' + (LQ.wallets || 0) + '개 계좌의 실제 청산가(liquidationPx)</b>를 현재가 대비 % 구간으로 묶은 분포입니다(전체 시장 아님 · 가짜 예시 없음). ' +
      '고래 계좌는 대체로 증거금이 넉넉해 청산가가 현재가에서 멀게 걸려 있습니다. 현재가는 Hyperliquid 마크가격 기준. ' + esc(DISCLAIMER);
  }

  // ───────────── 헤더/탭/푸터 ─────────────
  function updateHeader() {
    var t = state.tab === "radar" ? "🐋 고래 레이더" : (state.tab === "liqmap" ? "🗺 청산맵" : "☀️ 아침 브리핑");
    $("appTitle").textContent = t;
    var sub = $("asOf");
    if (state.tab === "radar") {
      if (state.S && state.S.as_of) {
        var cacheStr = state.S.__mock ? " · 샘플" : (state.S.cache && state.S.cache.cache ? " · " + (state.S.cache.cache === "HIT" ? "캐시" : state.S.cache.cache === "MISS" ? "새로 수집" : "이전 캐시") : "");
        sub.textContent = "기준 " + fmtKst(state.S.as_of) + " KST · " + ageText(state.S.as_of) + cacheStr;
      } else sub.textContent = "불러오는 중…";
    } else if (state.tab === "liqmap") {
      if (state.LQ) {
        var lqTs = state.LQ.raw_as_of || state.LQ.as_of;
        sub.textContent = "청산가 기준 " + fmtKst(lqTs) + " KST · 고래 " + (state.LQ.wallets || 0) + "개 계좌 · Liqwall " + (state.LQ.liqwall && state.LQ.liqwall.status === "live" ? "실측" : "캐시");
      } else sub.textContent = "불러오는 중…";
    } else {
      if (state.B) sub.textContent = (state.B.generated_at_kst || "") + (state.B.__mock ? " · 샘플" : "");
      else sub.textContent = "불러오는 중…";
    }
  }
  function renderFoot() {
    $("foot").innerHTML =
      '공개 데이터: Hyperliquid · OKX · Upbit · CoinGecko · alternative.me · Google News · ForexFactory<br>' +
      esc(DISCLAIMER) + '<br>' +
      '독립 PWA v' + esc(APP_VERSION) + ' · <a href="/privacy">개인정보 처리방침</a>';
  }
  function switchTab(tab) {
    state.tab = tab; saveState();
    $("panelRadar").hidden = tab !== "radar";
    $("panelLiqmap").hidden = tab !== "liqmap";
    $("panelBriefing").hidden = tab !== "briefing";
    $("tabBtnRadar").classList.toggle("active", tab === "radar");
    $("tabBtnLiqmap").classList.toggle("active", tab === "liqmap");
    $("tabBtnBriefing").classList.toggle("active", tab === "briefing");
    $("tabBtnRadar").setAttribute("aria-selected", tab === "radar" ? "true" : "false");
    $("tabBtnLiqmap").setAttribute("aria-selected", tab === "liqmap" ? "true" : "false");
    $("tabBtnBriefing").setAttribute("aria-selected", tab === "briefing" ? "true" : "false");
    updateHeader(); maybeOfflineBar();
    if (tab === "briefing" && !state.B) loadBriefing(false);
    if (tab === "radar" && !state.S) loadRadar(false);
    if (tab === "liqmap") {
      renderLqChips(); renderLiqmap();
      if (!state.LQ || Date.now() - state.lastLqFetch > 120000) loadLiqmap(false);
    }
  }

  // ───────────── 레이더: 칩 ─────────────
  function chipBtn(text, active, attrs) {
    return '<button type="button" class="chip' + (active ? " active" : "") + '" ' + attrs + ">" + esc(text) + "</button>";
  }
  function renderChips() {
    $("horizonChips").innerHTML = HORIZONS.map(function (h) {
      return chipBtn(h + "h", state.horizon === h, 'data-horizon="' + h + '" aria-pressed="' + (state.horizon === h) + '"');
    }).join("");
    $("coinChips").innerHTML = ["BTC", "ETH"].map(function (c) {
      return chipBtn(c, state.coin === c, 'data-coin="' + c + '" aria-pressed="' + (state.coin === c) + '"');
    }).join("");
    $("tfChips").innerHTML = TF_LIST.map(function (t) {
      return chipBtn(t, state.tf === t, 'data-tf="' + t + '" aria-pressed="' + (state.tf === t) + '"');
    }).join("");
    $("hitHorizonChips").innerHTML = HORIZONS.map(function (h) {
      return chipBtn(h + "h", state.hitHorizon === h, 'data-hithorizon="' + h + '" aria-pressed="' + (state.hitHorizon === h) + '"');
    }).join("");
    $("hitCoinChips").innerHTML = VIEWS.map(function (v) {
      return chipBtn(v === "ALL" ? "합산" : v, state.hitCoin === v, 'data-hitcoin="' + v + '" aria-pressed="' + (state.hitCoin === v) + '"');
    }).join("");
    $("okxHNote").textContent = state.horizon + "h";
  }

  // ───────────── 레이더: 상단 판정 ─────────────
  function sigRowHtml(coin, a, horizon) {
    var c = a.comp;
    var name = SIG_ROW[a.sigId] || c.label || "신호";
    if (coin && SIG_ROW[a.sigId] && (a.sigId === "oi1h_trend" || a.sigId === "oi4h_trend")) {
      name = SIG_ROW[a.sigId].replace(/\)\s*$/, "→" + oiDirShort(coin, a.sigId).short + ")");
    }
    var th = thresholdState(coin, c);
    var nowTag = (th && th.met && th.sid === a.sigId) ? '<span class="sig-now">지금 해당</span>' : "";
    var accHtml, metaHtml;
    if (a.unverified) {
      accHtml = '<span class="sig-acc a-unv">미검증</span>';
      metaHtml = '<span class="meta-item">공개 과거 이력 없음 · 기록 수집 중</span>';
    } else if (a.missing) {
      accHtml = '<span class="sig-acc a-none">통계 없음</span>';
      metaHtml = '<span class="meta-item">적중률 데이터 없음</span>';
    } else if (!a.cell || !a.cell.n) {
      accHtml = '<span class="sig-acc a-none">표본 없음</span>';
      metaHtml = '<span class="meta-item">과거 표본이 아직 없음</span>';
    } else {
      var st = accState(a.cell);
      accHtml = '<span class="sig-acc ' + st.cls + '">정확도 ' + accPctTxt(a.cell) + "</span>";
      var bits = [];
      if (st.reverse) bits.push(esc(revTxt(a.cell)));
      bits.push(esc(countTxt(a.cell)));
      var p90 = excP90(a);
      if (isNum(p90)) bits.push("최대 역행 " + fmtSignedPct(p90, 1));
      if (isNum(a.cell.avg_pct)) bits.push("평균 " + retHtml(a.cell.avg_pct));
      if (isNum(a.cell.win_avg_ret_pct)) bits.push("맞으면 " + retHtml(a.cell.win_avg_ret_pct));
      if ((horizon === 1 || horizon === 4) && a.sig) {
        var swRow = shortWinOf(a.sig, "ALL", horizon === 1 ? "w3h" : "w12h");
        if (swValid(swRow)) bits.push((horizon === 1 ? "3h 최고 " : "12h 최고 ") + retHtml(swRow.win_mfe_avg_pct));
      }
      metaHtml = metaJoin(bits);
    }
    return '<div class="sig-row">' +
      '<div class="sig-top"><span class="sig-name">' + esc(name) + nowTag + "</span>" + accHtml + "</div>" +
      '<div class="sig-meta">' + metaHtml + "</div></div>";
  }

  function renderVerdict() {
    var grid = $("bannerGrid");
    var S = state.S;
    if (!S || !S.scores || !S.scores.BTC) {
      grid.innerHTML = '<div class="empty">데이터를 불러오지 못했습니다. 새로고침을 눌러 다시 시도하세요.</div>';
      return;
    }
    var html = "";
    ["BTC", "ETH"].forEach(function (coin) {
      var sc = S.scores[coin];
      if (!sc) return;
      var adj = adjForCoin(coin, state.horizon);
      var acc = accSummary(adj);
      var info = stanceInfo(adj ? adj.score : null);
      var strength = info.stance === "neutral" ? (adj && isNum(adj.score) ? "중립·혼조" : "과거 통계 부족") : (info.strong ? "뚜렷한 신호 조합" : "약한 신호 조합");
      var accNum = acc ? acc.pct + "%" : "—";
      var accCls2 = acc ? accCls(acc.pct) : "a-none";
      var accSub = acc ? acc.count + "개 신호 · " + acc.n + "번 중 " + acc.hits + "번" : "과거 표본 없음";
      var pos = adj && isNum(adj.score100) ? Math.max(0, Math.min(100, (adj.score100 + 100) / 2)) : 50;
      var sigRows = adj && adj.items ? adj.items.map(function (a) { return sigRowHtml(coin, a, state.horizon); }).join("") : "";
      var tpHtml = "";
      if (acc && state.horizon === 1 && acc.tp3) {
        tpHtml = '<div class="tp-box">수익 시 다음 <b>3시간 내 최고 ' + fmtPct(acc.tp3.mfe) + "</b> · 3시간 마감 <b>" + fmtPct(acc.tp3.close) + "</b> (신호 가중 평균)</div>";
      } else if (acc && state.horizon === 4 && acc.tp12) {
        tpHtml = '<div class="tp-box">수익 시 다음 <b>12시간 내 최고 ' + fmtPct(acc.tp12.mfe) + "</b> · 12시간 마감 <b>" + fmtPct(acc.tp12.close) + "</b> (신호 가중 평균)</div>";
      }
      var ctx = (S.ctx || {})[coin] || {};
      var markTxt = isNum(ctx.mark) ? "$" + fmtPrice(ctx.mark) + " · 24h " + fmtPct(ctx.change_24h_pct) : "";
      html += '<div class="verdict">' +
        '<div class="verdict-top"><span class="coin-badge">' + coin + '</span><span class="mark-price mono">' + esc(markTxt) + "</span></div>" +
        '<div class="verdict-main">' +
          '<div><div class="verdict-label ' + info.stance + '">' + esc(info.label) + '</div><div class="verdict-strength">' + esc(strength) + "</div></div>" +
          '<div class="verdict-acc"><span class="acc-k">과거 정확도</span><span class="acc-num mono ' + accCls2 + '">' + accNum + '</span><span class="acc-sub">' + esc(accSub) + "</span></div>" +
        "</div>" +
        '<div class="gauge"><span class="gauge-mid"></span><span class="gauge-dot" style="left:' + pos.toFixed(1) + '%"></span></div>' +
        '<div class="gauge-scale"><span>숏 쪽</span><span>반반</span><span>롱 쪽</span></div>' +
        tpHtml +
        '<div class="sig-list">' + sigRows + "</div>" +
        '<div class="risk-box">' + esc(sc.risk || "") + "</div>" +
        '<div class="reason-box">근거: ' + esc(sc.reason || "") + "</div>" +
      "</div>";
    });
    grid.innerHTML = html;
  }

  // ───────────── 레이더: OKX 지표 ─────────────
  function accTagFor(sid) {
    if (!sid) return "";
    var sig = sigById(sid);
    if (!sig) return "";
    if (sig.unverified) return '<span class="tag">미검증</span>';
    var cell = rawCell(sig, "ALL", state.horizon);
    if (!cell || !cell.n) return "";
    return '<span class="tag ' + accCls(cell.hit_pct) + '">정확도 ' + Math.round(cell.hit_pct) + "%</span>";
  }

  function takerTpHtml(coin) {
    var parts = [];
    [["taker_sell", "테이커 매도 ≤0.62"], ["taker_buy", "테이커 매수 ≥1.60"]].forEach(function (pair) {
      var sig = sigById(pair[0]);
      if (!sig) return;
      ["ALL", coin].forEach(function (view) {
        var sw3 = shortWinOf(sig, view, "w3h"), sw12 = shortWinOf(sig, view, "w12h");
        if (swValid(sw3) && swValid(sw12)) {
          parts.push("<b>" + esc(pair[1]) + "</b> (" + (view === "ALL" ? "BTC+ETH 합산" : view) + ") 수익 시 3h 최고 " + retHtml(sw3.win_mfe_avg_pct) + " · 12h 최고 " + retHtml(sw12.win_mfe_avg_pct));
        }
      });
    });
    if (!parts.length) return "";
    return '<div class="tp-box">수익 시 익절 참고 — ' + parts.join("<br>") + '<br><span class="faint">기간 칩 1h 는 3시간 내, 4h 는 12시간 내 기준을 강조합니다.</span></div>';
  }

  function renderOkx() {
    var S = state.S;
    var grid = $("okxGrid");
    if (!S || !S.okx) { grid.innerHTML = ""; return; }
    var coin = state.coin, tf = state.tf;
    var okx = (S.okx || {})[coin] || {};
    var ctx = (S.ctx || {})[coin] || {};
    var whAgg = S.whales && S.whales.agg ? S.whales.agg[coin] : null;
    $("okxTitle").textContent = "· " + coin + " " + tf;

    var ls = (okx.ls || {})[tf], tk = (okx.taker || {})[tf], oi = (okx.oi || {})[tf];
    var basisTs = (ls && ls.ts) || (tk && tk.ts) || (oi && oi.ts);
    $("okxBasis").textContent = basisTs ? "기준 봉 " + fmtBarKst(basisTs) : "";
    $("okxHNote").textContent = state.horizon + "h";

    var h = "";
    // 롱/숏 계정비
    if (ls) {
      var sid = (ls.change_pct || 0) >= 10 ? "ls_surge" : (ls.change_pct || 0) <= -10 ? "ls_drop" : ((ls.change_pct || 0) >= 0 ? "ls_surge" : "ls_drop");
      h += '<div class="metric"><div class="metric-k"><span>롱/숏 계정비 (' + tf + ')</span>' + accTagFor(sid) + "</div>" +
        '<div class="metric-v mono">' + ls.latest.toFixed(2) + "<small>30일 평균 " + (isNum(ls.avg30d) ? ls.avg30d.toFixed(2) : "—") + "</small></div>" +
        '<div class="metric-sub">직전 대비 <b class="' + (ls.change_pct > 0 ? "up" : ls.change_pct < 0 ? "down" : "") + '">' + fmtPct(ls.change_pct) + "</b>" + (ls.derived ? " · 1H 4개 집계" : "") + "</div>" +
        svgLine((ls.series || []).map(function (p) { return p[1]; }), "var(--accent)") + "</div>";
    }
    // 테이커 매수/매도
    if (tk) {
      var tSid = tk.ratio >= 1.6 ? "taker_buy" : tk.ratio <= 0.62 ? "taker_sell" : null;
      var ratios = (tk.series || []).map(function (p) { return p[2] > 0 ? p[1] / p[2] : null; });
      h += '<div class="metric"><div class="metric-k"><span>테이커 매수 비중 (' + tf + ")</span>" + accTagFor(tSid) + "</div>" +
        '<div class="metric-v mono">' + (isNum(tk.buy_share_pct) ? tk.buy_share_pct.toFixed(1) : "—") + "<small>%</small></div>" +
        '<div class="metric-sub">매수/매도 <b>' + tk.ratio.toFixed(2) + "</b> · 임계 ≥1.60 / ≤0.62</div>" +
        '<div class="share-bar"><i style="width:' + (tk.buy_share_pct || 0) + '%"></i></div>' +
        svgLine(ratios, "var(--up)") + "</div>";
    }
    // OI
    if (oi) {
      var oiSid = tf === "4H" ? "oi4h_trend" : "oi1h_trend";
      var oiThr = tf === "4H" ? "±6.0%" : "±3.5%";
      // 같은 기간(완료 봉) 가격 변화율: 1H 는 price_1h, 4H 는 OI 4H 와 같은 버킷의 price_4h
      var pxRef = tf === "4H" ? (okx.price_4h || null) : (okx.price_1h || null);
      var pc = pxRef && isNum(pxRef.change_pct) ? pxRef.change_pct : null;
      var oiDir = oiDirInfo(oi.change_pct, pc);
      h += '<div class="metric"><div class="metric-k"><span>OKX OI (' + tf + ")</span>" + accTagFor(oiSid) + "</div>" +
        '<div class="oi-dir"><span class="m-badge ' + oiDir.cls + '">' + esc(oiDir.badge) + '</span><span class="oi-dir-txt">' + esc(oiDir.line) + "</span></div>" +
        '<div class="metric-v mono">' + fmtUsd(oi.latest_usd) + "</div>" +
        '<div class="metric-sub">직전 대비 <b class="' + (oi.change_pct > 0 ? "up" : oi.change_pct < 0 ? "down" : "") + '">' + fmtPct(oi.change_pct) + "</b> · 임계 " + oiThr + "</div>" +
        '<div class="metric-sub mono">OI ' + fmtPct(oi.change_pct) + " · 같은 " + tf + " 완료봉 가격 " + (isNum(pc) ? fmtPct(pc) : "데이터 없음") + "</div>" +
        svgLine((oi.series || []).map(function (p) { return p[1]; }), "var(--warn)") + "</div>";
    }
    // 펀딩비
    if (isNum(ctx.funding_1h_pct)) {
      var fSid = ctx.funding_1h_pct >= 0 ? "fund_high" : "fund_neg";
      h += '<div class="metric"><div class="metric-k"><span>펀딩비 (Hyperliquid)</span>' + accTagFor(fSid) + "</div>" +
        '<div class="metric-v mono">' + (ctx.funding_1h_pct >= 0 ? "+" : "") + ctx.funding_1h_pct.toFixed(5) + "<small>%/h</small></div>" +
        '<div class="metric-sub">8시간 기준 <b>' + (isNum(ctx.funding_8h_pct) ? (ctx.funding_8h_pct >= 0 ? "+" : "") + ctx.funding_8h_pct.toFixed(4) + "%" : "—") + "</b> · 양수면 롱이 숏에 지불</div>" +
        "</div>";
    }
    // 고래 순포지션 (wide)
    if (whAgg) {
      var netM = whAgg.net_usd / 1e6;
      h += '<div class="metric wide"><div class="metric-k"><span>고래 순포지션 (' + coin + ", Hyperliquid 상위 " + ((S.whales && S.whales.count) || 0) + "명)</span>" + accTagFor("whale_net") + "</div>" +
        '<div class="metric-v mono ' + (netM >= 0 ? "up" : "down") + '">순' + (netM >= 0 ? "롱 +" : "숏 −") + "$" + Math.abs(netM).toFixed(1) + "M</div>" +
        '<div class="metric-sub">롱 ' + fmtUsd(whAgg.long_usd) + " (" + whAgg.long_n + "건) vs 숏 " + fmtUsd(whAgg.short_usd) + " (" + whAgg.short_n + "건) · 합계 " + fmtUsd(whAgg.total_usd) + "</div></div>";
    }
    grid.innerHTML = h || '<div class="empty">OKX 지표를 불러오지 못했습니다.</div>';
    var old = grid.parentElement.querySelector(".tp-box");
    if (old) old.remove();
    if (tk) grid.insertAdjacentHTML("afterend", takerTpHtml(coin));
  }

  // ───────────── 레이더: 고래 목록 ─────────────
  var WHALE_TAG_MAP = { month_pnl: "월간 수익 상위", week_pnl: "주간 수익 상위", day_vlm: "24h 거래량 상위", account_value: "계좌 규모 상위" };

  function posTimeBadge(p, nowSec) {
    if (!(isNum(p.ct) && p.ct > 0)) {
      return '<span class="p-time" title="최근 체결 기록에 해당 코인 변경 이력이 없어 시각 미확인">이전 포지션</span>';
    }
    var age = Math.max(0, nowSec - p.ct);
    var act = posActionLabel(p.ca, p.cs);
    var cls = p.ca === "new" ? " open-new" : (age < 3600 ? " fresh" : "");
    var tip = (p.cs === "s" ? "스냅샷 관측 시각: " : "체결 시각: ") + fmtAbsKst(p.ct);
    return '<span class="p-time' + cls + '" title="' + esc(tip) + '">' + esc(act + " " + fmtRelTime(p.ct)) + "</span>";
  }
  function posTimeExtra(p) {
    if (isNum(p.ot) && p.ot > 0 && isNum(p.ct) && p.ct > 0 && p.ot < p.ct) {
      return '<div class="p-trow" title="체결 시각: ' + esc(fmtAbsKst(p.ot)) + '"><span>신규 진입 ' + esc(fmtRelTime(p.ot)) + " (" + esc(fmtAbsKst(p.ot)) + ")</span></div>";
    }
    if (isNum(p.ct) && p.ct > 0 && p.cs === "s") {
      return '<div class="p-trow"><span>최근 체결 기록 범위 밖 · 스냅샷 변화 기준</span></div>';
    }
    return "";
  }
  function styleBadgeHtml(w) {
    if (!(w.style && w.style_label)) return "";
    return '<span class="w-style ' + esc(w.style) + '" title="' + esc(w.style_note || "") + '">' + esc(w.style_label) + "</span>";
  }

  function renderWhales() {
    var S = state.S;
    var aggEl = $("whaleAgg"), listEl = $("whaleList"), coinsEl = $("whaleCoins"), feedMetaEl = $("whaleFeedMeta");
    var vtabs = document.querySelectorAll("#whaleToolbar .w-vtab");
    for (var vi = 0; vi < vtabs.length; vi++) {
      var onv = vtabs[vi].dataset.wview === whaleView;
      vtabs[vi].classList.toggle("active", onv);
      vtabs[vi].setAttribute("aria-selected", onv ? "true" : "false");
    }
    if (!S || !S.whales || !S.whales.list || !S.whales.list.length) {
      $("whaleCount").textContent = "";
      aggEl.innerHTML = "";
      if (coinsEl) coinsEl.style.display = "none";
      if (feedMetaEl) feedMetaEl.textContent = "";
      listEl.innerHTML = '<div class="empty">고래 데이터를 불러오지 못했습니다(리더보드 39MB 캐시가 아직 없을 수 있습니다).</div>';
      return;
    }
    $("whaleCount").textContent = "· " + S.whales.count + "명";
    aggEl.innerHTML = ["all", "BTC", "ETH"].map(function (key) {
      var a = S.whales.agg[key] || {};
      var netM = (a.net_usd || 0) / 1e6;
      return '<div class="agg"><div class="agg-k">' + (key === "all" ? "전체 합산" : key) + '</div><div class="agg-v mono ' + (netM > 0 ? "up" : netM < 0 ? "down" : "") + '">' + (netM >= 0 ? "+" : "−") + "$" + Math.abs(netM).toFixed(1) + 'M</div><div class="agg-s">롱 ' + fmtUsd(a.long_usd) + " · 숏 " + fmtUsd(a.short_usd) + "</div></div>";
    }).join("");

    var W = S.whales;
    var nowSec = Math.floor(Date.now() / 1000);

    // ── 최신 변화순 (코인별) ──
    if (whaleView === "recent") {
      listEl.className = "feed-list";
      var rows = [], coinLatest = {};
      W.list.forEach(function (w) {
        (w.positions || []).forEach(function (p) {
          var ct = isNum(p.ct) && p.ct > 0 ? p.ct : 0;
          rows.push({ w: w, p: p, ct: ct });
          if (!coinLatest[p.coin]) coinLatest[p.coin] = { ct: ct, n: 1 };
          else {
            if (ct > coinLatest[p.coin].ct) coinLatest[p.coin].ct = ct;
            coinLatest[p.coin].n += 1;
          }
        });
      });
      var coinNames = Object.keys(coinLatest).sort(function (a, b) {
        var pa = a === "BTC" ? 0 : (a === "ETH" ? 1 : 2);
        var pb = b === "BTC" ? 0 : (b === "ETH" ? 1 : 2);
        if (pa !== pb) return pa - pb;
        return (coinLatest[b].ct - coinLatest[a].ct) || (coinLatest[b].n - coinLatest[a].n);
      });
      if (whaleCoinFilter !== "ALL" && !coinLatest[whaleCoinFilter]) whaleCoinFilter = "ALL";
      if (coinsEl) {
        coinsEl.style.display = "flex";
        var chipHtml = '<button type="button" class="w-coin-chip' + (whaleCoinFilter === "ALL" ? " active" : "") + '" data-wcoin="ALL">전체 (' + rows.length + ")</button>";
        coinNames.forEach(function (cn) {
          chipHtml += '<button type="button" class="w-coin-chip' + (whaleCoinFilter === cn ? " active" : "") + '" data-wcoin="' + esc(cn) + '">' + esc(cn) + " (" + coinLatest[cn].n + ")</button>";
        });
        coinsEl.innerHTML = chipHtml;
      }
      var filtered = rows.filter(function (r) { return whaleCoinFilter === "ALL" || r.p.coin === whaleCoinFilter; });
      filtered.sort(function (a, b) { return (b.ct - a.ct) || ((b.p.notional || 0) - (a.p.notional || 0)); });
      var knownCnt = filtered.filter(function (r) { return r.ct > 0; }).length;
      if (feedMetaEl) feedMetaEl.textContent = filtered.length + "개 포지션 · 시각 확인 " + knownCnt + "개";
      listEl.innerHTML = filtered.map(function (r) {
        var w = r.w, p = r.p;
        var age = r.ct > 0 ? Math.max(0, nowSec - r.ct) : -1;
        var recentCls = (age >= 0 && age < 3600) ? " recent" : "";
        return '<article class="feed-item' + recentCls + '">' +
          '<div class="feed-top"><span class="p-coin">' + esc(p.coin) + '</span><span class="side-badge ' + p.side + '">' + (p.side === "long" ? "롱" : "숏") + "</span>" +
            posTimeBadge(p, nowSec) +
            '<span class="p-ntl mono">' + fmtUsd(p.notional) + '</span><span class="p-lev mono">' + (p.lev ? p.lev + "x" : "") + "</span></div>" +
          '<div class="feed-meta"><span class="addr mono">' + esc(w.short) + "</span>" + styleBadgeHtml(w) +
            '<button class="copy-btn" type="button" data-addr="' + esc(w.addr) + '">주소 복사</button></div>' +
          '<div class="pos-sub mono">진입 ' + fmtPrice(p.entry) + " · 수량 " + fmtSize(p.size) +
            ' · <span class="' + (p.upnl >= 0 ? "up" : "down") + '">' + (p.upnl >= 0 ? "+" : "−") + "$" + Math.abs(p.upnl).toLocaleString("en-US", { maximumFractionDigits: 0 }) + " (" + fmtPct(p.roe_pct) + ")</span></div>" +
          posTimeExtra(p) + "</article>";
      }).join("") || '<div class="empty">표시할 포지션이 없습니다.</div>';
      return;
    }

    // ── 고래별 ──
    listEl.className = "whale-list";
    if (coinsEl) coinsEl.style.display = "none";
    if (feedMetaEl) feedMetaEl.textContent = "";
    listEl.innerHTML = W.list.map(function (w) {
      var positions = (w.positions || []).map(function (p) {
        var sideTxt = p.side === "long" ? "롱" : "숏";
        var tExtra = posTimeExtra(p);
        return '<div class="pos-row"><div><div class="pos-main"><span class="' + (p.side === "long" ? "up" : "down") + '">' + esc(p.coin) + " " + sideTxt + "</span> " + fmtUsd(p.notional) + " " + posTimeBadge(p, nowSec) + "</div>" +
          '<div class="pos-sub">진입 ' + fmtPrice(p.entry) + (p.liq ? " · 청산 " + fmtPrice(p.liq) : "") + (p.lev ? " · " + p.lev + "x" : "") + " · 수량 " + fmtSize(p.size) + "</div>" +
          tExtra + "</div>" +
          '<div class="pos-upnl mono ' + (p.upnl >= 0 ? "up" : "down") + '">' + (p.upnl >= 0 ? "+" : "−") + "$" + Math.abs(p.upnl).toLocaleString("en-US", { maximumFractionDigits: 0 }) + '<div class="pos-sub">' + fmtPct(p.roe_pct) + "</div></div></div>";
      }).join("");
      var shown = (w.positions || []).length;
      var extra = (w.n_positions > shown) ? '<div class="pos-sub" style="margin-top:4px">외 ' + (w.n_positions - shown) + "개 포지션</div>" : "";
      var wTime = "";
      if (isNum(w.last_ct) && w.last_ct > 0) {
        var wAge = Math.max(0, nowSec - w.last_ct);
        wTime = '<span class="w-time' + (wAge < 3600 ? " fresh" : "") + '" title="최근 변경: ' + esc(fmtAbsKst(w.last_ct)) + '">최근 ' + esc(fmtRelTime(w.last_ct)) + "</span>";
      }
      var tags = (w.tags || []).map(function (t) { return WHALE_TAG_MAP[t] || t; }).join(" · ");
      var styleSub = w.style_note ? (w.style_label ? w.style_label + " (" + w.style_note + ")" : w.style_note) : "";
      var footNote = [styleSub, tags].filter(Boolean).join(" · ");
      return '<div class="whale">' +
        '<div class="whale-top"><div class="whale-id"><span class="whale-addr mono">' + esc(w.short) + "</span>" + styleBadgeHtml(w) + wTime +
          '<button class="copy-btn" type="button" data-addr="' + esc(w.addr) + '">주소 복사</button></div>' +
          '<span class="whale-net mono ' + (w.net >= 0 ? "up" : "down") + '">순 ' + (w.net >= 0 ? "+" : "−") + fmtUsd(Math.abs(w.net)) + "</span></div>" +
        '<div class="whale-meta">총 ' + fmtUsd(w.total_ntl) + " (롱 " + fmtUsd(w.long_ntl) + " / 숏 " + fmtUsd(w.short_ntl) + ") · 계정 " + fmtUsd(w.account_value) + " · 미실현 " + (w.upnl >= 0 ? "+" : "−") + "$" + Math.abs(w.upnl).toLocaleString("en-US", { maximumFractionDigits: 0 }) + "</div>" +
        positions + extra +
        (footNote ? '<div class="w-more">' + esc(footNote) + "</div>" : "") + "</div>";
    }).join("");
  }

  // ───────────── 레이더: 신호별 적중률 ─────────────
  function sigDir(sig) {
    var r = sig.rule || "";
    var inv = r.indexOf("역지표") >= 0;
    var side = r.indexOf("숏 판정") >= 0 ? "숏" : r.indexOf("롱 판정") >= 0 ? "롱" : (r.indexOf("추종") >= 0 ? "추종" : "");
    if (inv) return "역지표 " + side;
    if (side === "롱" || side === "숏") return side + " 판정";
    return side || "추종";
  }
  function excSummary(cell) {
    var ex = cell && cell.excursion && cell.excursion.all;
    if (!ex || !isNum(ex.mae_p90)) return "";
    return "역행 보통 " + fmtPct(ex.mae_median) + " · 90%선 " + fmtPct(ex.mae_p90) + " · 순행 보통 " + fmtPct(ex.mfe_median) + " · 90%선 " + fmtPct(ex.mfe_p90);
  }
  function swSummary(sig, view) {
    var a = shortWinOf(sig, view, "w3h"), b = shortWinOf(sig, view, "w12h");
    var bits = [];
    if (swValid(a)) bits.push("3h 최고 " + fmtPct(a.win_mfe_avg_pct) + " / 마감 " + fmtPct(a.win_close_avg_pct));
    if (swValid(b)) bits.push("12h 최고 " + fmtPct(b.win_mfe_avg_pct) + " / 마감 " + fmtPct(b.win_close_avg_pct));
    return bits.length ? "수익 시 익절 참고: " + bits.join(" · ") : "";
  }

  function renderHitRates() {
    var list = $("hitList"), notes = $("hitNotes"), title = $("hitTitle");
    var HR = hrBook();
    if (!HR) {
      title.textContent = "";
      list.innerHTML = '<div class="empty">과거 적중률 데이터를 불러오지 못했습니다.</div>';
      notes.textContent = "";
      return;
    }
    var view = state.hitCoin, hz = state.hitHorizon;
    title.textContent = "기준 " + hz + "h · " + VIEW_LABEL[view] + " · 생성 " + ((HR.meta || {}).generated_at || "");
    var html = "";
    HR.signals.forEach(function (sig) {
      if (sig.unverified) {
        html += '<div class="hit-row"><div class="hit-top"><span class="hit-name">' + esc(sig.name) + '</span><span class="hit-pct a-unv">미검증</span></div>' +
          '<div class="hit-sub">' + esc(sig.note || "공개 과거 포지션 이력이 없어 검증 불가") + "</div></div>";
        return;
      }
      var cell = rawCell(sig, view, hz);
      if (!cell || !cell.n) {
        html += '<div class="hit-row"><div class="hit-top"><span class="hit-name">' + esc(sig.name) + '</span><span class="hit-pct a-none">표본 없음</span></div>' +
          '<div class="hit-sub">' + esc(sigDir(sig)) + " · " + hz + "h 표본 없음</div></div>";
        return;
      }
      var st = accState(cell);
      var pct = Math.round(cell.hit_pct);
      var subBits = [esc(sigDir(sig)), esc(countTxt(cell)), "평균 " + retHtml(cell.avg_pct)];
      if (isNum(cell.win_avg_ret_pct)) subBits.push("맞으면 " + retHtml(cell.win_avg_ret_pct));
      if (cell.n < 10) subBits.push("⚠ 표본 적음");
      if (st.reverse) subBits.push(esc(revTxt(cell)));
      var more = [];
      var ex = excSummary(cell);
      if (ex) more.push(esc(ex));
      var sw = swSummary(sig, view);
      if (sw) more.push(esc(sw));
      more.push("판정 규칙: " + esc(sig.rule || "") + " · 표본 " + esc(((sig.period || {}).from || "") + " ~ " + ((sig.period || {}).to || "")));
      html += '<div class="hit-row">' +
        '<div class="hit-top"><span class="hit-name">' + esc(sig.name) + '</span><span class="hit-pct ' + st.cls + '">' + st.emoji + " " + pct + "%</span></div>" +
        '<div class="hit-bar" aria-hidden="true"><i class="' + st.bar + '" style="width:' + Math.max(0, Math.min(100, pct)) + '%"></i></div>' +
        '<div class="hit-sub">' + subBits.join(" · ") + "</div>" +
        '<details class="hit-more"><summary>손절·익절 참고 자세히</summary><div class="hit-more">' + more.join("<br>") + "</div></details>" +
        "</div>";
    });
    list.innerHTML = html;
    var da = HR.meta && HR.meta.data_availability ? HR.meta.data_availability : null;
    notes.textContent = da
      ? "데이터 확보 기간 — OKX OI 1H: " + (da.okx_oi_1h || "-") + " · OI 4H: " + (da.okx_oi_4h || "-") + " · 롱/숏·테이커 1H: " + (da.okx_long_short_1h || "-") + " · 1H 가격봉: " + (da.okx_candles_1h || "-") + " · 펀딩비: " + (da.hl_funding_hourly || "-") + " · 고래 포지션 이력: " + (da.hl_whale_positions_history || "-") + ". 표본 10번 미만은 참고용으로만 보세요."
      : "";
  }

  // ───────────── 아침 브리핑 ─────────────
  function renderBriefing() {
    var B = state.B;
    if (!B) return;
    $("briefTime").textContent = B.generated_at_kst || "";
    var sumEl = $("briefSummary");
    sumEl.innerHTML = (B.summary_bullets || []).map(function (t) { return "<li>" + esc(t) + "</li>"; }).join("") || '<li class="muted">요약이 없습니다.</li>';
    var aiEl = $("briefAi");
    if (B.ai_summary) {
      aiEl.hidden = false;
      aiEl.innerHTML = "<b>AI 문장 요약</b> <span class='faint'>(" + esc(B.ai_model || "AI") + ")</span><br>" + esc(B.ai_summary);
    } else { aiEl.hidden = true; aiEl.innerHTML = ""; }

    var fx = B.fx || {};
    $("briefFx").textContent = isNum(fx.usd_krw) ? "USD/KRW " + fx.usd_krw.toLocaleString("ko-KR") + " · " + (fx.source || "") : "";

    var coinsEl = $("briefCoins");
    coinsEl.innerHTML = ["BTC", "ETH"].map(function (sym) {
      var c = (B.coins || {})[sym] || {};
      var chg = c.usd_24h_pct;
      var pctCls = chg > 0 ? "up" : chg < 0 ? "down" : "";
      var kimp = c.premium_pct;
      return '<div class="brief-coin"><div class="sym">' + sym + '</div>' +
        '<div class="px mono">' + (isNum(c.usd) ? "$" + fmtPrice(c.usd) : "—") + '</div>' +
        '<div class="px-sub">24h <b class="' + pctCls + '">' + fmtPct(chg) + "</b>" + (isNum(c.upbit_24h_pct) ? " · 업비트 " + fmtPct(c.upbit_24h_pct) : "") + "</div>" +
        '<div class="px-sub">업비트 <b class="mono">' + fmtWon(c.upbit_krw) + "</b></div>" +
        (isNum(kimp) ? '<span class="kimp ' + (kimp > 0.3 ? "up" : kimp < -0.3 ? "down" : "") + '">김프 ' + fmtPct(kimp) + "</span>" : "") +
        "</div>";
    }).join("");

    var statsEl = $("briefStats");
    var s = "";
    var fng = B.fear_greed || {};
    if (isNum(fng.value)) {
      s += '<div class="metric"><div class="metric-k"><span>공포·탐욕 지수</span><span class="tag">' + esc(fng.label || "") + '</span></div><div class="metric-v mono">' + fng.value + "</div>" +
        '<div class="metric-sub">' + (isNum(fng.prev_value) ? "전일 " + fng.prev_value + " · " : "") + esc(fng.label_en || "") + "</div>" +
        '<div class="fng-gauge"><i style="left:' + Math.max(0, Math.min(100, fng.value)) + '%"></i></div></div>';
    }
    var liq = B.liquidations || {};
    if (liq.count) {
      var win = isNum(liq.window_minutes) ? "최근 약 " + Math.round(liq.window_minutes) + "분 표본 " + liq.count + "건" : "표본 " + liq.count + "건";
      var longPct = liq.total_usd ? (liq.long_usd / liq.total_usd * 100) : 50;
      s += '<div class="metric"><div class="metric-k"><span>OKX 청산 (최근 표본)</span><span class="tag">' + fmtUsd(liq.total_usd) + '</span></div><div class="metric-v mono">롱 ' + fmtUsd(liq.long_usd) + ' <small>vs 숏 ' + fmtUsd(liq.short_usd) + "</small></div>" +
        '<div class="metric-sub">' + esc(win) + " · 롱 비중 " + longPct.toFixed(0) + "%</div>" +
        '<div class="share-bar"><i style="width:' + longPct.toFixed(0) + '%"></i></div></div>';
    }
    var hlp = B.hl || {};
    var fb = (hlp.BTC || {}).funding_1h_pct, fe = (hlp.ETH || {}).funding_1h_pct;
    if (isNum(fb) || isNum(fe)) {
      s += '<div class="metric"><div class="metric-k"><span>펀딩비 (Hyperliquid)</span></div>' +
        '<div class="metric-v mono">' + (isNum(fb) ? "BTC " + (fb >= 0 ? "+" : "") + fb.toFixed(5) + "%" : "—") + '</div>' +
        '<div class="metric-sub">ETH ' + (isNum(fe) ? (fe >= 0 ? "+" : "") + fe.toFixed(5) + "%/h" : "—") + " · 양수면 롱이 지불</div></div>";
    }
    var oiB = (hlp.BTC || {}).oi_usd, oiE = (hlp.ETH || {}).oi_usd;
    if (isNum(oiB) || isNum(oiE)) {
      s += '<div class="metric"><div class="metric-k"><span>거래소 OI (Hyperliquid)</span></div>' +
        '<div class="metric-v mono">' + fmtUsd(oiB || 0) + '</div><div class="metric-sub">BTC · ETH ' + fmtUsd(oiE || 0) + "</div></div>";
    }
    var volB = ((B.coins || {}).BTC || {}).volume_24h_krw;
    if (isNum(volB)) {
      s += '<div class="metric"><div class="metric-k"><span>업비트 24h 거래대금 (BTC)</span></div>' +
        '<div class="metric-v mono">' + (volB / 1e12).toFixed(2) + "조 원</div>" +
        '<div class="metric-sub">ETH ' + (isNum(((B.coins || {}).ETH || {}).volume_24h_krw) ? (((B.coins.ETH.volume_24h_krw) / 1e12).toFixed(2)) + "조 원" : "—") + "</div></div>";
    }
    statsEl.innerHTML = s;

    var calEl = $("briefCalendar");
    calEl.innerHTML = (B.calendar || []).map(function (c) {
      return '<div class="list-row"><div class="t"><span class="badge ' + esc((c.impact || "").toLowerCase()) + '">' + esc(c.impact_ko || c.impact || "") + "</span>" + esc(c.time_kst) + " · " + esc(c.title) + "</div>" +
        '<div class="s">예상 ' + esc(c.forecast || "—") + " · 이전 " + esc(c.previous || "—") + "</div></div>";
    }).join("") || '<div class="empty">앞으로 40시간 내 미국 중·상 영향 일정이 없습니다.</div>';

    var newsEl = $("briefNews");
    newsEl.innerHTML = (B.headlines || []).map(function (n) {
      var href = /^https?:\/\//.test(n.url || "") ? n.url : null;
      var title = href ? '<a href="' + esc(href) + '" target="_blank" rel="noopener noreferrer">' + esc(n.title) + "</a>" : esc(n.title);
      return '<div class="list-row"><div class="t">' + title + '</div><div class="s">' + esc(n.source || "") + (n.time_kst ? " · " + esc(n.time_kst) : "") + "</div></div>";
    }).join("") || '<div class="empty">헤드라인을 불러오지 못했습니다.</div>';
  }

  // ───────────── 이벤트 ─────────────
  document.addEventListener("click", function (ev) {
    var el = ev.target.closest ? ev.target.closest("button") : null;
    if (!el) return;
    var d = el.dataset || {};
    if (d.horizon) { state.horizon = +d.horizon; saveState(); renderChips(); renderVerdict(); if (state.tab === "radar") renderOkx(); return; }
    if (d.coin) { state.coin = d.coin; saveState(); renderChips(); renderOkx(); return; }
    if (d.tf) { state.tf = d.tf; saveState(); renderChips(); renderOkx(); return; }
    if (d.hithorizon) { state.hitHorizon = +d.hithorizon; saveState(); renderChips(); renderHitRates(); return; }
    if (d.hitcoin) { state.hitCoin = d.hitcoin; saveState(); renderChips(); renderHitRates(); return; }
    if (d.wview) { whaleView = d.wview; try { sessionStorage.setItem("wr_wview", whaleView); } catch (e) {} renderWhales(); return; }
    if (d.wcoin) { whaleCoinFilter = d.wcoin; try { sessionStorage.setItem("wr_wcoin", whaleCoinFilter); } catch (e) {} renderWhales(); return; }
    if (d.lqcoin) { state.lqCoin = d.lqcoin; saveState(); renderLqChips(); renderLiqmap(); return; }
    if (d.addr) { copyAddr(d.addr); return; }
  });
  $("tabBtnRadar").addEventListener("click", function () { switchTab("radar"); });
  $("tabBtnLiqmap").addEventListener("click", function () { switchTab("liqmap"); });
  $("tabBtnBriefing").addEventListener("click", function () { switchTab("briefing"); });
  $("refreshBtn").addEventListener("click", function () {
    if (state.tab === "radar") loadRadar(true);
    else if (state.tab === "liqmap") loadLiqmap(true);
    else loadBriefing(true);
  });

  document.addEventListener("visibilitychange", function () {
    if (document.visibilityState !== "visible") return;
    var now = Date.now();
    if (state.tab === "radar" && now - state.lastRadarFetch > 120000) loadRadar(false);
    if (state.tab === "liqmap" && now - state.lastLqFetch > 120000) loadLiqmap(false);
    if (state.tab === "briefing" && now - state.lastBriefingFetch > 30 * 60000) loadBriefing(false);
  });
  setInterval(function () {
    if (document.visibilityState !== "visible") return;
    if (state.tab === "radar" && Date.now() - state.lastRadarFetch > 60000) { loadRadar(false).catch(function () {}); }
    if (state.tab === "liqmap" && Date.now() - state.lastLqFetch > 120000) { loadLiqmap(false).catch(function () {}); }
    if (state.S && state.S.as_of) updateHeader();
  }, 30000);

  // ───────────── 서비스 워커 (PWA + 자동 업데이트) ─────────────
  if ("serviceWorker" in navigator) {
    window.addEventListener("load", function () {
      var hadController = !!navigator.serviceWorker.controller;
      navigator.serviceWorker.register("/sw.js", { updateViaCache: "none" }).then(function (reg) {
        reg.update().catch(function () {});
        document.addEventListener("visibilitychange", function () {
          if (document.visibilityState === "visible") reg.update().catch(function () {});
        });
      }).catch(function () {});
      var reloading = false;
      navigator.serviceWorker.addEventListener("controllerchange", function () {
        if (!hadController) { hadController = true; toast("오프라인 사용 준비 완료"); return; }
        if (reloading) return;
        reloading = true;
        toast("새 버전으로 업데이트되었습니다");
        setTimeout(function () { window.location.reload(); }, 700);
      });
    });
  }

  // ───────────── 시작 ─────────────
  try {
    var qtab = new URLSearchParams(location.search).get("tab");
    if (qtab === "briefing" || qtab === "radar" || qtab === "liqmap") state.tab = qtab;
  } catch (e) {}
  renderChips();
  renderLqChips();
  switchTab(state.tab);
  renderFoot();
  if (state.tab === "radar") loadRadar(false);
  else if (state.tab === "briefing") loadBriefing(false);
})();
