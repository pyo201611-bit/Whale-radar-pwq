"""🐋 고래 포지션 레이더 + ☀️ 아침 브리핑 — 독립 PWA 서버 (FastAPI).

엔드포인트
  GET /api/health      서버·캐시 상태
  GET /api/radar       고래·OKX 수급·판단 점수 스냅샷 (파일 캐시 TTL 60초, ?refresh=1 강제 수집)
  GET /api/hit-rates   신호별 과거 적중률(정적 백테스트 JSON)
  GET /api/liqmap      청산맵 — Hyperliquid 고래 실청산가 분포 + Liqwall ±5% 비교 (?refresh=1 강제 수집)
  GET /api/briefing    아침 브리핑 스냅샷 (없거나 오래되면 그 자리에서 생성, ?refresh=1 강제 생성)
  GET /                public/ 정적 PWA (index.html, sw.js, manifest.webmanifest, privacy.html, icons/)

실행: uvicorn backend.main:app --host 0.0.0.0 --port 8000
"""
from __future__ import annotations

import json
import os
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi import FastAPI, Query
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

ROOT = Path(__file__).resolve().parent.parent


def _load_dotenv() -> None:
    """의존성 없이 루트의 .env 를 읽어 환경변수로 올린다(이미 있는 값은 유지)."""
    env_path = ROOT / ".env"
    if not env_path.exists():
        return
    try:
        for line in env_path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k, v = k.strip(), v.strip().strip('"').strip("'")
            if k and k not in os.environ:
                os.environ[k] = v
    except Exception:
        pass


_load_dotenv()

PUBLIC_DIR = ROOT / "public"
DATA_DIR = Path(os.environ.get("DATA_DIR") or (ROOT / "backend" / "data"))
APP_VERSION = os.environ.get("APP_VERSION", "1.2.0")
RADAR_TTL = float(os.environ.get("RADAR_TTL_SEC", "60"))
BRIEFING_MAX_AGE = float(os.environ.get("BRIEFING_MAX_AGE_SEC", str(30 * 3600)))
BRIEFING_AUTO_BUILD = os.environ.get("BRIEFING_AUTO_BUILD", "1") not in ("0", "false", "no")
STARTED_AT = time.time()
KST = timezone(timedelta(hours=9))

import sys  # noqa: E402

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend import briefing_job, radar  # noqa: E402

DATA_DIR.mkdir(parents=True, exist_ok=True)
BRIEFING_DIR = DATA_DIR / "briefing"
_BRIEFING_LOCK = threading.Lock()

