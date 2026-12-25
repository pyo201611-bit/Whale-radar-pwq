"""🐋 고래 포지션 레이더 — 공개 데이터 수집·지표 계산 (표준 라이브러리만 사용).

사용하는 공개 API (키·로그인 불필요):
  1) Hyperliquid
     - POST https://api.hyperliquid.xyz/info {"type":"metaAndAssetCtxs"}        BTC·ETH 마크가·펀딩비·OI
     - POST https://api.hyperliquid.xyz/info {"type":"clearinghouseState","user":..}  고래 실제 포지션
     - POST https://api.hyperliquid.xyz/info {"type":"userFills","user":..,"aggregateByTime":true}  고래 체결 시각(최근 변경·스타일 분류)
       ※ 429 레이트리밋 방지: 파일 캐시(TTL)·요청 간격·쿨다운, 실패 시 오래된 캐시 폴백
     - GET  https://stats-data.hyperliquid.xyz/Mainnet/leaderboard               (~39MB, 1시간 파일 캐시)
  2) OKX 공개 통계(rubik)
     - long-short-account-ratio (1H), taker-volume (1H), open-interest-history (1H·4H), market/candles (1H)
       ※ OKX rubik 은 4H 기간을 지원하지 않아 4H 롱/숏·테이커는 1H 완료봉 4개를 묶어 자체 집계한다.
          OI 4H 는 OKX 원지표를 그대로 쓴다.

판단 점수는 5개 신호(고래 순포지션·테이커 수급·계정 과열·펀딩비·OI·가격 추세)의 가중합이며,
화면에는 여기에 과거 적중률(backend/data/hit_rates.json)을 곱해 '과거 정확도 %'를 함께 보여 준다.
모든 값은 참고용이며 투자 권유가 아니다.
"""
from __future__ import annotations

import json
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
DATA_DIR = Path(os.environ.get("DATA_DIR") or (HERE / "data"))
CACHE_DIR = DATA_DIR / "cache"

HOUR_MS = 3600 * 1000
UA = "Mozilla/5.0 (WhaleRadarPWA/1.0; +https://github.com/)"
COINS = ("BTC", "ETH")
WEIGHTS = {"whale": 0.30, "taker": 0.20, "ls": 0.20, "funding": 0.15, "oi": 0.15}

WHALE_LIMIT = int(os.environ.get("WHALE_LIMIT", "15"))
CANDIDATES_PER_LABEL = int(os.environ.get("CANDIDATES_PER_LABEL", "30"))
LEADERBOARD_TTL = int(os.environ.get("LEADERBOARD_TTL_SEC", "3600"))
MIN_POSITION_USD = 100_000.0
DISCLAIMER = "공개 온체인·거래소 데이터 기반 참고 지표이며 투자 권유가 아닙니다."

# 고래 체결(userFills) 캐시·레이트리밋 보호
WHALE_FILLS_TTL = int(os.environ.get("WHALE_FILLS_TTL_SEC", "300"))                     # 성공 캐시 유효 시간(초)
WHALE_FILLS_STALE_MAX = int(os.environ.get("WHALE_FILLS_STALE_MAX_SEC", str(6 * 3600)))  # 실패 시 허용하는 오래된 캐시(초)
WHALE_FILLS_MIN_GAP = float(os.environ.get("WHALE_FILLS_MIN_GAP_SEC", "0.15"))           # 요청 시작 간 최소 간격(초)
WHALE_FILLS_COOLDOWN = int(os.environ.get("WHALE_FILLS_COOLDOWN_SEC", "60"))            # 429·과부하 시 전체 휴지(초)
WHALE_FILLS_WORKERS = int(os.environ.get("WHALE_FILLS_WORKERS", "3"))
WHALE_STATE_TTL = int(os.environ.get("WHALE_STATE_TTL_SEC", str(3 * 3600)))              # 직전 스냅샷 비교 기준 유효 시간(초)

_REFRESH_LOCK = threading.Lock()
_LEADERBOARD_LOCK = threading.Lock()
_FILLS_LOCK = threading.Lock()
_FILLS_GATE = {"next_ok": 0.0, "cooldown_until": 0.0}


# ─────────────────────────────── 공용 도우미 ───────────────────────────────
def now_ms() -> int:
    return int(time.time() * 1000)


def iso_utc(epoch_sec: float | None = None) -> str:
    d = datetime.fromtimestamp(epoch_sec if epoch_sec is not None else time.time(), tz=timezone.utc)
    return d.strftime("%Y-%m-%dT%H:%M:%SZ")


def fnum(x, default: float = 0.0) -> float:
    try:
        v = float(x)
        return v if v == v and v not in (float("inf"), float("-inf")) else default
    except (TypeError, ValueError):
        return default


def clamp(v: float, lo: float = -1.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, v))


def r2(v: float | None, nd: int = 2):
    if v is None:
        return None
    try:
        return round(float(v), nd)
    except (TypeError, ValueError):
        return None


def http_json(url: str, payload: dict | None = None, timeout: float = 8.0):
    data = None
    headers = {"User-Agent": UA, "Accept": "application/json"}
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method="POST" if data else "GET")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def hl_info(payload: dict, timeout: float = 8.0):
    return http_json("https://api.hyperliquid.xyz/info", payload, timeout=timeout)


def okx_get(path: str, params: dict, timeout: float = 8.0):
    qs = urllib.parse.urlencode({k: v for k, v in params.items() if v is not None})
    d = http_json(f"https://www.okx.com{path}?{qs}", None, timeout=timeout)
    if str(d.get("code")) != "0":
        raise RuntimeError(f"okx code={d.get('code')} msg={d.get('msg')}")
    return d.get("data") or []


def _read_json(path: Path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def _write_json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, path)


