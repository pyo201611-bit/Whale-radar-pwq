#!/usr/bin/env python3
"""☀️ 코인 아침 브리핑 스냅샷 생성기 (표준 라이브러리만 사용).

매일 아침 06:50 KST (GitHub Actions cron) 또는 서버 첫 요청 시 실행해
공개 시세·김프·공포탐욕·청산·펀딩비·주요 일정·헤드라인을 모아 JSON 으로 저장한다.

- 사용 API(모두 키 불필요): CoinGecko, Upbit, exchangerate-api(open.er-api.com),
  Hyperliquid, alternative.me(Fear & Greed), OKX(청산 주문), ForexFactory 주간 일정 피드, Google News RSS(한국어)
- 요약: 기본은 규칙 기반 한국어 불릿. 환경변수 OPENAI_API_KEY 또는 GEMINI_API_KEY 가 있으면
  문장 요약을 상위 모델로 한 번 더 다듬는다(실패하면 규칙 기반 요약만 사용, 키가 없어도 그대로 동작).
- CLI: python backend/briefing_job.py [--out backend/data/briefing]
"""
from __future__ import annotations

import email.utils
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE.parent) not in sys.path:
    sys.path.insert(0, str(HERE.parent))

try:
    from backend import radar as _radar  # type: ignore
except Exception:  # 실행 방식에 따라 backend 패키지 없이 단독 실행될 때
    import radar as _radar  # type: ignore

KST = timezone(timedelta(hours=9))
UA = "Mozilla/5.0 (WhaleRadarPWA/1.0)"
DISCLAIMER = "공개 온체인·거래소 데이터 기반 참고 지표이며 투자 권유가 아닙니다."
DATA_DIR = Path(os.environ.get("DATA_DIR") or (HERE / "data"))

FNG_LABEL_KO = [
    (24, "극단적 공포"),
    (44, "공포"),
    (55, "중립"),
    (75, "탐욕"),
    (100, "극단적 탐욕"),
]
IMPACT_KO = {"High": "높음", "Medium": "보통", "Low": "낮음", "Holiday": "휴장"}


def _http_text(url: str, timeout: float = 12.0) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "*/*"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


def _http_json(url: str, timeout: float = 12.0):
    return json.loads(_http_text(url, timeout=timeout))


def _fnum(x, default=0.0) -> float:
    try:
        v = float(x)
        return v if v == v else default
    except (TypeError, ValueError):
        return default


def _won(v) -> str:
    try:
        return f"{float(v):,.0f}원"
    except (TypeError, ValueError):
        return "-"


def _usd(v) -> str:
    try:
        f = float(v)
        return f"${f:,.0f}" if f >= 100 else f"${f:,.2f}"
    except (TypeError, ValueError):
        return "-"


def _pct(v, nd=2) -> str:
    if v is None:
        return "-"
    try:
        return f"{float(v):+.{nd}f}%"
    except (TypeError, ValueError):
        return "-"


def _fng_label_ko(v) -> str:
    try:
        n = int(v)
    except (TypeError, ValueError):
        return "-"
    for hi, label in FNG_LABEL_KO:
        if n <= hi:
            return label
    return "-"


def _fmt_usd_short(v) -> str:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return "-"
    a = abs(f)
    if a >= 1e9:
        return f"${f/1e9:,.2f}B"
    if a >= 1e6:
        return f"${f/1e6:,.1f}M"
    if a >= 1e3:
        return f"${f/1e3:,.0f}K"
    return f"${f:,.0f}"


# ─────────────────────────────── 개별 수집기 ───────────────────────────────
def fetch_prices(errors: list[str]) -> dict:
    """CoinGecko: USD/KRW 가격과 24h 변동."""
    out = {}
    try:
        ids = "bitcoin,ethereum"
        url = (f"https://api.coingecko.com/api/v3/simple/price?ids={ids}"
               "&vs_currencies=usd,krw&include_24hr_change=true&include_last_updated_at=true")
        d = _http_json(url)
        for sym, key in (("BTC", "bitcoin"), ("ETH", "ethereum")):
            row = d.get(key) or {}
            out[sym] = {
                "usd": _radar.r2(_fnum(row.get("usd")), 2),
                "krw": _radar.r2(_fnum(row.get("krw")), 0),
                "usd_24h_pct": _radar.r2(_fnum(row.get("usd_24h_change")), 2),
                "krw_24h_pct": _radar.r2(_fnum(row.get("krw_24h_change")), 2),
                "last_updated_epoch": row.get("last_updated_at"),
            }
    except Exception as e:  # noqa: BLE001
        errors.append(f"coingecko: {type(e).__name__}")
    return out