app = FastAPI(
    title="Whale Radar + Morning Briefing PWA",
    version=APP_VERSION,
    docs_url="/api/docs",
    redoc_url=None,
    openapi_url="/api/openapi.json",
)


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _age_of_briefing(b: dict) -> float | None:
    try:
        dt = datetime.strptime(b.get("generated_at", ""), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
        return time.time() - dt.timestamp()
    except Exception:
        return None


def _briefing_is_stale(b: dict | None) -> bool:
    if not isinstance(b, dict) or "coins" not in b:
        return True
    today = datetime.now(KST).strftime("%Y-%m-%d")
    if b.get("date_kst") != today:
        return True
    age = _age_of_briefing(b)
    return age is not None and age > BRIEFING_MAX_AGE


def _read_briefing_file() -> dict | None:
    try:
        with open(BRIEFING_DIR / "latest.json", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


@app.middleware("http")
async def _headers(request, call_next):
    resp = await call_next(request)
    path = request.url.path
    if path == "/sw.js":
        resp.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
        resp.headers["Service-Worker-Allowed"] = "/"
    elif path in ("/", "/index.html", "/manifest.webmanifest", "/privacy", "/privacy.html"):
        resp.headers["Cache-Control"] = "no-cache"
    elif path.startswith("/api/"):
        resp.headers["Cache-Control"] = "no-store"
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    return resp


# ─────────────────────────────── API ───────────────────────────────
@app.get("/api/health")
def api_health():
    cached, age = radar.load_cached_snapshot()
    hr = radar.load_hit_rates() or {}
    b = _read_briefing_file()
    return {
        "ok": True,
        "service": "whale-radar-pwa",
        "version": APP_VERSION,
        "time_utc": _now_iso(),
        "time_kst": datetime.now(KST).strftime("%Y-%m-%d %H:%M:%S KST"),
        "uptime_sec": round(time.time() - STARTED_AT, 1),
        "radar_cache": {"exists": cached is not None, "age_sec": round(age, 1) if age is not None else None, "ttl_sec": RADAR_TTL},
        "briefing": {
            "exists": b is not None,
            "date_kst": (b or {}).get("date_kst"),
            "age_sec": round(_age_of_briefing(b), 1) if b and _age_of_briefing(b) is not None else None,
            "ai_summary": bool((b or {}).get("ai_summary")),
            "auto_build": BRIEFING_AUTO_BUILD,
        },
        "hit_rates": {"signals": len(hr.get("signals") or []), "generated_at": (hr.get("meta") or {}).get("generated_at")},
        "liqmap": radar.liqmap_cache_status(),
        "disclaimer": radar.DISCLAIMER,
    }


@app.get("/api/radar")
def api_radar(refresh: int = Query(0, description="1이면 캐시 무시하고 새로 수집")):
    try:
        snap, meta = radar.get_radar_snapshot(ttl=RADAR_TTL, force=bool(refresh))
    except Exception as e:  # noqa: BLE001
        return JSONResponse({"ok": False, "error": f"수집 실패: {type(e).__name__}: {e}"}, status_code=503)
    out = dict(snap)
    out["ok"] = True
    out["cache"] = meta
    return JSONResponse(out)


@app.get("/api/hit-rates")
def api_hit_rates():
    hr = radar.load_hit_rates()
    if not hr:
        return JSONResponse({"ok": False, "error": "hit_rates.json not found"}, status_code=404)
    return JSONResponse(hr)


@app.get("/api/liqmap")
def api_liqmap(refresh: int = Query(0, description="1이면 캐시 무시하고 새로 수집")):
    """청산맵 — 실패해도 200 + ok:false 로 답해 프런트 탭이 죽지 않게 한다."""
    try:
        out = radar.get_liqmap(force=bool(refresh))
        out["ok"] = True
        return JSONResponse(out)
    except Exception as e:  # noqa: BLE001
        return JSONResponse({"ok": False, "error": f"청산맵 생성 실패: {type(e).__name__}: {e}", "coins": {}}, status_code=200)


@app.get("/api/briefing")
def api_briefing(refresh: int = Query(0, description="1이면 강제로 새로 생성")):
    b = _read_briefing_file()
    age = _age_of_briefing(b) if b else None
    if b is not None and not refresh and not _briefing_is_stale(b):
        out = dict(b)
        out["cache"] = {"state": "FRESH", "age_sec": round(age, 1) if age is not None else None}
        return JSONResponse(out)

    if not BRIEFING_AUTO_BUILD and b is not None and not refresh:
        out = dict(b)
        out["cache"] = {"state": "STALE", "age_sec": round(age, 1) if age is not None else None}
        return JSONResponse(out)

    with _BRIEFING_LOCK:
        # 락 대기 중 다른 요청이 갱신했을 수 있다
        b2 = _read_briefing_file()
        if b2 is not None and not refresh and not _briefing_is_stale(b2):
            out = dict(b2)
            a2 = _age_of_briefing(b2)
            out["cache"] = {"state": "FRESH", "age_sec": round(a2, 1) if a2 is not None else None}
            return JSONResponse(out)
        try:
            fresh = briefing_job.build_briefing(use_ai=True)
            briefing_job.save_briefing(fresh, BRIEFING_DIR)
            out = dict(fresh)
            out["cache"] = {"state": "BUILT", "age_sec": 0.0}
            return JSONResponse(out)
        except Exception as e:  # noqa: BLE001
            if b2 is not None:
                out = dict(b2)
                out["cache"] = {"state": "STALE", "age_sec": round(_age_of_briefing(b2) or 0, 1), "error": f"{type(e).__name__}: {e}"}
                return JSONResponse(out)
            return JSONResponse({"ok": False, "error": f"브리핑 생성 실패: {type(e).__name__}: {e}"}, status_code=503)


# ─────────────────────────────── 정적 PWA ───────────────────────────────
@app.get("/", include_in_schema=False)
def index():
    return FileResponse(PUBLIC_DIR / "index.html", media_type="text/html; charset=utf-8")


@app.get("/privacy", include_in_schema=False)
def privacy():
    return FileResponse(PUBLIC_DIR / "privacy.html", media_type="text/html; charset=utf-8")


app.mount("/", StaticFiles(directory=str(PUBLIC_DIR), html=True), name="public")


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("backend.main:app", host="0.0.0.0", port=int(os.environ.get("PORT", "8000")), reload=False)