# ─────────────────────────────── Hyperliquid ───────────────────────────────
def fetch_hl_ctx() -> dict:
    d = hl_info({"type": "metaAndAssetCtxs"})
    universe = d[0]["universe"]
    ctxs = d[1]
    out: dict[str, dict] = {}
    for i, u in enumerate(universe):
        name = u.get("name")
        if name not in COINS:
            continue
        c = ctxs[i] or {}
        mark = fnum(c.get("markPx"))
        prev_day = fnum(c.get("prevDayPx"))
        oi = fnum(c.get("openInterest"))
        funding = fnum(c.get("funding"))
        out[name] = {
            "mark": r2(mark, 4),
            "prev_day": r2(prev_day, 4),
            "change_24h_pct": r2((mark / prev_day - 1) * 100, 2) if prev_day else None,
            "oracle": r2(fnum(c.get("oraclePx")), 4),
            "funding_1h": funding,
            "funding_1h_pct": round(funding * 100, 6),
            "funding_8h_pct": round(funding * 8 * 100, 5),
            "oi_coin": round(oi, 2),
            "oi_usd": round(oi * mark, 0),
            "day_ntl_vlm": round(fnum(c.get("dayNtlVlm")), 0),
            "premium": fnum(c.get("premium")),
        }
    missing = [c for c in COINS if c not in out]
    if missing:
        raise RuntimeError(f"Hyperliquid ctx missing {','.join(missing)}")
    return out


def _window_perf(row: dict, key: str) -> float:
    for w in row.get("windowPerformances") or []:
        try:
            if w and w[0] == key:
                return fnum((w[1] or {}).get("pnl"))
        except Exception:
            continue
    return 0.0


def _window_vlm(row: dict, key: str) -> float:
    for w in row.get("windowPerformances") or []:
        try:
            if w and w[0] == key:
                return fnum((w[1] or {}).get("vlm"))
        except Exception:
            continue
    return 0.0


def get_leaderboard_candidates(force: bool = False):
    """리더보드(약 39MB)는 1시간 파일 캐시. 반환: (candidates, updated_epoch, fetched_now)."""
    cache_path = CACHE_DIR / "leaderboard_candidates.json"
    cached = _read_json(cache_path) or {}
    updated = cached.get("fetched_at") or 0
    cands = cached.get("candidates") or []
    if cands and not force and (time.time() - updated) < LEADERBOARD_TTL:
        return cands, updated, False

    with _LEADERBOARD_LOCK:
        cached = _read_json(cache_path) or {}
        cands = cached.get("candidates") or []
        updated = cached.get("fetched_at") or 0
        if cands and not force and (time.time() - updated) < LEADERBOARD_TTL:
            return cands, updated, False
        try:
            raw = http_json("https://stats-data.hyperliquid.xyz/Mainnet/leaderboard", None, timeout=20.0)
            rows = raw.get("leaderboardRows") if isinstance(raw, dict) else None
            if not isinstance(rows, list) or not rows:
                raise RuntimeError("leaderboard empty")
            picked: dict[str, dict] = {}

            def collect(label: str, keyfn, n: int = CANDIDATES_PER_LABEL):
                for r in sorted(rows, key=keyfn, reverse=True)[:n]:
                    a = (r.get("ethAddress") or "").lower()
                    if not a:
                        continue
                    if a not in picked:
                        picked[a] = {
                            "addr": a,
                            "av": round(fnum(r.get("accountValue")), 0),
                            "month_pnl": round(_window_perf(r, "month"), 0),
                            "week_pnl": round(_window_perf(r, "week"), 0),
                            "day_pnl": round(_window_perf(r, "day"), 0),
                            "day_vlm": round(_window_vlm(r, "day"), 0),
                            "tags": [],
                        }
                    if label not in picked[a]["tags"]:
                        picked[a]["tags"].append(label)

            collect("month_pnl", lambda r: _window_perf(r, "month"))
            collect("week_pnl", lambda r: _window_perf(r, "week"))
            collect("day_vlm", lambda r: _window_vlm(r, "day"))
            collect("account_value", lambda r: fnum(r.get("accountValue")))
            out = sorted(picked.values(), key=lambda x: -x["av"])
            _write_json(cache_path, {"fetched_at": time.time(), "rows": len(rows), "candidates": out})
            return out, time.time(), True
        except Exception:
            if cands:
                return cands, updated, False
            raise


def _short_addr(a: str) -> str:
    return f"{a[:6]}…{a[-4:]}" if len(a) > 12 else a


def _fetch_state(addr: str):
    try:
        return addr, hl_info({"type": "clearinghouseState", "user": addr}, timeout=7.0)
    except Exception:
        return addr, None


# ───────────── 고래 체결 시각(userFills)·스타일 분류 ─────────────
def _compact_fills(res) -> list[dict]:
    """userFills 응답에서 시각·방향 분류에 쓰는 필드만 남겨 캐시를 작게 유지한다."""
    out: list[dict] = []
    if not isinstance(res, list):
        return out
    for f in res:
        if not isinstance(f, dict):
            continue
        out.append({
            "coin": f.get("coin"),
            "time": f.get("time"),
            "dir": f.get("dir"),
            "startPosition": f.get("startPosition"),
        })
    return out


def _fills_gate() -> tuple[bool, str | None]:
    """userFills 요청 간격·쿨다운을 지키는 전역 게이트. (허용 여부, 사유)"""
    with _FILLS_LOCK:
        now = time.time()
        if now < _FILLS_GATE["cooldown_until"]:
            return False, "cooldown"
        wait = _FILLS_GATE["next_ok"] - now
        if wait > 0:
            time.sleep(min(wait, max(WHALE_FILLS_MIN_GAP, 0.01)))
        _FILLS_GATE["next_ok"] = time.time() + max(0.0, WHALE_FILLS_MIN_GAP)
    return True, None


def _trip_fills_cooldown(sec: float | None = None) -> None:
    with _FILLS_LOCK:
        _FILLS_GATE["cooldown_until"] = max(_FILLS_GATE["cooldown_until"], time.time() + (sec or WHALE_FILLS_COOLDOWN))