def fetch_upbit(errors: list[str]) -> dict:
    """Upbit KRW 시세 + KRW-USDT (환율 대용)."""
    out = {}
    try:
        d = _http_json("https://api.upbit.com/v1/ticker?markets=KRW-BTC,KRW-ETH")
        for row in d:
            sym = row.get("market", "").replace("KRW-", "")
            out[sym] = {
                "krw": row.get("trade_price"),
                "change_24h_pct": _radar.r2(_fnum(row.get("signed_change_rate")) * 100, 2),
                "high_24h_krw": row.get("high_price"),
                "low_24h_krw": row.get("low_price"),
                "acc_trade_value_24h_krw": row.get("acc_trade_price_24h"),
                "timestamp": row.get("trade_timestamp"),
            }
    except Exception as e:  # noqa: BLE001
        errors.append(f"upbit: {type(e).__name__}")
    usdt_krw = None
    try:
        d = _http_json("https://api.upbit.com/v1/ticker?markets=KRW-USDT")
        if d:
            usdt_krw = d[0].get("trade_price")
    except Exception as e:  # noqa: BLE001
        errors.append(f"upbit_usdt: {type(e).__name__}")
    out["_usdt_krw"] = usdt_krw
    return out


def fetch_fx(errors: list[str]) -> dict:
    """USD/KRW 환율 (exchangerate-api 무료 공개 엔드포인트)."""
    try:
        d = _http_json("https://open.er-api.com/v6/latest/USD")
        krw = (d.get("rates") or {}).get("KRW")
        return {"usd_krw": _radar.r2(_fnum(krw), 2), "source": "open.er-api.com", "updated_at": d.get("time_last_update_utc")}
    except Exception as e:  # noqa: BLE001
        errors.append(f"fx: {type(e).__name__}")
        return {"usd_krw": None, "source": None}


def fetch_fear_greed(errors: list[str]) -> dict:
    try:
        d = _http_json("https://api.alternative.me/fng/?limit=2")
        rows = d.get("data") or []
        if not rows:
            return {}
        cur = rows[0]
        prev = rows[1] if len(rows) > 1 else None
        return {
            "value": int(cur.get("value")),
            "label": _fng_label_ko(cur.get("value")),
            "label_en": cur.get("value_classification"),
            "prev_value": int(prev.get("value")) if prev else None,
            "timestamp": cur.get("timestamp"),
            "source": "alternative.me",
        }
    except Exception as e:  # noqa: BLE001
        errors.append(f"fear_greed: {type(e).__name__}")
        return {}


def fetch_hl(errors: list[str]) -> dict:
    """Hyperliquid 마크가·펀딩비·OI."""
    try:
        ctx = _radar.fetch_hl_ctx()
        return {sym: {
            "mark": ctx[sym].get("mark"),
            "change_24h_pct": ctx[sym].get("change_24h_pct"),
            "funding_1h_pct": ctx[sym].get("funding_1h_pct"),
            "funding_8h_pct": ctx[sym].get("funding_8h_pct"),
            "oi_usd": ctx[sym].get("oi_usd"),
            "day_ntl_vlm": ctx[sym].get("day_ntl_vlm"),
        } for sym in ("BTC", "ETH") if sym in ctx}
    except Exception as e:  # noqa: BLE001
        errors.append(f"hyperliquid: {type(e).__name__}")
        return {}


def _okx_contract_size(sym: str) -> float:
    """OKX USDT 무기한 계약 1장의 기초자산 수량 (BTC 0.01 / ETH 0.1). 공개 instruments API 로 확인."""
    try:
        d = _http_json(f"https://www.okx.com/api/v5/public/instruments?instType=SWAP&instId={sym}-USDT-SWAP")
        row = (d.get("data") or [{}])[0]
        ct_val = _fnum(row.get("ctVal"))
        if ct_val > 0:
            return ct_val
    except Exception:  # noqa: BLE001
        pass
    return 0.01 if sym == "BTC" else 0.1


