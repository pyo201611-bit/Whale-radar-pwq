#!/usr/bin/env python3
"""고래 포지션 레이더 PWA — 신호별 과거 적중률 일일 자동 갱신.

미니앱 「고래 포지션 레이더」의 work/whale-radar-hit-rates/update_hit_rates.py 와 같은 계산 규칙을
그대로 쓰되, 이 PWA 저장소 안에서 혼자 돌도록 정리한 것:
  1) 공개 API(OKX rubik/캔들, Hyperliquid funding)에서 새 구간만 증분 수집해
     캐시 폴더(기본 scripts/hit_rates_cache, 환경변수 HIT_RATES_CACHE_DIR)에 누적 보관.
     · OKX 롱/숏 계정비·테이커는 최근 30일만 제공되므로 매일 증분을 기존 캐시에 병합해
       관측 기간이 줄지 않게 유지한다.
     · 캐시가 없으면 scripts/hit_rates_cache_seed/ 를 씨앗으로 복사한다(첫 실행·GitHub Actions 용).
  2) 진입=신호 확정 다음 1H 봉 시가, 청산=1/4/12/24/48h 뒤 1H 봉 시가, 쿨다운, excursion,
     short_win_avg 를 포함해 전체를 다시 계산한다.
  3) backend/data/whale_signal_log.jsonl 의 whale_net 발화를 실측 채점한다.
     만기 도달 표본이 없으면 unverified:true 유지, 있으면 coins 를 채우고 unverified:false.
  4) backend/data/hit_rates.json 하나만 원자적으로 저장한다(PWA 서버의 /api/hit-rates 가 읽는 파일).

실행: python3 scripts/update_hit_rates.py            # 수집·계산·저장
      python3 scripts/update_hit_rates.py --offline  # API 없이 캐시만으로 재계산(검증용)
      python3 scripts/update_hit_rates.py --dry-run  # 저장 없이 결과만 출력
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import statistics
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, ".."))
# 캐시 폴더: GitHub Actions 에서는 actions/cache 로 유지하고, 첫 실행엔 씨앗(seed)을 복사한다.
CACHE = os.environ.get("HIT_RATES_CACHE_DIR") or os.path.join(HERE, "hit_rates_cache")
SEED_CACHE = os.path.join(HERE, "hit_rates_cache_seed")
STATE_PATH = os.path.join(CACHE, "state.json")

# whale_net 실측 채점용 신호 기록(스냅샷 사본). 없으면 whale_net 은 미검증으로 남는다.
SIGNAL_LOG = os.environ.get("WHALE_SIGNAL_LOG") or os.path.join(REPO, "backend", "data", "whale_signal_log.jsonl")
OUT_HIT_RATES = os.path.join(REPO, "backend", "data", "hit_rates.json")

H = 3600 * 1000
D = 24 * H
HORIZONS = (1, 4, 12, 24, 48)
SHORT_TP_WINDOWS = ((3, "w3h"), (12, "w12h"))
FUND_DELTA = 0.00003   # 1H 펀딩비 변화 절댓값
FUND_HIGH = 0.00004    # 시간당 펀딩비 고수준
FUND_NEG = -0.00002    # 시간당 펀딩비 마이너스 극단
UA = "Mozilla/5.0 (WhaleRadarHistory/1.0)"

# 일일 갱신 알림 기준
HIT_JUMP_ALERT_PP = 10.0        # 주요 신호 ALL 24h 적중률 직전 대비 ±10%p 이상
HIT_JUMP_MIN_N = 10             # 표본 10건 이상인 칸만 비교
WHALE_MILESTONES = (10, 30)     # whale_net 실측 표본 단계


# ───────────────────────────── 공용 도우미 ─────────────────────────────
def iso(ms):
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc).strftime("%Y-%m-%d %H:%M")


def iso_day(ms):
    return iso(ms)[:10]


def atomic_write_text(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f"{path}.tmp.{os.getpid()}"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def atomic_write_json(path, obj, indent=1):
    text = json.dumps(obj, ensure_ascii=False, indent=indent)
    atomic_write_text(path, text)
    return len(text.encode("utf-8"))


def http_json(url, payload=None, timeout=25.0):
    headers = {"User-Agent": UA, "Accept": "application/json"}
    body = None
    if payload is not None:
        headers["Content-Type"] = "application/json"
        body = json.dumps(payload).encode()
    req = urllib.request.Request(url, data=body, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())


def okx_data(path, params, timeout=20.0):
    url = f"https://www.okx.com{path}?{urllib.parse.urlencode(params)}"
    last = None
    for attempt in range(5):
        try:
            r = http_json(url, None, timeout)
        except urllib.error.HTTPError as e:
            try:
                r = json.loads(e.read().decode())
            except Exception:
                raise RuntimeError(f"OKX HTTP {e.code} :: {path}")
        if isinstance(r, dict) and str(r.get("code")) == "0":
            return r.get("data") or []
        last = r
        if isinstance(r, dict) and str(r.get("code")) == "50011":  # Too Many Requests
            time.sleep(1.5 + attempt * 1.5)
            continue
        break
    raise RuntimeError(f"OKX error {last.get('code') if isinstance(last, dict) else last} "
                       f"{last.get('msg') if isinstance(last, dict) else ''} :: {path} {params.get('begin','')}")


def hl_info(payload, timeout=25.0):
    return http_json("https://api.hyperliquid.xyz/info", payload, timeout)


# ───────────────────────────── 캐시 I/O ─────────────────────────────
CACHE_FILES = [
    "okx_candles_1h_BTC.json", "okx_candles_1h_ETH.json",
    "okx_oi_1h_BTC.json", "okx_oi_1h_ETH.json",
    "okx_oi_4h_BTC.json", "okx_oi_4h_ETH.json",
    "okx_ls_1h_BTC.json", "okx_ls_1h_ETH.json",
    "okx_taker_1h_BTC.json", "okx_taker_1h_ETH.json",
    "hl_funding_BTC.json", "hl_funding_ETH.json",
]


def seed_cache():
    """자기 캐시가 없으면 scripts/hit_rates_cache_seed/ 를 씨앗으로 복사."""
    os.makedirs(CACHE, exist_ok=True)
    for name in CACHE_FILES:
        dst = os.path.join(CACHE, name)
        src = os.path.join(SEED_CACHE, name)
        if not os.path.exists(dst) and os.path.exists(src):
            with open(src, "rb") as f:
                atomic_write_text(dst, f.read().decode("utf-8"))


def load_cache(name):
    path = os.path.join(CACHE, name)
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def save_cache(name, rows):
    path = os.path.join(CACHE, name)
    tmp = f"{path}.tmp.{os.getpid()}"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(rows, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, path)


def merge_rows(existing, new_rows, key_fn):
    seen = {}
    for r in existing or []:
        try:
            seen[key_fn(r)] = r
        except Exception:
            continue
    for r in new_rows:
        try:
            seen[key_fn(r)] = r
        except Exception:
            continue
    return [seen[k] for k in sorted(seen)]


# ───────────────────────────── 증분 수집 ─────────────────────────────
def fetch_okx_candles_1h(coin, end_excl):
    """OKX history-candles(1H) 를 after 페이지네이션으로 증분 수집."""
    name = f"okx_candles_1h_{coin}.json"
    existing = load_cache(name) or []
    last_ts = max((int(r[0]) for r in existing), default=None)
    inst = f"{coin}-USDT-SWAP"
    cursor = end_excl + H
    new_rows = []
    calls = 0
    while calls < 60:
        data = okx_data("/api/v5/market/history-candles",
                        {"instId": inst, "bar": "1H", "after": str(cursor), "limit": "100"})
        calls += 1
        if not data:
            break
        new_rows.extend(data)
        oldest = min(int(r[0]) for r in data)
        if last_ts is not None and oldest <= last_ts:
            break
        if last_ts is None and len(existing) + len(new_rows) >= 9100:
            break
        cursor = oldest
        if last_ts is not None and cursor <= last_ts:
            break
        time.sleep(0.13)
    # 진행 중인(완료되지 않은) 현재 시각 봉은 제외
    new_rows = [r for r in new_rows if int(r[0]) < end_excl]
    if last_ts is None:
        new_rows = [r for r in new_rows if int(r[0]) >= end_excl - 375 * D]
    merged = merge_rows(existing, new_rows, lambda r: int(r[0]))
    save_cache(name, merged)
    return len(merged), iso(int(merged[0][0])) if merged else "-", iso(int(merged[-1][0])) if merged else "-"


def fetch_okx_rubik(name, path, base_params, period_ms, window_ms, end_excl, min_start_ms=None, max_start_age_ms=None):
    """OKX rubik 통계를 begin/end 창으로 증분 수집(창 경계는 겹치게 호출해 중복은 병합)."""
    existing = load_cache(name) or []
    last_ts = max((int(r[0]) for r in existing), default=None)
    if last_ts is None:
        start = end_excl - (max_start_age_ms or window_ms * 2)
    else:
        start = last_ts - 12 * H
        start = start // period_ms * period_ms
    if min_start_ms is not None:
        start = max(start, min_start_ms)
    if max_start_age_ms is not None:
        start = max(start, end_excl - max_start_age_ms)
    new_rows = []
    cur = start
    calls = 0
    while cur < end_excl and calls < 80:
        end = min(cur + window_ms, end_excl)
        params = dict(base_params)
        params.update({"begin": str(cur), "end": str(end)})
        data = okx_data(path, params)
        calls += 1
        new_rows.extend(data or [])
        if end >= end_excl:
            break
        cur = end  # 경계 겹침(중복은 ts 로 병합)
        time.sleep(0.42)
    new_rows = [r for r in new_rows if int(r[0]) < end_excl]
    merged = merge_rows(existing, new_rows, lambda r: int(r[0]))
    save_cache(name, merged)
    return len(merged), iso(int(merged[0][0])) if merged else "-", iso(int(merged[-1][0])) if merged else "-"


def fetch_hl_funding(coin, end_excl):
    name = f"hl_funding_{coin}.json"
    existing = load_cache(name) or []
    last_ts = max((int(r["time"]) for r in existing), default=None)
    cursor = (last_ts - 2 * H) if last_ts is not None else (end_excl - 370 * D)
    rows = []
    calls = 0
    while cursor < end_excl and calls < 40:
        batch = hl_info({"type": "fundingHistory", "coin": coin, "startTime": cursor, "endTime": end_excl})
        calls += 1
        if not isinstance(batch, list) or not batch:
            break
        rows.extend(batch)
        last_t = max(int(b["time"]) for b in batch)
        if last_t <= cursor or len(batch) < 500:
            break
        cursor = last_t + 1
        time.sleep(0.12)
    merged = merge_rows(existing, rows, lambda r: int(r["time"]) // H * H)
    save_cache(name, merged)
    return len(merged), iso(int(merged[0]["time"])) if merged else "-", iso(int(merged[-1]["time"])) if merged else "-"


def collect(end_excl):
    seed_cache()
    errors = []
    info = {}
    for coin in ("BTC", "ETH"):
        steps = [
            ("candles", lambda c=coin: fetch_okx_candles_1h(c, end_excl)),
            ("oi1h", lambda c=coin: fetch_okx_rubik(
                f"okx_oi_1h_{c}.json", "/api/v5/rubik/stat/contracts/open-interest-history",
                {"instId": f"{c}-USDT-SWAP", "period": "1H", "limit": "100"},
                H, 48 * H, end_excl, max_start_age_ms=62 * D)),
            ("oi4h", lambda c=coin: fetch_okx_rubik(
                f"okx_oi_4h_{c}.json", "/api/v5/rubik/stat/contracts/open-interest-history",
                {"instId": f"{c}-USDT-SWAP", "period": "4H", "limit": "100"},
                4 * H, 16 * D, end_excl, max_start_age_ms=250 * D)),
            ("ls1h", lambda c=coin: fetch_okx_rubik(
                f"okx_ls_1h_{c}.json", "/api/v5/rubik/stat/contracts/long-short-account-ratio",
                {"ccy": c, "period": "1H", "limit": "100"},
                H, 48 * H, end_excl, max_start_age_ms=29 * D)),
            ("taker1h", lambda c=coin: fetch_okx_rubik(
                f"okx_taker_1h_{c}.json", "/api/v5/rubik/stat/taker-volume",
                {"ccy": c, "instType": "CONTRACTS", "period": "1H", "limit": "100"},
                H, 48 * H, end_excl, max_start_age_ms=29 * D)),
            ("funding", lambda c=coin: fetch_hl_funding(c, end_excl)),
        ]
        for key, fn in steps:
            try:
                n, first, last = fn()
                info[f"{coin}_{key}"] = {"rows": n, "from": first, "to": last}
            except Exception as e:  # noqa: BLE001
                errors.append(f"{coin} {key}: {e}")
            time.sleep(0.15)
    return info, errors


# ───────────────────────────── 계산 (기존 규칙 그대로) ─────────────────────────────
def build_price_map(coin):
    rows = load_cache(f"okx_candles_1h_{coin}.json") or []
    out = {}
    for r in rows:
        out[int(r[0])] = {"open": float(r[1]), "close": float(r[4]), "high": float(r[2]), "low": float(r[3])}
    return out


def price_dir_at(price, ts, dur_ms):
    first = price.get(ts)
    last = price.get(ts + dur_ms - H)
    if not first or not last:
        return None
    delta = last["close"] - first["open"]
    if delta > 0:
        return "long"
    if delta < 0:
        return "short"
    return None


def horizons_stats(events, price):
    res = {}
    for h in HORIZONS:
        dir_rets, raw_rets, hits = [], [], []
        for confirm_ts, direction in events:
            entry_bar = price.get(confirm_ts)
            exit_bar = price.get(confirm_ts + h * H)
            if not entry_bar or not exit_bar:
                continue
            entry = entry_bar["open"]
            exit_px = exit_bar["open"]
            if entry <= 0:
                continue
            raw = exit_px / entry - 1
            dir_ret = raw if direction == "long" else -raw
            dir_rets.append(dir_ret)
            raw_rets.append(raw)
            hits.append(1 if dir_ret > 0 else 0)
        n = len(dir_rets)
        if n == 0:
            res[str(h)] = {"n": 0, "hit_pct": None, "avg_pct": None, "median_pct": None, "raw_avg_pct": None,
                           "win_avg_ret_pct": None}
            continue
        wins = [r for r in dir_rets if r > 0]
        res[str(h)] = {
            "n": n,
            "hit_pct": round(100.0 * sum(hits) / n, 1),
            "avg_pct": round(100.0 * statistics.mean(dir_rets), 2),
            "median_pct": round(100.0 * statistics.median(dir_rets), 2),
            "raw_avg_pct": round(100.0 * statistics.mean(raw_rets), 2),
            "win_avg_ret_pct": round(100.0 * statistics.mean(wins), 2) if wins else None,
        }
    return res


def cooldown_filter(events, cooldown_ms):
    kept = []
    last_bar = None
    for bar_ts, confirm_ts, direction in sorted(events):
        if last_bar is not None and bar_ts - last_bar < cooldown_ms:
            continue
        kept.append((confirm_ts, direction))
        last_bar = bar_ts
    return kept


def pct_linear(sorted_vals, q):
    n = len(sorted_vals)
    if n == 0:
        return None
    if n == 1:
        return sorted_vals[0]
    idx = q * (n - 1)
    lo = int(idx)
    hi = min(lo + 1, n - 1)
    frac = idx - lo
    return sorted_vals[lo] * (1 - frac) + sorted_vals[hi] * frac


def excursion_raw(events, price):
    out = {str(h): [] for h in HORIZONS}
    for confirm_ts, direction in events:
        entry_bar = price.get(confirm_ts)
        if not entry_bar:
            continue
        entry = entry_bar["open"]
        if entry <= 0:
            continue
        for h in HORIZONS:
            exit_bar = price.get(confirm_ts + h * H)
            if not exit_bar:
                continue
            raw = exit_bar["open"] / entry - 1
            dir_ret = raw if direction == "long" else -raw
            lows, highs = [], []
            complete = True
            for k in range(h):
                b = price.get(confirm_ts + k * H)
                if not b:
                    complete = False
                    break
                lows.append(b["low"])
                highs.append(b["high"])
            if not complete or not lows:
                continue
            lo, hi = min(lows), max(highs)
            if direction == "long":
                mae = min(0.0, (lo - entry) / entry * 100.0)
                mfe = max(0.0, (hi - entry) / entry * 100.0)
            else:
                mae = min(0.0, (entry - hi) / entry * 100.0)
                mfe = max(0.0, (entry - lo) / entry * 100.0)
            out[str(h)].append((dir_ret, mae, mfe))
    return out


def _exc_stats(rows):
    all_mae = sorted(-r[1] for r in rows)
    all_mfe = sorted(r[2] for r in rows)
    wins = [r for r in rows if r[0] > 0]
    win_mae = sorted(-r[1] for r in wins)
    win_mfe = sorted(r[2] for r in wins)

    def rnd(x):
        return round(x, 2) if x is not None else None

    def pack(mae_s, mfe_s, n):
        if n == 0:
            return {"n": 0, "mae_median": None, "mae_p75": None, "mae_p90": None, "mae_worst": None,
                    "mfe_median": None, "mfe_p75": None, "mfe_p90": None, "mfe_max": None,
                    "mfe_avg": None}
        return {
            "n": n,
            "mae_median": rnd(-pct_linear(mae_s, 0.50)),
            "mae_p75": rnd(-pct_linear(mae_s, 0.75)),
            "mae_p90": rnd(-pct_linear(mae_s, 0.90)),
            "mae_worst": rnd(-mae_s[-1]),
            "mfe_median": rnd(pct_linear(mfe_s, 0.50)),
            "mfe_p75": rnd(pct_linear(mfe_s, 0.75)),
            "mfe_p90": rnd(pct_linear(mfe_s, 0.90)),
            "mfe_max": rnd(mfe_s[-1]),
            "mfe_avg": rnd(statistics.mean(mfe_s)),
        }

    return {"all": pack(all_mae, all_mfe, len(rows)), "wins_only": pack(win_mae, win_mfe, len(wins))}


def short_tp_raw(events, price):
    out = {name: [] for _, name in SHORT_TP_WINDOWS}
    for confirm_ts, direction in events:
        entry_bar = price.get(confirm_ts)
        if not entry_bar:
            continue
        entry = entry_bar["open"]
        if entry <= 0:
            continue
        for hours, name in SHORT_TP_WINDOWS:
            exit_bar = price.get(confirm_ts + hours * H)
            if not exit_bar:
                continue
            raw = exit_bar["open"] / entry - 1
            dir_ret = raw if direction == "long" else -raw
            lows, highs = [], []
            complete = True
            for k in range(hours):
                b = price.get(confirm_ts + k * H)
                if not b:
                    complete = False
                    break
                lows.append(b["low"])
                highs.append(b["high"])
            if not complete or not lows:
                continue
            lo, hi = min(lows), max(highs)
            if direction == "long":
                mfe = max(0.0, (hi - entry) / entry * 100.0)
            else:
                mfe = max(0.0, (entry - lo) / entry * 100.0)
            out[name].append((dir_ret, mfe))
    return out


def _short_tp_stats(rows):
    def rnd(x):
        return round(x, 2) if x is not None else None

    wins = [r for r in rows if r[0] > 0]
    return {
        "n_total": len(rows),
        "n_win": len(wins),
        "win_mfe_avg_pct": rnd(statistics.mean(r[1] for r in wins)) if wins else None,
        "win_close_avg_pct": rnd(100.0 * statistics.mean(r[0] for r in wins)) if wins else None,
        "all_mfe_avg_pct": rnd(statistics.mean(r[1] for r in rows)) if rows else None,
    }


def pooled(by_coin):
    out = {}
    for h in HORIZONS:
        n = sum((by_coin[c][str(h)]["n"] or 0) for c in by_coin)
        if n == 0:
            out[str(h)] = {"n": 0, "hit_pct": None, "avg_pct": None, "median_pct": None, "raw_avg_pct": None,
                           "win_avg_ret_pct": None}
            continue
        hit = sum((by_coin[c][str(h)]["hit_pct"] or 0) * (by_coin[c][str(h)]["n"] or 0) for c in by_coin) / n
        avg = sum((by_coin[c][str(h)]["avg_pct"] or 0) * (by_coin[c][str(h)]["n"] or 0) for c in by_coin) / n
        raw = sum((by_coin[c][str(h)]["raw_avg_pct"] or 0) * (by_coin[c][str(h)]["n"] or 0) for c in by_coin) / n
        med = [by_coin[c][str(h)]["median_pct"] for c in by_coin if by_coin[c][str(h)]["n"]]
        out[str(h)] = {
            "n": n,
            "hit_pct": round(hit, 1),
            "avg_pct": round(avg, 2),
            "median_pct": round(statistics.mean(med), 2) if med else None,
            "raw_avg_pct": round(raw, 2),
            "win_avg_ret_pct": None,
        }
    return out


def finalize_coin_block(by_coin, excur_by_coin, short_tp_by_coin, sid):
    """excursion·short_win_avg·ALL 풀링을 기존 build_hit_rates 와 동일하게 채운다."""
    by_coin["ALL"] = pooled({c: by_coin[c] for c in ("BTC", "ETH")})
    for h in HORIZONS:
        for coin in ("BTC", "ETH"):
            ex = _exc_stats(excur_by_coin[coin][str(h)])
            if ex["all"]["n"] != by_coin[coin][str(h)]["n"]:
                print(f"  [warn] {sid} {coin} {h}h excursion n={ex['all']['n']} != stats n={by_coin[coin][str(h)]['n']}")
            by_coin[coin][str(h)]["excursion"] = ex
        pooled_rows = excur_by_coin["BTC"][str(h)] + excur_by_coin["ETH"][str(h)]
        pooled_wins = [r[0] for r in pooled_rows if r[0] > 0]
        by_coin["ALL"][str(h)]["win_avg_ret_pct"] = round(100.0 * statistics.mean(pooled_wins), 2) if pooled_wins else None
        ex_all = _exc_stats(pooled_rows)
        if ex_all["all"]["n"] != by_coin["ALL"][str(h)]["n"]:
            print(f"  [warn] {sid} ALL {h}h excursion n={ex_all['all']['n']} != stats n={by_coin['ALL'][str(h)]['n']}")
        by_coin["ALL"][str(h)]["excursion"] = ex_all
    for coin in ("BTC", "ETH"):
        by_coin[coin]["short_win_avg"] = {
            name: _short_tp_stats(short_tp_by_coin[coin][name]) for _, name in SHORT_TP_WINDOWS
        }
    by_coin["ALL"]["short_win_avg"] = {
        name: _short_tp_stats(short_tp_by_coin["BTC"][name] + short_tp_by_coin["ETH"][name])
        for _, name in SHORT_TP_WINDOWS
    }


SIGNAL_DEFS = [
    # id, 이름, tf, 판정규칙 설명, 쿨다운(ms)
    ("oi1h_trend", "1H OI 급변 ±3.5%", "1H", "OI 급변 봉의 가격 방향 추종(상승 봉=롱, 하락 봉=숏)", 12 * H),
    ("oi4h_trend", "4H OI 급변 ±6.0%", "4H", "OI 급변 4H 봉의 가격 방향 추종(상승 봉=롱, 하락 봉=숏)", 24 * H),
    ("taker_buy", "1H 테이커 매수 우위 ≥1.60", "1H", "강한 시장가 매수 → 롱 판정", 12 * H),
    ("taker_sell", "1H 테이커 매도 우위 ≤0.62", "1H", "강한 시장가 매도 → 숏 판정", 12 * H),
    ("ls_surge", "1H 롱/숏 계정비 +10%↑", "1H", "개인 계정 롱 과열 → 역지표 숏 판정", 12 * H),
    ("ls_drop", "1H 롱/숏 계정비 −10%↓", "1H", "개인 계정 롱 청산 → 역지표 롱 판정", 12 * H),
    ("fund_surge", "펀딩비 1H 급등 Δ≥+0.00003", "1H", "롱 과열 → 역지표 숏 판정", 12 * H),
    ("fund_drop", "펀딩비 1H 급락 Δ≤−0.00003", "1H", "숏 과열 → 역지표 롱 판정", 12 * H),
    ("fund_high", "펀딩비 고수준 ≥+0.00004/h", "1H", "롱 과열 지속 → 역지표 숏 판정", 12 * H),
    ("fund_neg", "펀딩비 마이너스 ≤−0.00002/h", "1H", "숏 과열 지속 → 역지표 롱 판정", 12 * H),
]

WHALE_DEF = ("whale_net", "Hyperliquid 고래 순포지션 급변", "1H",
             "고래 합산 순포지션(롱−숏) 변화 임계 초과 → 순포지션 방향 판정", 12 * H)
WHALE_UNVERIFIED_NOTE = ("Hyperliquid 공개 API는 지갑별 '현재' 포지션(clearinghouseState)만 제공하고 과거 포지션 "
                         "스냅샷 이력이 없어 과거 적중률 계산이 불가능합니다. check.sh가 매시간 스냅샷을 state/ 에 "
                         "누적하므로 이후 실측 적중률을 산출할 수 있습니다.")


def compute_regular_signals(prices):
    data = {c: {} for c in ("BTC", "ETH")}
    for c in ("BTC", "ETH"):
        data[c]["oi1h"] = load_cache(f"okx_oi_1h_{c}.json") or []
        data[c]["oi4h"] = load_cache(f"okx_oi_4h_{c}.json") or []
        data[c]["ls1h"] = load_cache(f"okx_ls_1h_{c}.json") or []
        data[c]["taker1h"] = load_cache(f"okx_taker_1h_{c}.json") or []
        data[c]["funding"] = load_cache(f"hl_funding_{c}.json") or []

    results = []
    for sid, name, tf, rule, cooldown in SIGNAL_DEFS:
        by_coin, excur_by_coin, short_tp_by_coin, spans = {}, {}, {}, []
        for coin in ("BTC", "ETH"):
            events = []
            price = prices[coin]
            if sid == "oi1h_trend":
                rows = sorted(data[coin]["oi1h"], key=lambda r: int(r[0]))
                for i in range(1, len(rows)):
                    ts0, ts1 = int(rows[i - 1][0]), int(rows[i][0])
                    if ts1 - ts0 != H:
                        continue
                    prev_usd, usd = float(rows[i - 1][3]), float(rows[i][3])
                    if prev_usd <= 0:
                        continue
                    if abs(usd / prev_usd - 1) < 0.035:
                        continue
                    d = price_dir_at(price, ts1, H)
                    if not d:
                        continue
                    events.append((ts1, ts1 + H, d))
                spans.append((int(rows[0][0]), int(rows[-1][0])))
            elif sid == "oi4h_trend":
                rows = sorted(data[coin]["oi4h"], key=lambda r: int(r[0]))
                for i in range(1, len(rows)):
                    ts0, ts1 = int(rows[i - 1][0]), int(rows[i][0])
                    if ts1 - ts0 != 4 * H:
                        continue
                    prev_usd, usd = float(rows[i - 1][3]), float(rows[i][3])
                    if prev_usd <= 0:
                        continue
                    if abs(usd / prev_usd - 1) < 0.06:
                        continue
                    d = price_dir_at(price, ts1, 4 * H)
                    if not d:
                        continue
                    events.append((ts1, ts1 + 4 * H, d))
                spans.append((int(rows[0][0]), int(rows[-1][0])))
            elif sid in ("taker_buy", "taker_sell"):
                rows = sorted(data[coin]["taker1h"], key=lambda r: int(r[0]))
                for r in rows:
                    ts = int(r[0])
                    sell, buy = float(r[1]), float(r[2])
                    if sell <= 0:
                        continue
                    ratio = buy / sell
                    if sid == "taker_buy" and ratio >= 1.60:
                        events.append((ts, ts + H, "long"))
                    elif sid == "taker_sell" and ratio <= 0.62:
                        events.append((ts, ts + H, "short"))
                spans.append((int(rows[0][0]), int(rows[-1][0])))
            elif sid in ("ls_surge", "ls_drop"):
                rows = sorted(data[coin]["ls1h"], key=lambda r: int(r[0]))
                for i in range(1, len(rows)):
                    ts0, ts1 = int(rows[i - 1][0]), int(rows[i][0])
                    if ts1 - ts0 != H:
                        continue
                    prev, cur = float(rows[i - 1][1]), float(rows[i][1])
                    if prev <= 0:
                        continue
                    chg = cur / prev - 1
                    if sid == "ls_surge" and chg >= 0.10:
                        events.append((ts1, ts1 + H, "short"))
                    elif sid == "ls_drop" and chg <= -0.10:
                        events.append((ts1, ts1 + H, "long"))
                spans.append((int(rows[0][0]), int(rows[-1][0])))
            else:  # funding (Hyperliquid, hourly)
                rows = sorted(data[coin]["funding"], key=lambda r: int(r["time"]))
                ded = {}
                for r in rows:
                    ded[int(r["time"]) // H * H] = float(r["fundingRate"])
                fs = sorted(ded.items())
                for i in range(1, len(fs)):
                    t0, f0 = fs[i - 1]
                    t1, f1 = fs[i]
                    if t1 - t0 != H:
                        continue
                    delta = f1 - f0
                    confirm = t1 + H
                    if sid == "fund_surge" and delta >= FUND_DELTA:
                        events.append((t1, confirm, "short"))
                    elif sid == "fund_drop" and delta <= -FUND_DELTA:
                        events.append((t1, confirm, "long"))
                    elif sid == "fund_high" and f1 >= FUND_HIGH:
                        events.append((t1, confirm, "short"))
                    elif sid == "fund_neg" and f1 <= FUND_NEG:
                        events.append((t1, confirm, "long"))
                spans.append((fs[0][0], fs[-1][0]))
            kept = cooldown_filter(events, cooldown)
            by_coin[coin] = horizons_stats(kept, price)
            excur_by_coin[coin] = excursion_raw(kept, price)
            short_tp_by_coin[coin] = short_tp_raw(kept, price)
        finalize_coin_block(by_coin, excur_by_coin, short_tp_by_coin, sid)
        p0 = min(s[0] for s in spans)
        p1 = max(s[1] for s in spans)
        results.append({
            "id": sid, "name": name, "tf": tf, "rule": rule, "cooldown_hours": cooldown // H,
            "period": {"from": iso(p0), "to": iso(p1), "days": round((p1 - p0) / D, 1)},
            "coins": by_coin,
        })
    return results


def load_whale_net_events():
    """signal_log.jsonl 의 whale_net 발화 → {'BTC': [(bar_ts, confirm_ts, dir)], 'ETH': [...]}"""
    events = {"BTC": [], "ETH": []}
    total_rows = 0
    if not os.path.exists(SIGNAL_LOG):
        return events, 0
    with open(SIGNAL_LOG, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except Exception:
                continue
            if row.get("signal_id") != "whale_net":
                continue
            coin = str(row.get("coin") or "").upper()
            if coin not in events:
                continue
            try:
                bar_ts = int(row.get("bar_ts_1h"))
            except Exception:
                continue
            direction = "short" if "숏" in str(row.get("direction", "")) else "long"
            events[coin].append((bar_ts, bar_ts + H, direction))
            total_rows += 1
    return events, total_rows


def compute_whale_net(prices, now_ms):
    sid, name, tf, rule, cooldown = WHALE_DEF
    events_by_coin, total_rows = load_whale_net_events()
    by_coin, excur_by_coin, short_tp_by_coin = {}, {}, {}
    kept_by_coin = {}
    for coin in ("BTC", "ETH"):
        kept = cooldown_filter(events_by_coin[coin], cooldown)
        kept_by_coin[coin] = kept
        by_coin[coin] = horizons_stats(kept, prices[coin])
        excur_by_coin[coin] = excursion_raw(kept, prices[coin])
        short_tp_by_coin[coin] = short_tp_raw(kept, prices[coin])
    matured_any = any(by_coin[c][str(h)]["n"] > 0 for c in ("BTC", "ETH") for h in HORIZONS)
    info = {
        "log_rows": total_rows,
        "events_kept": {"BTC": len(kept_by_coin["BTC"]), "ETH": len(kept_by_coin["ETH"])},
        "matured_by_h": {str(h): (by_coin["BTC"][str(h)]["n"] + by_coin["ETH"][str(h)]["n"]) for h in HORIZONS},
    }
    if not matured_any:
        sig = {
            "id": sid, "name": name, "tf": tf, "rule": rule, "cooldown_hours": cooldown // H,
            "period": None, "coins": None, "unverified": True, "note": WHALE_UNVERIFIED_NOTE,
        }
        info["verified"] = False
        info["matured_events"] = 0
        return sig, info

    finalize_coin_block(by_coin, excur_by_coin, short_tp_by_coin, sid)
    bars = [b for c in ("BTC", "ETH") for (b, _c, _d) in events_by_coin[c]]
    p0 = min(bars)
    now_hour = now_ms // H * H
    # 1h 청산이 가장 먼저 만기되므로, 1h 표본 수 = 만기 도달(채점 완료) 이벤트 수
    matured_events = by_coin["ALL"]["1"]["n"]
    note = (f"실측 누적 중(표본 적음·참고용) — backend/data/whale_signal_log.jsonl 에 기록된 고래 순포지션 급변 발화를 "
            f"다음 1H 봉 시가 진입으로 채점. 신호 {info['events_kept']['BTC'] + info['events_kept']['ETH']}건 중 "
            f"만기 도달 {matured_events}건.")
    sig = {
        "id": sid, "name": name, "tf": tf, "rule": rule, "cooldown_hours": cooldown // H,
        "period": {"from": iso(p0), "to": iso(now_hour), "days": round((now_hour - p0) / D, 1)},
        "coins": by_coin,
        "unverified": False,
        "note": note,
    }
    info["verified"] = True
    info["matured_events"] = matured_events
    return sig, info


def build_meta(now_ms, cache_info):
    def _span(name):
        c = cache_info.get(name) or {}
        return c.get("from", "-"), c.get("to", "-"), c.get("rows", 0)

    f, t, n = _span("BTC_oi1h")
    oi1 = f"OKX 제공 약 60일 + 로컬 누적 보관 ({f[:10]} ~ {t[:10]}, {n}개 1H)"
    f, t, n = _span("BTC_oi4h")
    oi4 = f"OKX 제공 약 240일 + 로컬 누적 보관 ({f[:10]} ~ {t[:10]}, {n}개 4H)"
    f, t, n = _span("BTC_ls1h")
    ls = f"OKX 제공 30일 한계 → 로컬 누적 보관으로 연장 ({f[:10]} ~ {t[:10]}, {n}개 1H)"
    f, t, n = _span("BTC_taker1h")
    tk = f"OKX 제공 30일 한계 → 로컬 누적 보관으로 연장 ({f[:10]} ~ {t[:10]}, {n}개 1H)"
    f, t, n = _span("BTC_candles")
    cd = f"{f[:10]} ~ {t[:10]} ({n}봉)"
    f, t, n = _span("BTC_funding")
    fu = f"{f[:10]} ~ {t[:10]} ({n}시간)"
    return {
        "generated_at": datetime.fromtimestamp(now_ms / 1000, tz=timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "horizons_hours": list(HORIZONS),
        "method": {
            "entry": "신호 확정 봉(t) 다음 1H 봉 시가(t+1 open)",
            "exit": "진입 시점으로부터 1h / 4h / 12h / 24h / 48h 뒤 1H 봉 시가",
            "hit": "판정 방향(롱=+1, 숏=−1) 기준 수익률 > 0 인 비율(%)",
            "returns": "판정 방향 기준 평균·중앙값 수익률(%). raw_avg_pct 는 방향 무시 가격 등락률 평균. win_avg_ret_pct 는 적중(판정 방향 수익률>0)한 건만의 산술 평균 수익률(%)",
            "cooldown": "1H 신호 12시간, 4H 신호 24시간 (연속 봉 중복 카운트 방지)",
            "excursion": "MAE/MFE = 진입 봉(t+1) 포함 h개 1H 봉의 high/low 기준. 롱: MAE=(min_low−entry)/entry, MFE=(max_high−entry)/entry. 숏: MAE=(entry−max_high)/entry, MFE=(entry−min_low)/entry. P75/P90은 역행 크기(|MAE|)의 75/90 백분위(선형보간) → 그 폭의 손절선이 75%/90% 거래를 안 털고 버틴다는 뜻. mfe_avg = 기간 중 최대 순행폭(≥0)의 산술 평균. wins_only = 청산 시점 판정방향 수익률>0 인 건만. 1H high/low 기준이라 실시간 틱·슬리피지·펀딩비 미포함.",
            "short_win_avg": "단기 익절 참고(신호×코인별). w3h = 진입 봉(t+1) 포함 3개 1H 봉(t+1~t+3) high/low 창, 3시간 뒤(t+4) 봉 시가 마감. w12h = 포함 12개 1H 봉(t+1~t+12) 창, 12시간 뒤(t+13) 봉 시가 마감(기존 12h 청산과 동일). n_total = 표본 수, n_win = 마감 판정방향 수익률 > 0 인 수익 건 수. win_mfe_avg_pct = 수익 건의 창 내 최대 순행폭(≥0, 고저 기준) 평균(%), win_close_avg_pct = 수익 건의 마감 수익률 평균(%), all_mfe_avg_pct = 전체 건의 창 내 최대 순행폭 평균(%).",
            "thresholds": {"oi1h": "±3.5%", "oi4h": "±6.0%", "taker": "≥1.60 / ≤0.62", "ls": "±10%",
                           "fund_delta": FUND_DELTA, "fund_high": FUND_HIGH, "fund_neg": FUND_NEG},
            "whale_net": "backend/data/whale_signal_log.jsonl 의 whale_net 발화(코인별, 12h 쿨다운)를 같은 규칙으로 채점. 공개 API 에 과거 스냅샷 이력이 없어 2026-12-22 이전은 미검증.",
        },
        "data_availability": {
            "okx_oi_1h": oi1,
            "okx_oi_4h": oi4,
            "okx_long_short_1h": ls,
            "okx_taker_1h": tk,
            "okx_candles_1h": cd,
            "hl_funding_hourly": fu,
            "hl_whale_positions_history": "공개 이력 없음 (현재 스냅샷만 제공) → 2026-12-22부터 backend/data/whale_signal_log.jsonl 실측 누적",
        },
    }


# ───────────────────────────── 저장 ─────────────────────────────
def write_outputs(out_obj):
    sizes = {}
    sizes["hit_rates"] = atomic_write_json(OUT_HIT_RATES, out_obj, indent=1)
    return sizes


# ───────────────────────────── 요약·알림 ─────────────────────────────
def signal_table(out_obj):
    snap = {}
    for s in out_obj["signals"]:
        if s.get("unverified") or not s.get("coins"):
            snap[s["id"]] = {"verified": False}
            continue
        snap[s["id"]] = {"verified": True}
        for h in HORIZONS:
            c = s["coins"]["ALL"][str(h)]
            snap[s["id"]][str(h)] = {"n": c["n"], "hit_pct": c["hit_pct"]}
    return snap


def signals_hash(out_obj):
    payload = json.dumps(out_obj["signals"], ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def load_state():
    if os.path.exists(STATE_PATH):
        try:
            with open(STATE_PATH, encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return {}


def save_state(st):
    atomic_write_json(STATE_PATH, st, indent=1)


def compute_alerts(prev, cur, whale_info, st):
    alerts = []
    milestones = set(st.get("milestones_notified") or [])
    prev_verified = bool((prev.get("whale_net") or {}).get("verified"))
    cur_verified = bool(whale_info.get("verified"))
    matured = whale_info.get("matured_events", 0)
    if cur_verified and not prev_verified and "first" not in milestones:
        alerts.append(f"whale_net 실측 표본이 처음 생겼습니다 (만기 도달 {matured}건, 참고용).")
        milestones.add("first")
    if cur_verified:
        for ms in WHALE_MILESTONES:
            if matured >= ms and str(ms) not in milestones:
                alerts.append(f"whale_net 실측 표본이 {ms}건에 도달했습니다 (현재 {matured}건).")
                milestones.add(str(ms))
    # 주요 신호 ALL 24h 적중률 직전 대비 ±10%p 이상 변화
    for sid, cur_s in cur.items():
        p = (prev.get(sid) or {})
        if not cur_s.get("verified") or not p.get("verified"):
            continue
        c24, p24 = cur_s.get("24"), p.get("24")
        if not c24 or not p24 or (c24.get("n") or 0) < HIT_JUMP_MIN_N or (p24.get("n") or 0) < HIT_JUMP_MIN_N:
            continue
        if c24.get("hit_pct") is None or p24.get("hit_pct") is None:
            continue
        d = c24["hit_pct"] - p24["hit_pct"]
        if abs(d) >= HIT_JUMP_ALERT_PP:
            alerts.append(f"{sid} 24h 적중률 {p24['hit_pct']}% (N={p24['n']}) → {c24['hit_pct']}% (N={c24['n']}) "
                          f"({d:+.1f}%p)")
    return alerts, sorted(milestones)


def print_report(prev, out_obj, whale_info, alerts, sizes, changed):
    print(f"generated_at: {out_obj['meta']['generated_at']}   (changed={changed})")
    print(f"{'id':12s} | {'1h prev':>14s} {'1h new':>14s} | {'24h prev':>14s} {'24h new':>14s}")
    for s in out_obj["signals"]:
        sid = s["id"]
        p = prev.get(sid) or {}
        if s.get("unverified") or not s.get("coins"):
            print(f"{sid:12s} | 미검증 유지 (verified={whale_info.get('verified')}, matured={whale_info.get('matured_events')})")
            continue
        c = s["coins"]["ALL"]

        def fmt(d, h):
            x = d.get(str(h))
            if not x or not x.get("n"):
                return "—"
            return f"{x['hit_pct']}% (N={x['n']})"
        print(f"{sid:12s} | {fmt(p,1):>14s} {fmt(c,1):>14s} | {fmt(p,24):>14s} {fmt(c,24):>14s}")
    print(f"whale_net: signal_log rows={whale_info.get('log_rows')} events(BTC/ETH)={whale_info.get('events_kept')} "
          f"matured_by_h={whale_info.get('matured_by_h')} verified={whale_info.get('verified')} "
          f"matured_events={whale_info.get('matured_events')}")
    if sizes:
        print(f"saved: {json.dumps(sizes, ensure_ascii=False)}")
    print(f"alerts: {json.dumps(alerts, ensure_ascii=False)}")


# ───────────────────────────── main ─────────────────────────────
def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--offline", action="store_true", help="API 수집을 건너뛰고 캐시만으로 재계산(검증용)")
    ap.add_argument("--dry-run", action="store_true", help="파일을 쓰지 않고 결과만 출력")
    ap.add_argument("--no-seed", action="store_true", help="씨앗 복사 생략(검증용)")
    args = ap.parse_args(argv)

    st = load_state()
    try:
        now_ms = int(time.time() * 1000)
        end_excl = now_ms // H * H
        if args.offline:
            if not args.no_seed:
                seed_cache()
            cache_info, errors = {}, []
        else:
            cache_info, errors = collect(end_excl)
        if errors:
            raise RuntimeError("데이터 수집 실패: " + " ; ".join(errors))

        prices = {c: build_price_map(c) for c in ("BTC", "ETH")}
        if not prices["BTC"] or not prices["ETH"]:
            raise RuntimeError("1H 캔들 캐시가 비어 있습니다")

        signals = compute_regular_signals(prices)
        whale_sig, whale_info = compute_whale_net(prices, now_ms)
        signals.append(whale_sig)
        out_obj = {"meta": build_meta(now_ms, cache_info), "signals": signals}

        prev = st.get("prev_signals") or {}
        cur = signal_table(out_obj)
        if not args.offline:
            alerts, milestones = compute_alerts(prev, cur, whale_info, st)
        else:
            alerts, milestones = [], sorted(set(st.get("milestones_notified") or []))
        new_hash = signals_hash(out_obj)
        changed = (st.get("content_hash") != new_hash)

        sizes = {}
        if not args.dry_run:
            sizes = write_outputs(out_obj)
            st.update({
                "updated_at": out_obj["meta"]["generated_at"],
                "last_success_at": out_obj["meta"]["generated_at"],
                "consecutive_failures": 0,
                "last_error": None,
                "prev_signals": cur,
                "whale": {"verified": bool(whale_info.get("verified")),
                          "matured_events": whale_info.get("matured_events", 0),
                          "log_rows": whale_info.get("log_rows", 0)},
                "milestones_notified": milestones,
                "content_hash": new_hash,
                "last_alerts": alerts,
                "cache_info": cache_info,
            })
            save_state(st)

        print_report(prev, out_obj, whale_info, alerts, sizes, changed)
        summary = {
            "generated_at": out_obj["meta"]["generated_at"],
            "changed": changed,
            "content_hash": new_hash,
            "signals": {s["id"]: (None if s.get("unverified") or not s.get("coins") else {
                h: {"n": s["coins"]["ALL"][str(h)]["n"], "hit_pct": s["coins"]["ALL"][str(h)]["hit_pct"]}
                for h in HORIZONS}) for s in out_obj["signals"]},
            "whale_net": whale_info,
            "alerts": alerts,
            "saved_bytes": sizes,
            "dry_run": bool(args.dry_run),
        }
        print("SUMMARY_JSON: " + json.dumps(summary, ensure_ascii=False))
        return 0
    except Exception as e:  # noqa: BLE001
        fails = int(st.get("consecutive_failures") or 0) + 1
        st.update({
            "updated_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
            "consecutive_failures": fails,
            "last_error": str(e),
        })
        if not args.dry_run:
            try:
                save_state(st)
            except Exception:
                pass
        print(f"ERROR: {e}", file=sys.stderr)
        alerts = [f"고래 레이더 적중률 갱신 실패(연속 {fails}회): {e}"]
        print("SUMMARY_JSON: " + json.dumps({
            "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
            "error": str(e), "consecutive_failures": fails, "alerts": alerts,
        }, ensure_ascii=False))
        return 1


if __name__ == "__main__":
    sys.exit(main())