def _fetch_fills(addr: str):
    """Hyperliquid userFills(최근 2,000건, 시간 집계). 반환 (addr, fills|None, status)."""
    allowed, why = _fills_gate()
    if not allowed:
        return addr, None, why
    try:
        res = hl_info({"type": "userFills", "user": addr, "aggregateByTime": True}, timeout=6.0)
        if not isinstance(res, list):
            return addr, None, "error"
        return addr, _compact_fills(res), "ok"
    except urllib.error.HTTPError as e:
        if e.code == 429:
            ra = None
            try:
                ra = float(e.headers.get("Retry-After")) if e.headers else None
            except Exception:
                ra = None
            _trip_fills_cooldown(min(max(ra or WHALE_FILLS_COOLDOWN, 5.0), 600.0))
            return addr, None, "429"
        if e.code in (502, 503, 504):
            _trip_fills_cooldown(min(15.0, float(WHALE_FILLS_COOLDOWN or 15)))
        return addr, None, "error"
    except Exception:
        return addr, None, "error"


def _fills_cache_path() -> Path:
    return CACHE_DIR / "whale_fills.json"


def _load_fills_cache() -> dict:
    obj = _read_json(_fills_cache_path())
    return obj if isinstance(obj, dict) else {}


def _save_fills_cache(cache: dict, keep_addrs: set[str]) -> None:
    now = time.time()
    out = {}
    for a, rec in (cache or {}).items():
        if not isinstance(rec, dict) or not isinstance(rec.get("fills"), list):
            continue
        age = now - fnum(rec.get("fetched_at"))
        if a in keep_addrs or age <= 24 * 3600:
            out[a] = rec
    try:
        _write_json(_fills_cache_path(), out)
    except Exception:
        pass


def _classify_fill_action(fill: dict, pos_side: str) -> str:
    d = str(fill.get("dir") or "")
    start_pos = fnum(fill.get("startPosition"), 0.0)
    if "Open" in d:
        if abs(start_pos) < 1e-9:
            return "new"
        if (pos_side == "long" and start_pos < -1e-9) or (pos_side == "short" and start_pos > 1e-9):
            return "flip"
        return "add"
    if "Close" in d:
        return "trim"
    return "chg"


def _classify_style(day_vlm: float, total_ntl: float, fl: list | None, now_sec: int) -> tuple[str, str, str]:
    """24h 회전율(거래량/총 포지션) + userFills 기간·공백으로 초단타/단타/스윙/장기보유를 분류.
    반환: (style_code, style_label, reason_short)
    """
    turn = day_vlm / total_ntl if total_ntl > 0 else 0.0
    span_d = None
    idle_h = None
    n_fills = len(fl) if fl else 0
    if fl:
        ts = [int(f.get("time") or 0) for f in fl if f.get("time")]
        if ts:
            idle_h = max(0.0, (now_sec - max(ts) / 1000.0) / 3600.0)
            if len(ts) >= 2:
                span_d = max(0.0, (max(ts) - min(ts)) / 86400000.0)

    if turn >= 2.0 or (n_fills >= 1500 and span_d is not None and span_d < 0.25 and idle_h is not None and idle_h < 2.0):
        code, label = "scalp", "초단타"
    elif turn >= 0.4 or (span_d is not None and span_d < 2.0 and idle_h is not None and idle_h < 24.0):
        code, label = "day", "단타"
    elif turn >= 0.05 or (idle_h is not None and idle_h < 168.0 and (span_d is None or span_d < 30.0)):
        code, label = "swing", "스윙"
    else:
        code, label = "hold", "장기보유"

    parts = []
    if day_vlm > 0 and total_ntl > 0:
        parts.append(f"일 회전 {turn:.2f}배" if turn < 10 else f"일 회전 {turn:.0f}배")
    elif day_vlm == 0 and total_ntl > 0:
        parts.append("24h 거래 없음")
    if idle_h is not None:
        if idle_h < 1:
            parts.append("방금 활동")
        elif idle_h < 24:
            parts.append(f"{int(idle_h)}h 전 활동")
        else:
            parts.append(f"{int(idle_h // 24)}일 전 활동")
    return code, label, " · ".join(parts)