def fetch_liquidations(errors: list[str], pages: int = 5) -> dict:
    """OKX 공개 청산 주문(체결) 최근 표본. 24시간 전체가 아니라 최근 수백 건의 시간 창을 집계한다."""
    per_coin = {}
    long_usd = short_usd = 0.0
    count = 0
    oldest = newest = None
    for sym in ("BTC", "ETH"):
        coin_long = coin_short = 0.0
        coin_n = 0
        after = None
        ct_val = _okx_contract_size(sym)
        for _ in range(max(1, pages)):
            qs = {"instType": "SWAP", "state": "filled", "instFamily": f"{sym}-USDT", "limit": "100"}
            if after is not None:
                qs["after"] = str(after)
            try:
                d = _http_json("https://www.okx.com/api/v5/public/liquidation-orders?" + urllib.parse.urlencode(qs))
            except Exception as e:  # noqa: BLE001
                errors.append(f"okx_liq_{sym}: {type(e).__name__}")
                break
            groups = d.get("data") or []
            details = [x for g in groups for x in (g.get("details") or [])]
            if not details:
                break
            for x in details:
                sz = _fnum(x.get("sz")) * ct_val  # 장 → 기초자산 수량
                px = _fnum(x.get("bkPx"))
                val = sz * px
                ts = int(_fnum(x.get("ts") or x.get("time")))
                if oldest is None or ts < oldest:
                    oldest = ts
                if newest is None or ts > newest:
                    newest = ts
                if x.get("posSide") == "long":
                    coin_long += val
                else:
                    coin_short += val
                coin_n += 1
            oldest_page = min(int(_fnum(x.get("ts") or x.get("time"))) for x in details)
            if after is not None and oldest_page >= after:
                break  # 더 이상 과거로 안 내려가면 중단
            after = oldest_page
        if coin_n:
            per_coin[sym] = {"long_usd": round(coin_long, 0), "short_usd": round(coin_short, 0),
                             "total_usd": round(coin_long + coin_short, 0), "count": coin_n}
            long_usd += coin_long
            short_usd += coin_short
            count += coin_n
    window_min = round((newest - oldest) / 60000, 1) if oldest and newest and newest > oldest else None
    return {
        "source": "OKX 선물 청산 주문(공개, 최근 표본)",
        "count": count,
        "window_minutes": window_min,
        "long_usd": round(long_usd, 0),
        "short_usd": round(short_usd, 0),
        "total_usd": round(long_usd + short_usd, 0),
        "coins": per_coin,
        "note": "OKX 공개 API는 최근 체결 청산 주문만 페이지 단위로 제공해 24시간 전체 합계가 아닌 최근 표본 합계입니다.",
    }


def fetch_calendar(errors: list[str], hours_ahead: int = 40) -> list[dict]:
    """ForexFactory 이번 주 주요 일정에서 USD 중·상 영향 이벤트만 추린다."""
    try:
        d = _http_json("https://nfs.faireconomy.media/ff_calendar_thisweek.json")
    except Exception as e:  # noqa: BLE001
        errors.append(f"calendar: {type(e).__name__}")
        return []
    now = datetime.now(timezone.utc)
    out = []
    for row in d if isinstance(d, list) else []:
        if row.get("country") != "USD":
            continue
        impact = row.get("impact") or ""
        if impact not in ("High", "Medium"):
            continue
        try:
            dt = datetime.fromisoformat(row.get("date"))
        except Exception:
            continue
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        if dt < now - timedelta(hours=1) or dt > now + timedelta(hours=hours_ahead):
            continue
        out.append({
            "time_kst": dt.astimezone(KST).strftime("%m/%d %H:%M"),
            "ts": int(dt.timestamp()),
            "country": "USD",
            "title": str(row.get("title") or ""),
            "impact": impact,
            "impact_ko": IMPACT_KO.get(impact, impact),
            "forecast": row.get("forecast") or "",
            "previous": row.get("previous") or "",
        })
    out.sort(key=lambda x: x["ts"])
    return out[:8]


def fetch_headlines(errors: list[str], limit: int = 6) -> list[dict]:
    """Google News RSS 한국어 검색 결과 (비트코인·이더리움)."""
    items = []
    for q in ("비트코인", "이더리움"):
        url = ("https://news.google.com/rss/search?" +
               urllib.parse.urlencode({"q": q, "hl": "ko", "gl": "KR", "ceid": "KR:ko"}))
        try:
            xml = _http_text(url, timeout=12.0)
            root = ET.fromstring(xml)
        except Exception as e:  # noqa: BLE001
            errors.append(f"news_{q}: {type(e).__name__}")
            continue
        for it in root.iter("item"):
            title = (it.findtext("title") or "").strip()
            link = (it.findtext("link") or "").strip()
            src_el = it.find("source")
            source = (src_el.text or "").strip() if src_el is not None else ""
            pub = (it.findtext("pubDate") or "").strip()
            if not title:
                continue
            # Google News 제목은 보통 "제목 - 매체" 형식 → 매체명은 따로 저장하고 제목에서 뗀다
            if source and title.endswith(" - " + source):
                title = title[: -(len(source) + 3)].strip()
            elif " - " in title and not source:
                title, source = title.rsplit(" - ", 1)
            try:
                dt = email.utils.parsedate_to_datetime(pub)
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                ts = int(dt.timestamp())
                time_kst = dt.astimezone(KST).strftime("%m/%d %H:%M")
            except Exception:
                ts, time_kst = 0, ""
            items.append({"title": title, "source": source, "url": link, "ts": ts, "time_kst": time_kst, "query": q})
    # 최신순 + 제목 중복 제거, 같은 매체가 목록을 독점하지 않도록 매체당 최대 2건
    seen = set()
    out = []
    per_source: dict[str, int] = {}
    rest = []
    for it in sorted(items, key=lambda x: -x["ts"]):
        key = it["title"][:40]
        if key in seen:
            continue
        seen.add(key)
        src = it.get("source") or ""
        if per_source.get(src, 0) < 2:
            per_source[src] = per_source.get(src, 0) + 1
            out.append(it)
            if len(out) >= limit:
                break
        else:
            rest.append(it)
    for it in rest:
        if len(out) >= limit:
            break
        out.append(it)
    out.sort(key=lambda x: -x["ts"])
    return out[:limit]


# ─────────────────────────────── 요약 ───────────────────────────────
def build_rule_summary(b: dict) -> list[str]:
    bullets: list[str] = []
    c = b.get("coins") or {}
    price_parts = []
    for sym in ("BTC", "ETH"):
        row = c.get(sym) or {}
        if row.get("usd"):
            price_parts.append(f"{sym} {_usd(row['usd'])} ({_pct(row.get('usd_24h_pct'))}, 24h)")
    if price_parts:
        bullets.append(" · ".join(price_parts))

    kimp_parts = []
    for sym in ("BTC", "ETH"):
        row = c.get(sym) or {}
        if row.get("premium_pct") is not None:
            kimp_parts.append(f"{sym} {_pct(row['premium_pct'])}")
    if kimp_parts:
        avg = sum(((c.get(s) or {}).get("premium_pct") or 0) for s in ("BTC", "ETH")) / max(1, sum(1 for s in ("BTC", "ETH") if (c.get(s) or {}).get("premium_pct") is not None))
        tone = "국내 가격이 해외보다 높은 김치 프리미엄 구간" if avg > 0.3 else ("국내 가격이 해외보다 낮은 역프리미엄 구간" if avg < -0.3 else "국내외 가격차가 거의 없는 상태")
        bullets.append(f"김프 {', '.join(kimp_parts)} — {tone}")

    fng = b.get("fear_greed") or {}
    if fng.get("value") is not None:
        prev = f" (전일 {fng['prev_value']})" if fng.get("prev_value") is not None else ""
        bullets.append(f"공포·탐욕 지수 {fng['value']} · {fng.get('label')}{prev}")

    hlp = b.get("hl") or {}
    fund_parts = []
    for sym in ("BTC", "ETH"):
        row = hlp.get(sym) or {}
        if row.get("funding_1h_pct") is not None:
            fund_parts.append(f"{sym} {row['funding_1h_pct']:+.5f}%/h")
    if fund_parts:
        bullets.append(f"하이퍼리퀴드 펀딩비 {' · '.join(fund_parts)}")

    liq = b.get("liquidations") or {}
    if liq.get("count"):
        win = f"약 {liq['window_minutes']:.0f}분" if liq.get("window_minutes") else "최근 표본"
        lean = "롱 청산 우세" if liq["long_usd"] > liq["short_usd"] * 1.15 else ("숏 청산 우세" if liq["short_usd"] > liq["long_usd"] * 1.15 else "롱·숏 비슷")
        bullets.append(f"OKX 최근 청산 {liq['count']}건({win}) {_fmt_usd_short(liq['total_usd'])} — 롱 {_fmt_usd_short(liq['long_usd'])} / 숏 {_fmt_usd_short(liq['short_usd'])} ({lean})")

    cal = b.get("calendar") or []
    if cal:
        top = " / ".join(f"{x['time_kst']} {x['title']} ({x['impact_ko']})" for x in cal[:3])
        bullets.append(f"주요 일정: {top}")

    hl = b.get("headlines") or []
    if hl:
        bullets.append("헤드라인: " + " · ".join(x["title"] for x in hl[:2]))
    return bullets