def _enrich_whale_timestamps(whales: list[dict], day_vlm_map: dict[str, float] | None = None) -> dict:
    """상위 고래의 userFills(실제 체결 시각) + 직전 스냅샷 비교(보조)로 포지션 생성·변경 시각과 스타일을 붙인다.
    userFills 는 파일 캐시(TTL) + 요청 간격 + 429 쿨다운으로 보호하고, 실패하면 오래된 캐시로 폴백한다.
    """
    stats = {"fills_ok": 0, "fills_cached": 0, "fills_stale": 0, "fills_failed": 0}
    if not whales:
        return stats
    now_sec = int(time.time())
    addrs = [w["addr"] for w in whales]
    cache = _load_fills_cache()
    fills_map: dict[str, list | None] = {}
    need: list[str] = []
    for a in addrs:
        rec = cache.get(a)
        if isinstance(rec, dict) and isinstance(rec.get("fills"), list):
            age = time.time() - fnum(rec.get("fetched_at"))
            if 0 <= age <= WHALE_FILLS_TTL:
                fills_map[a] = rec["fills"]
                stats["fills_cached"] += 1
                continue
        need.append(a)

    fetched_any = False
    if need:
        with ThreadPoolExecutor(max_workers=max(1, min(WHALE_FILLS_WORKERS, len(need)))) as ex:
            futs = [ex.submit(_fetch_fills, a) for a in need]
            for fut in as_completed(futs):
                addr, fl, status = fut.result()
                rec = cache.get(addr) if isinstance(cache.get(addr), dict) else None
                rec_age = (time.time() - fnum(rec.get("fetched_at"))) if rec else 1e18
                if status == "ok" and fl is not None:
                    cache[addr] = {"fetched_at": time.time(), "fills": fl}
                    fills_map[addr] = fl
                    stats["fills_ok"] += 1
                    fetched_any = True
                elif rec and isinstance(rec.get("fills"), list) and rec_age <= WHALE_FILLS_STALE_MAX:
                    # 429·일시 오류 → 오래된 캐시라도 사용(우아한 폴백)
                    fills_map[addr] = rec["fills"]
                    stats["fills_stale"] += 1
                else:
                    fills_map[addr] = None
                    stats["fills_failed"] += 1
    if fetched_any:
        _save_fills_cache(cache, set(addrs))

    state_path = CACHE_DIR / "whale_pos_state.json"
    prev_obj = _read_json(state_path)
    prev_state = (prev_obj or {}).get("positions") if isinstance(prev_obj, dict) else None
    prev_saved = fnum((prev_obj or {}).get("saved_at")) if isinstance(prev_obj, dict) else 0.0
    fresh_baseline = bool(prev_state) and (time.time() - prev_saved) <= WHALE_STATE_TTL
    had_baseline = isinstance(prev_state, dict) and len(prev_state) > 0
    if not isinstance(prev_state, dict):
        prev_state = {}
    next_state: dict[str, dict] = {}

    for w in whales:
        addr = w["addr"]
        fl = fills_map.get(addr)
        by_coin: dict[str, list] = {}
        if fl:
            for f in fl:
                c = f.get("coin")
                if c:
                    by_coin.setdefault(c, []).append(f)
            for c in by_coin:
                by_coin[c].sort(key=lambda x: int(x.get("time") or 0), reverse=True)

        whale_last_ct = None
        for p in w["positions"]:
            coin = p["coin"]
            side = p["side"]
            size = p["size"]
            key = f"{addr}:{coin}"
            prev = prev_state.get(key)

            ct = None
            ca = None
            cs = None  # "f"=실제 체결, "s"=스냅샷 관측
            ot = None  # 실제 신규 진입 시각(fills 범위 내 존재 시)

            coin_fills = by_coin.get(coin) or []
            if coin_fills:
                latest = coin_fills[0]
                t_ms = int(latest.get("time") or 0)
                if t_ms > 0:
                    ct = int(t_ms // 1000)
                    ca = _classify_fill_action(latest, side)
                    cs = "f"
                for f in coin_fills:
                    if _classify_fill_action(f, side) == "new":
                        ot_ms = int(f.get("time") or 0)
                        if ot_ms > 0:
                            ot = int(ot_ms // 1000)
                            break

            # userFills(최근 2,000건)에 해당 코인이 없으면 스냅샷 변화 시각으로 보조(기준이 최신일 때만)
            if ct is None:
                if prev and isinstance(prev, dict):
                    p_side = prev.get("side")
                    p_size = fnum(prev.get("size"), 0.0)
                    if p_side != side:
                        if fresh_baseline:
                            ct, ca, cs = now_sec, "flip", "s"
                    elif p_size > 0 and abs(size - p_size) / p_size >= 0.01:
                        if fresh_baseline:
                            ct, ca, cs = now_sec, ("add" if size > p_size else "trim"), "s"
                    else:
                        ct = prev.get("ct")
                        ca = prev.get("ca")
                        cs = prev.get("cs")
                        ot = prev.get("ot")
                elif had_baseline and fresh_baseline:
                    ct, ca, cs = now_sec, "new", "s"

            if ct is not None:
                p["ct"] = int(ct)
                p["ca"] = ca or "chg"
                p["cs"] = cs or "s"
                if ot is not None and ot != ct:
                    p["ot"] = int(ot)
                if whale_last_ct is None or ct > whale_last_ct:
                    whale_last_ct = int(ct)

            next_state[key] = {
                "side": side,
                "size": size,
                "ct": p.get("ct"),
                "ca": p.get("ca"),
                "cs": p.get("cs"),
                "ot": p.get("ot"),
            }

        if whale_last_ct is not None:
            w["last_ct"] = whale_last_ct

        dvlm = fnum((day_vlm_map or {}).get(addr), 0.0)
        sc, sl, sr = _classify_style(dvlm, w["total_ntl"], fl, now_sec)
        w["style"] = sc
        w["style_label"] = sl
        if sr:
            w["style_note"] = sr

    try:
        _write_json(state_path, {"saved_at": time.time(), "positions": next_state})
    except Exception:
        pass
    return stats


def build_whales(candidates: list[dict], ctx: dict) -> dict:
    marks = {c: (ctx.get(c) or {}).get("mark") for c in COINS}
    states = {}
    if candidates:
        with ThreadPoolExecutor(max_workers=12) as ex:
            futs = [ex.submit(_fetch_state, c["addr"]) for c in candidates]
            for fut in as_completed(futs):
                addr, st = fut.result()
                if st:
                    states[addr] = st

    whales = []
    for c in candidates:
        st = states.get(c["addr"])
        if not st:
            continue
        positions = []
        for ap in st.get("assetPositions") or []:
            pos = (ap or {}).get("position") or {}
            ntl = abs(fnum(pos.get("positionValue")))
            szi = fnum(pos.get("szi"))
            if ntl <= 0 or szi == 0:
                continue
            lev = pos.get("leverage") or {}
            positions.append({
                "coin": pos.get("coin") or "?",
                "side": "long" if szi > 0 else "short",
                "size": round(abs(szi), 6),
                "notional": round(ntl, 0),
                "entry": fnum(pos.get("entryPx")),
                "liq": round(fnum(pos.get("liquidationPx")), 4) if pos.get("liquidationPx") is not None else None,
                "lev": int(fnum(lev.get("value"), 0)) or None,
                "lev_type": lev.get("type") or None,
                "upnl": round(fnum(pos.get("unrealizedPnl")), 2),
                "roe_pct": round(fnum(pos.get("returnOnEquity")) * 100, 2),
            })
        if not positions:
            continue
        total = sum(p["notional"] for p in positions)
        if total < MIN_POSITION_USD:
            continue
        long_u = sum(p["notional"] for p in positions if p["side"] == "long")
        short_u = sum(p["notional"] for p in positions if p["side"] == "short")
        focus = [p for p in positions if p["coin"] in COINS]
        rest = sorted([p for p in positions if p["coin"] not in COINS], key=lambda p: -p["notional"])[:8]
        shown = sorted(focus + rest, key=lambda p: -p["notional"])
        whales.append({
            "addr": c["addr"],
            "short": _short_addr(c["addr"]),
            "account_value": round(fnum((st.get("marginSummary") or {}).get("accountValue")), 0),
            "total_ntl": round(total, 0),
            "long_ntl": round(long_u, 0),
            "short_ntl": round(short_u, 0),
            "net": round(long_u - short_u, 0),
            "upnl": round(sum(p["upnl"] for p in positions), 2),
            "n_positions": len(positions),
            "tags": c.get("tags") or [],
            "positions": shown,
        })
    whales.sort(key=lambda w: -w["total_ntl"])
    whales = whales[:WHALE_LIMIT]
    day_vlm_map = {c["addr"]: fnum(c.get("day_vlm"), 0.0) for c in candidates}
    enrich_stats: dict = {}
    try:
        enrich_stats = _enrich_whale_timestamps(whales, day_vlm_map)
    except Exception:
        enrich_stats = {}

    def agg_for(coin: str | None) -> dict:
        long_u = short_u = long_sz = short_sz = long_e = short_e = 0.0
        long_n = short_n = 0
        for w in whales:
            for p in w["positions"]:
                if coin and p["coin"] != coin:
                    continue
                if p["side"] == "long":
                    long_u += p["notional"]
                    long_sz += p["size"]
                    long_e += p["notional"] * p["entry"]
                    long_n += 1
                else:
                    short_u += p["notional"]
                    short_sz += p["size"]
                    short_e += p["notional"] * p["entry"]
                    short_n += 1
        tot = long_u + short_u
        return {
            "long_usd": round(long_u, 0),
            "short_usd": round(short_u, 0),
            "net_usd": round(long_u - short_u, 0),
            "total_usd": round(tot, 0),
            "long_size": round(long_sz, 4),
            "short_size": round(short_sz, 4),
            "long_entry": round(long_e / long_u, 2) if long_u else None,
            "short_entry": round(short_e / short_u, 2) if short_u else None,
            "long_n": long_n,
            "short_n": short_n,
            "long_share": round(long_u / tot, 4) if tot else None,
            "net_ratio": round((long_u - short_u) / tot, 4) if tot else None,
            "mark": marks.get(coin) if coin else None,
        }

    return {"count": len(whales), "list": whales, "agg": {"all": agg_for(None), "BTC": agg_for("BTC"), "ETH": agg_for("ETH")}, "meta": enrich_stats}


# ─────────────────────────────── OKX ───────────────────────────────
def _completed(rows, dur_ms: int, now: int):
    """진행 중인 봉을 제외한 완료봉만 시간순(오래된 순)으로 반환. (OKX 응답은 최신순)"""
    out = []
    for r in rows or []:
        try:
            ts = int(r[0])
        except Exception:
            continue
        if ts + dur_ms <= now:
            out.append(r)
    out.sort(key=lambda r: int(r[0]))
    return out


def _bucket_4h(rows, now: int):
    """1H 완료봉을 4시간 버킷(ts 기준 내림차순 정렬 후 그룹)으로 묶는다. 오래된 순."""
    comp = _completed(rows, HOUR_MS, now)
    buckets: dict[int, list] = {}
    for r in comp:
        ts = int(r[0])
        b = (ts // (4 * HOUR_MS)) * (4 * HOUR_MS)
        buckets.setdefault(b, []).append(r)
    out = []
    for b in sorted(buckets):
        items = sorted(buckets[b], key=lambda r: int(r[0]))
        if len(items) == 4:  # 완성된 4시간 버킷만 사용
            out.append((b, items))
    return out


def fetch_okx_coin(coin: str, now: int) -> dict:
    inst = f"{coin}-USDT-SWAP"
    tasks = {
        "ls": ("/api/v5/rubik/stat/contracts/long-short-account-ratio", {"ccy": coin, "period": "1H"}),
        "taker": ("/api/v5/rubik/stat/taker-volume", {"ccy": coin, "instType": "CONTRACTS", "period": "1H", "limit": "100"}),
        "oi1h": ("/api/v5/rubik/stat/contracts/open-interest-history", {"instId": inst, "period": "1H", "limit": "100"}),
        "oi4h": ("/api/v5/rubik/stat/contracts/open-interest-history", {"instId": inst, "period": "4H", "limit": "100"}),
        "candles": ("/api/v5/market/candles", {"instId": inst, "bar": "1H", "limit": "3"}),
        "candles4": ("/api/v5/market/candles", {"instId": inst, "bar": "4H", "limit": "3"}),
    }
    raw, errors = {}, []
    with ThreadPoolExecutor(max_workers=6) as ex:
        futs = {ex.submit(okx_get, path, params): key for key, (path, params) in tasks.items()}
        for fut in as_completed(futs):
            key = futs[fut]
            try:
                raw[key] = fut.result()
            except Exception as e:  # noqa: BLE001
                errors.append(f"{coin}.{key}: {type(e).__name__}")

    out: dict = {"errors": errors}

    # 1H 롱/숏 계정 비율
    ls_all = [(int(r[0]), fnum(r[1])) for r in _completed(raw.get("ls") or [], HOUR_MS, now)]
    if ls_all:
        vals = [v for _, v in ls_all]
        avg30 = sum(vals) / len(vals)
        latest = ls_all[-1][1]
        prev = ls_all[-2][1] if len(ls_all) > 1 else latest
        out["ls"] = {"1H": {
            "latest": round(latest, 3), "prev": round(prev, 3),
            "change_pct": r2((latest / prev - 1) * 100, 2) if prev else None,
            "avg30d": round(avg30, 3),
            "series": [[ts, round(v, 3)] for ts, v in ls_all[-24:]],
            "ts": ls_all[-1][0],
        }}
    b4 = _bucket_4h(raw.get("ls") or [], now)
    if b4 and ls_all:
        seq = [(b, sum(fnum(it[i][1]) for i in range(4)) / 4.0) for b, it in b4]
        latest, prev = seq[-1][1], seq[-2][1] if len(seq) > 1 else seq[-1][1]
        out.setdefault("ls", {})["4H"] = {
            "latest": round(latest, 3), "prev": round(prev, 3),
            "change_pct": r2((latest / prev - 1) * 100, 2) if prev else None,
            "avg30d": round(avg30, 3),
            "series": [[b, round(v, 3)] for b, v in seq[-24:]],
            "ts": seq[-1][0], "derived": True,
        }

    # 1H 테이커 매수/매도 (OKX 행: [ts, sellVol, buyVol])
    tk_all = []
    for r in _completed(raw.get("taker") or [], HOUR_MS, now):
        sell, buy = fnum(r[1]), fnum(r[2])
        if sell > 0:
            tk_all.append((int(r[0]), buy, sell))
    if tk_all:
        ts, buy, sell = tk_all[-1]
        _, pbuy, psell = tk_all[-2] if len(tk_all) > 1 else tk_all[-1]
        out["taker"] = {"1H": {
            "buy": round(buy, 0), "sell": round(sell, 0),
            "ratio": round(buy / sell, 3),
            "buy_share_pct": round(100 * buy / (buy + sell), 1) if (buy + sell) else None,
            "prev_ratio": round(pbuy / psell, 3) if psell else None,
            "series": [[t, round(b_, 0), round(s_, 0)] for t, b_, s_ in tk_all[-24:]],
            "ts": ts,
        }}
    b4t = _bucket_4h(raw.get("taker") or [], now)
    if b4t:
        seq = []
        for b, items in b4t:
            buy = sum(fnum(it[2]) for it in items)
            sell = sum(fnum(it[1]) for it in items)
            if sell > 0:
                seq.append((b, buy, sell))
        if seq:
            b, buy, sell = seq[-1]
            _, pbuy, psell = seq[-2] if len(seq) > 1 else seq[-1]
            out.setdefault("taker", {})["4H"] = {
                "buy": round(buy, 0), "sell": round(sell, 0),
                "ratio": round(buy / sell, 3),
                "buy_share_pct": round(100 * buy / (buy + sell), 1) if (buy + sell) else None,
                "prev_ratio": round(pbuy / psell, 3) if psell else None,
                "series": [[t, round(b_, 0), round(s_, 0)] for t, b_, s_ in seq[-24:]],
                "ts": b, "derived": True,
            }

    # OI (행: [ts, 계약수, 코인수, USD])
    oi1 = _completed(raw.get("oi1h") or [], HOUR_MS, now)
    if oi1:
        seq = [(int(r[0]), fnum(r[3])) for r in oi1]
        latest, prev = seq[-1][1], seq[-2][1] if len(seq) > 1 else seq[-1][1]
        out["oi"] = {"1H": {
            "latest_usd": round(latest, 0), "prev_usd": round(prev, 0),
            "change_pct": r2((latest / prev - 1) * 100, 2) if prev else None,
            "series": [[t, round(v, 0)] for t, v in seq[-24:]],
            "ts": seq[-1][0],
        }}
    oi4 = _completed(raw.get("oi4h") or [], 4 * HOUR_MS, now)
    if oi4:
        seq = [(int(r[0]), fnum(r[3])) for r in oi4]
        latest, prev = seq[-1][1], seq[-2][1] if len(seq) > 1 else seq[-1][1]
        out.setdefault("oi", {})["4H"] = {
            "latest_usd": round(latest, 0), "prev_usd": round(prev, 0),
            "change_pct": r2((latest / prev - 1) * 100, 2) if prev else None,
            "series": [[t, round(v, 0)] for t, v in seq[-24:]],
            "ts": seq[-1][0],
        }

    # 마지막 완료 1H 캔들 가격 방향
    for r in raw.get("candles") or []:
        try:
            if int(r[0]) + HOUR_MS <= now:
                o, c = fnum(r[1]), fnum(r[4])
                out["price_1h"] = {
                    "ts": int(r[0]), "open": o, "close": c,
                    "change_pct": r2((c / o - 1) * 100, 2) if o else None,
                }
                break
        except Exception:
            continue

    # 마지막 완료 4H 캔들 가격 방향 (OI 4H 와 같은 봉 기준) → OI 방향 배지(롱 우세/숏 우세/숏 청산/롱 청산)
    oi4_ts = (((out.get("oi") or {}).get("4H") or {}).get("ts"))
    comp4 = None
    for r in raw.get("candles4") or []:
        try:
            if int(r[0]) + 4 * HOUR_MS <= now and (oi4_ts is None or int(r[0]) == oi4_ts):
                comp4 = r
                break
        except Exception:
            continue
    if comp4 is None:
        for r in raw.get("candles4") or []:
            try:
                if int(r[0]) + 4 * HOUR_MS <= now:
                    comp4 = r
                    break
            except Exception:
                continue
    if comp4:
        o4, c4 = fnum(comp4[1]), fnum(comp4[4])
        out["price_4h"] = {
            "ts": int(comp4[0]), "open": o4, "close": c4,
            "change_pct": r2((c4 / o4 - 1) * 100, 2) if o4 else None,
        }

    return out


# ─────────────────────────────── 판단 점수 ───────────────────────────────
def compute_score(coin: str, ctx: dict, okx_coin: dict, whales: dict | None) -> dict:
    comps = []
    mark = (ctx.get(coin) or {}).get("mark")

    # 1) 고래 순포지션 (공개 과거 이력이 없어 과거 정확도 검증 대상에서는 제외)
    agg = (whales or {}).get("agg", {}).get(coin) if whales else None
    if agg and agg.get("total_usd"):
        wv = clamp(agg.get("net_ratio") or 0)
        net_m = agg["net_usd"] / 1e6
        raw_txt = (f"순{'롱' if net_m >= 0 else '숏'} {'+' if net_m >= 0 else '−'}${abs(net_m):,.1f}M "
                   f"(롱 ${agg['long_usd']/1e6:,.1f}M vs 숏 ${agg['short_usd']/1e6:,.1f}M, {agg['long_n']}롱/{agg['short_n']}숏)")
    else:
        wv, raw_txt = 0.0, "고래 데이터 없음"
    comps.append({"key": "whale", "label": "고래 순포지션", "value": round(wv, 3), "weight": WEIGHTS["whale"],
                  "contrib": round(wv * WEIGHTS["whale"], 3), "raw": raw_txt, "signal_id": "whale_net"})

    # 2) 테이커 매수/매도 (1H 완료봉)
    tk = ((okx_coin or {}).get("taker") or {}).get("1H")
    if tk and tk.get("buy") is not None and (tk.get("buy", 0) + tk.get("sell", 0)) > 0:
        share = tk["buy"] / (tk["buy"] + tk["sell"])
        tv = clamp(2 * share - 1)
        raw_txt = f"1H 테이커 매수 비중 {share*100:.1f}% (매수/매도 {tk['ratio']})"
        taker_sid = "taker_buy" if tv >= 0 else "taker_sell"
    else:
        tv, raw_txt, taker_sid = 0.0, "테이커 데이터 없음", "taker_buy"
    comps.append({"key": "taker", "label": "테이커 수급", "value": round(tv, 3), "weight": WEIGHTS["taker"],
                  "contrib": round(tv * WEIGHTS["taker"], 3), "raw": raw_txt, "signal_id": taker_sid})

    # 3) 롱/숏 계정 비율 (과열 역지표)
    ls = ((okx_coin or {}).get("ls") or {}).get("1H")
    if ls and ls.get("latest") is not None:
        cur = ls["latest"]
        mean = ls.get("avg30d") or cur
        rel = (cur / mean - 1) if mean else 0.0
        lv = -0.5 * clamp(rel * 2) - 0.5 * clamp((cur - 1.5) / 1.5)
        raw_txt = f"롱/숏 계정비 {cur} · 30일 평균 {mean} 대비 {rel*100:+.1f}%"
        ls_sid = "ls_surge" if lv <= 0 else "ls_drop"
    else:
        lv, raw_txt, ls_sid = 0.0, "롱/숏 데이터 없음", "ls_surge"
    comps.append({"key": "ls", "label": "계정 과열(역지표)", "value": round(lv, 3), "weight": WEIGHTS["ls"],
                  "contrib": round(lv * WEIGHTS["ls"], 3), "raw": raw_txt, "signal_id": ls_sid})

    # 4) 펀딩비 (과열 역지표)
    c = ctx.get(coin) or {}
    f1 = c.get("funding_1h") or 0.0
    fv = -clamp(f1 / 0.00004)
    raw_txt = f"펀딩 {c.get('funding_1h_pct', 0):+.5f}%/h (8h {c.get('funding_8h_pct', 0):+.4f}%)"
    fund_sid = "fund_high" if fv <= 0 else "fund_neg"
    comps.append({"key": "funding", "label": "펀딩비(역지표)", "value": round(fv, 3), "weight": WEIGHTS["funding"],
                  "contrib": round(fv * WEIGHTS["funding"], 3), "raw": raw_txt, "signal_id": fund_sid})

    # 5) OI 변화 + 1H 가격 방향
    oi = ((okx_coin or {}).get("oi") or {}).get("1H")
    p1 = (okx_coin or {}).get("price_1h") or {}
    pchg = p1.get("change_pct")
    if oi and oi.get("change_pct") is not None and pchg is not None:
        oichg = oi["change_pct"]
        sign = 1 if pchg > 0 else (-1 if pchg < 0 else (1 if tv >= 0 else -1))
        mag = clamp(abs(oichg) / 3.5, 0.0, 1.0)
        ov = sign * mag * (1.0 if oichg >= 0 else -0.5)
        raw_txt = f"1H OI {oichg:+.2f}% · 1H 가격 {pchg:+.2f}%"
    else:
        ov, raw_txt = 0.0, "OI 데이터 없음"
    comps.append({"key": "oi", "label": "OI·가격 추세", "value": round(ov, 3), "weight": WEIGHTS["oi"],
                  "contrib": round(ov * WEIGHTS["oi"], 3), "raw": raw_txt, "signal_id": "oi1h_trend"})

    score = round(sum(c["contrib"] for c in comps), 3)
    if score >= 0.15:
        label, stance = "롱 우세", "long"
    elif score <= -0.15:
        label, stance = "숏 우세", "short"
    else:
        label, stance = "중립·혼조", "neutral"
    strength = "강한 " if abs(score) >= 0.45 else ""
    parts = [c["raw"] for c in comps if c["key"] != "whale"]
    if agg and agg.get("total_usd"):
        net_m = agg["net_usd"] / 1e6
        parts.insert(0, f"추적 고래 {whales['count']}명 순{'롱' if net_m >= 0 else '숏'} {'+' if net_m >= 0 else '−'}${abs(net_m):,.1f}M")
    reason = " · ".join(parts)
    if stance == "long":
        risk = "반대 리스크: OI 증가와 함께 가격이 꺾이면(신규 숏 유입) 흐름이 뒤집힐 수 있음"
    elif stance == "short":
        risk = "반대 리스크: 테이커 매수가 1.6 이상으로 급증하면 숏 커버링(스퀴즈)로 반등할 수 있음"
    else:
        risk = "반대 리스크: 신호가 엇갈려 방향성이 약함 — OI·테이커 급변 확인 후 판단 필요"
    return {
        "coin": coin, "score": score, "score_100": round(score * 100),
        "stance": stance, "label": label,
        "strength_label": (strength + label) if stance != "neutral" else label,
        "reason": reason, "risk": risk, "components": comps, "mark": mark,
    }


# ─────────────────────────────── 스냅샷 수집 ───────────────────────────────
def collect_snapshot(full: bool = False) -> dict:
    now = now_ms()
    errors: list[str] = []

    try:
        candidates, lb_ts, _ = get_leaderboard_candidates(force=full)
    except Exception as e:  # noqa: BLE001
        candidates, lb_ts = None, 0
        errors.append(f"leaderboard: {type(e).__name__}")

    ctx = None
    okx: dict[str, dict | None] = {}
    with ThreadPoolExecutor(max_workers=3) as ex:
        fut_ctx = ex.submit(fetch_hl_ctx)
        fut_okx = {coin: ex.submit(fetch_okx_coin, coin, now) for coin in COINS}
        try:
            ctx = fut_ctx.result(timeout=12.0)
        except Exception as e:  # noqa: BLE001
            errors.append(f"hl_ctx: {type(e).__name__}")
        for coin, fut in fut_okx.items():
            try:
                okx[coin] = fut.result(timeout=12.0)
            except Exception as e:  # noqa: BLE001
                errors.append(f"okx_{coin}: {type(e).__name__}")
                okx[coin] = None

    if ctx is None and not any(okx.values()):
        raise RuntimeError("all sources failed: " + ", ".join(errors))

    whales = None
    if candidates and ctx is not None:
        try:
            whales = build_whales(candidates, ctx)
        except Exception as e:  # noqa: BLE001
            errors.append(f"whales: {type(e).__name__}")
    elif not candidates:
        errors.append("whales: no leaderboard candidates")

    scores = {}
    if ctx is not None:
        for coin in COINS:
            try:
                scores[coin] = compute_score(coin, ctx, okx.get(coin) or {}, whales)
            except Exception as e:  # noqa: BLE001
                errors.append(f"score_{coin}: {type(e).__name__}")

    as_of = int(now // 1000)
    return {
        "ok": True,
        "version": "pwa-1",
        "as_of": as_of,
        "generated_at": iso_utc(as_of),
        "ctx": ctx,
        "okx": {coin: okx.get(coin) for coin in COINS},
        "whales": whales,
        "scores": scores,
        "errors": errors,
        "leaderboard": {"candidates": len(candidates or []), "fetched_at": int(lb_ts) if lb_ts else None, "ttl_sec": LEADERBOARD_TTL},
        "sources": {
            "hyperliquid": "api.hyperliquid.xyz/info (metaAndAssetCtxs, clearinghouseState, userFills) + stats-data.hyperliquid.xyz/Mainnet/leaderboard",
            "okx": "www.okx.com/api/v5/rubik/stat + market/candles (1H·4H)",
            "note": "OKX rubik 은 4H 기간 미지원 → 4H 롱/숏·테이커는 1H 완료봉을 4시간 버킷으로 자체 집계. 고래 포지션 변경 시각·스타일은 Hyperliquid userFills(최근 2,000건)와 직전 스냅샷 비교로 추정.",
            "disclaimer": DISCLAIMER,
        },
    }


# ─────────────────────────────── 파일 캐시 ───────────────────────────────
def snapshot_path() -> Path:
    return CACHE_DIR / "radar_snapshot.json"


def load_cached_snapshot(max_age_sec: float | None = None):
    """캐시된 스냅샷과 age(초)를 반환. 없으면 (None, None)."""
    obj = _read_json(snapshot_path())
    if not isinstance(obj, dict) or "as_of" not in obj:
        return None, None
    age = time.time() - fnum(obj.get("cached_at"), fnum(obj.get("as_of")))
    if max_age_sec is not None and age > max_age_sec:
        return None, age
    return obj, age


def get_radar_snapshot(ttl: float = 60.0, force: bool = False):
    """캐시 우선, 없거나 오래됐으면 새로 수집.

    반환: (snapshot dict, meta dict) — meta: {"cache": "HIT|MISS|STALE", "age_sec": n, "error": str|None}
    수집 실패 시 오래된 캐시라도 있으면 STALE 로 반환한다.
    """
    cached, age = load_cached_snapshot()
    if cached is not None and not force and age is not None and age <= ttl:
        return cached, {"cache": "HIT", "age_sec": round(age, 1), "error": None}

    if not _REFRESH_LOCK.acquire(blocking=False):
        # 다른 요청이 수집 중 — 오래된 캐시라도 있으면 즉시 반환
        if cached is not None:
            return cached, {"cache": "STALE", "age_sec": round(age or 0, 1), "error": "refresh in progress"}
        _REFRESH_LOCK.acquire()
    try:
        # 락 대기 중 다른 요청이 갱신했을 수 있으니 한 번 더 확인
        cached, age = load_cached_snapshot()
        if cached is not None and not force and age is not None and age <= ttl:
            return cached, {"cache": "HIT", "age_sec": round(age, 1), "error": None}
        try:
            snap = collect_snapshot(full=force)
            snap["cached_at"] = time.time()
            _write_json(snapshot_path(), snap)
            return snap, {"cache": "MISS", "age_sec": 0.0, "error": None}
        except Exception as e:  # noqa: BLE001
            if cached is not None:
                return cached, {"cache": "STALE", "age_sec": round(age or 0, 1), "error": f"{type(e).__name__}: {e}"}
            raise
    finally:
        _REFRESH_LOCK.release()


def load_hit_rates():
    return _read_json(DATA_DIR / "hit_rates.json")