def ai_summarize(b: dict) -> tuple[str | None, str | None]:
    """선택형 AI 문장 요약. (요약문, 사용모델) — 키가 없거나 실패하면 (None, None)."""
    facts = {
        "coins": {k: {kk: vv for kk, vv in (v or {}).items()} for k, v in (b.get("coins") or {}).items()},
        "fx": b.get("fx"),
        "fear_greed": b.get("fear_greed"),
        "liquidations": b.get("liquidations"),
        "hyperliquid": b.get("hl"),
        "calendar": b.get("calendar"),
        "headlines": [x.get("title") for x in (b.get("headlines") or [])],
        "rule_summary": b.get("summary_bullets"),
    }
    prompt = (
        "아래 코인 시장 아침 데이터를 한국어 3~4문장으로 요약해 주세요. "
        "제공된 숫자와 사실만 사용하고, 매수·매도 추천이나 투자 권유 표현은 쓰지 마세요. "
        "마지막 문장은 '참고 지표이며 투자 권유가 아닙니다.'로 끝내세요.\n\n"
        + json.dumps(facts, ensure_ascii=False)
    )

    openai_key = os.environ.get("OPENAI_API_KEY")
    if openai_key:
        try:
            model = os.environ.get("OPENAI_MODEL", "gpt-4o-mini")
            body = json.dumps({
                "model": model,
                "messages": [
                    {"role": "system", "content": "당신은 코인 시장 데이터를 중립적으로 요약하는 도우미입니다."},
                    {"role": "user", "content": prompt},
                ],
                "temperature": 0.3,
                "max_tokens": 400,
            }).encode("utf-8")
            req = urllib.request.Request(
                "https://api.openai.com/v1/chat/completions", data=body,
                headers={"Content-Type": "application/json", "Authorization": f"Bearer {openai_key}"}, method="POST")
            with urllib.request.urlopen(req, timeout=25) as r:
                d = json.loads(r.read().decode("utf-8"))
            text = ((d.get("choices") or [{}])[0].get("message") or {}).get("content")
            if text:
                return text.strip(), f"openai:{model}"
        except Exception:  # noqa: BLE001
            pass

    gemini_key = os.environ.get("GEMINI_API_KEY")
    if gemini_key:
        try:
            model = os.environ.get("GEMINI_MODEL", "gemini-2.0-flash")
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={urllib.parse.quote(gemini_key)}"
            body = json.dumps({"contents": [{"parts": [{"text": prompt}]}]}).encode("utf-8")
            req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"}, method="POST")
            with urllib.request.urlopen(req, timeout=25) as r:
                d = json.loads(r.read().decode("utf-8"))
            parts = (((d.get("candidates") or [{}])[0].get("content") or {}).get("parts") or [])
            text = "".join(p.get("text", "") for p in parts).strip()
            if text:
                return text, f"gemini:{model}"
        except Exception:  # noqa: BLE001
            pass
    return None, None


# ─────────────────────────────── 조합 ───────────────────────────────
def build_briefing(use_ai: bool = True) -> dict:
    errors: list[str] = []
    prices = fetch_prices(errors)
    upbit = fetch_upbit(errors)
    fx = fetch_fx(errors)
    fng = fetch_fear_greed(errors)
    hl = fetch_hl(errors)
    liq = fetch_liquidations(errors)
    cal = fetch_calendar(errors)
    news = fetch_headlines(errors)

    usdkrw = (fx or {}).get("usd_krw") or upbit.get("_usdt_krw")
    fx_source = (fx or {}).get("source") if fx.get("usd_krw") else "upbit KRW-USDT"
    if not fx.get("usd_krw") and upbit.get("_usdt_krw"):
        fx = {"usd_krw": upbit.get("_usdt_krw"), "source": "upbit KRW-USDT (대체)"}

    coins = {}
    for sym in ("BTC", "ETH"):
        p = prices.get(sym) or {}
        u = upbit.get(sym) or {}
        h = hl.get(sym) or {}
        usd = p.get("usd") if p.get("usd") is not None else h.get("mark")
        upbit_krw = u.get("krw")
        overseas_krw = (usd * usdkrw) if (usd and usdkrw) else None
        premium_pct = _radar.r2((upbit_krw / overseas_krw - 1) * 100, 2) if (upbit_krw and overseas_krw) else None
        coins[sym] = {
            "usd": usd,
            "krw": p.get("krw"),
            "upbit_krw": upbit_krw,
            "overseas_krw": _radar.r2(overseas_krw, 0) if overseas_krw else None,
            "premium_pct": premium_pct,
            "usd_24h_pct": p.get("usd_24h_pct") if p.get("usd_24h_pct") is not None else h.get("change_24h_pct"),
            "upbit_24h_pct": u.get("change_24h_pct"),
            "mark": h.get("mark"),
            "funding_1h_pct": h.get("funding_1h_pct"),
            "funding_8h_pct": h.get("funding_8h_pct"),
            "oi_usd": h.get("oi_usd"),
            "volume_24h_krw": u.get("acc_trade_value_24h_krw"),
        }

    now_kst = datetime.now(KST)
    b = {
        "ok": True,
        "version": "pwa-1",
        "date_kst": now_kst.strftime("%Y-%m-%d"),
        "generated_at": now_kst.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "generated_at_kst": now_kst.strftime("%Y-%m-%d %H:%M KST"),
        "coins": coins,
        "fx": fx,
        "fear_greed": fng,
        "liquidations": liq,
        "hl": hl,
        "calendar": cal,
        "headlines": news,
        "errors": errors,
        "sources": [
            "CoinGecko simple/price", "Upbit ticker", "open.er-api.com (USD/KRW)",
            "alternative.me Fear & Greed", "Hyperliquid metaAndAssetCtxs",
            "OKX public liquidation-orders", "ForexFactory this-week calendar", "Google News RSS (ko)",
        ],
        "disclaimer": DISCLAIMER,
    }
    b["summary_bullets"] = build_rule_summary(b)
    b["ai_summary"], b["ai_model"] = (ai_summarize(b) if use_ai else (None, None))
    return b


def save_briefing(b: dict, out_dir: Path | None = None) -> list[Path]:
    out_dir = Path(out_dir) if out_dir else (DATA_DIR / "briefing")
    out_dir.mkdir(parents=True, exist_ok=True)
    paths = []
    for name in (f"{b.get('date_kst') or datetime.now(KST).strftime('%Y-%m-%d')}.json", "latest.json"):
        p = out_dir / name
        tmp = p.with_suffix(".json.tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(b, f, ensure_ascii=False, indent=1)
        os.replace(tmp, p)
        paths.append(p)
    return paths


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    out_dir = None
    if "--out" in args:
        i = args.index("--out")
        if i + 1 < len(args):
            out_dir = Path(args[i + 1])
    no_ai = "--no-ai" in args
    jitter = os.environ.get("BRIEFING_JITTER_SEC")
    if jitter:
        time.sleep(min(60.0, max(0.0, _fnum(jitter))))

    b = build_briefing(use_ai=not no_ai)
    paths = save_briefing(b, out_dir)
    print(json.dumps({
        "ok": True,
        "saved": [str(p) for p in paths],
        "date_kst": b["date_kst"],
        "bullets": len(b["summary_bullets"]),
        "ai": bool(b.get("ai_summary")),
        "errors": b["errors"],
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
