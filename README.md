# 🐋 고래 포지션 레이더 + ☀️ 아침 브리핑 — 독립 PWA

공개 온체인·거래소 데이터로 **고래 실포지션·OKX 수급 지표·과거 적중률**을 보여 주고, 매일 아침 **시세·김프·공포탐욕·청산·일정·헤드라인 요약**을 보여 주는 **설치형 웹앱(PWA)** 입니다.
나중에 **Google Play TWA(Trusted Web Activity)** 껍데기만 씌워 같은 코드로 스토어에 올릴 수 있게 설계했습니다.

> ⚠️ 모든 수치는 공개 데이터 기반 **참고 지표**이며 투자 권유가 아닙니다.

| 고래 레이더 | 아침 브리핑 |
|---|---|
| ![radar](docs/screenshots/radar-top.png) | ![briefing](docs/screenshots/briefing-top.png) |

## 무엇이 들어 있나

```
whale-radar-pwa/
├── public/                      # PWA 프런트엔드 (정적 파일)
│   ├── index.html               # 2탭 UI: 🐋 고래 레이더 / ☀️ 아침 브리핑
│   ├── styles.css               # 모바일 우선 + 다크모드
│   ├── app.js                   # 적중률 가중 판정, OKX 카드, 고래 목록, 브리핑 렌더, 오프라인 샘플
│   ├── sw.js                    # Service Worker (네트워크 우선 + 오프라인 폴백)
│   ├── manifest.webmanifest     # PWA 설치 메타데이터
│   ├── privacy.html             # 개인정보 처리방침 초안 (Play Console 등록용)
│   ├── .well-known/
│   │   └── assetlinks.json.example   # TWA 연결용 템플릿 (배포 시 assetlinks.json 으로 복사)
│   └── icons/                   # icon-192/512, maskable, apple-touch-icon, icon.svg
├── backend/
│   ├── main.py                  # FastAPI: /api/health·/api/radar·/api/hit-rates·/api/briefing + 정적 서빙
│   ├── radar.py                 # Hyperliquid·OKX 수집, 5신호 점수 계산, 파일 캐시 (표준 라이브러리)
│   ├── briefing_job.py          # 아침 브리핑 생성 스크립트 (크론용 CLI + 선택형 AI 요약)
│   ├── requirements.txt         # fastapi, uvicorn 뿐
│   └── data/
│       ├── hit_rates.json       # 신호별 과거 적중률(11개 신호·1/4/12/24/48h·MAE·MFE·3h/12h 익절 참고). 매일 자동 갱신
│       ├── whale_signal_log.jsonl  # whale_net 실측 채점용 신호 기록 스냅샷
│       └── briefing/            # 아침 브리핑 JSON 스냅샷 (latest.json + YYYY-MM-DD.json)
├── scripts/
│   ├── generate_icons.py        # 아이콘 재생성 (Pillow)
│   ├── update_hit_rates.py      # 적중률 일일 재계산(OKX·Hyperliquid 증분 수집 → backend/data/hit_rates.json)
│   └── hit_rates_cache_seed/    # 적중률 누적 캐시 씨앗(OKX 롱/숏·테이커 30일 한계 연장용)
├── .github/workflows/
│   ├── morning-briefing.yml     # 매일 06:50 KST 브리핑 생성 → JSON 커밋
│   └── daily-hit-rates.yml      # 매일 06:20 KST 적중률 재계산 → hit_rates.json 커밋
├── .env.example
├── Dockerfile
├── render.yaml                  # Render Blueprint (무료 플랜)
├── fly.toml                     # Fly.io 선택 템플릿
├── docs/screenshots/            # 실제 동작 화면(라이트/다크)
├── DEPLOY_GUIDE_KO.md           # 배포·홈화면 설치·Play TWA·자동 업데이트·심사 가이드
└── README.md
```

## API

| 경로 | 설명 |
|---|---|
| `GET /api/health` | 서버·캐시 상태 (`version`, `radar_cache`, `briefing`, `hit_rates`) |
| `GET /api/radar` | 고래·OKX 수급·판단 점수 스냅샷. 파일 캐시 TTL 60초. `?refresh=1` 강제 수집 |
| `GET /api/hit-rates` | 신호별 과거 적중률 JSON |
| `GET /api/briefing` | 아침 브리핑 스냅샷. 없거나 오래됐으면 그 자리에서 생성. `?refresh=1` 강제 생성 |
| `GET /privacy` | 개인정보 처리방침 |
| `GET /` | PWA 앱 |

응답에는 항상 `disclaimer`(면책 문구)와 `errors`(일부 출처 실패 사유)가 들어갑니다. 수집 실패 시에는 **마지막 캐시를 `cache.state: "STALE"` 로 내려주고**, 캐시도 없으면 503을 반환합니다.

## 로컬 실행

```bash
cd whale-radar-pwa
python3 -m pip install -r backend/requirements.txt

# 1) 서버
uvicorn backend.main:app --reload --port 8000
# → 브라우저에서 http://localhost:8000 (모바일 크롬 DevTools 기기 모드 권장)

# 2) 아침 브리핑 스냅샷을 손으로 한 번 만들어 두기 (선택)
python backend/briefing_job.py --no-ai
# 환경변수 OPENAI_API_KEY / GEMINI_API_KEY 가 있으면 AI 문장 요약이 붙는다

# 3) 신호별 과거 적중률을 손으로 한 번 갱신 (캐시만으로 검증하려면 --offline --dry-run)
python3 scripts/update_hit_rates.py

# 4) 빌드 없이 문법만 확인
python -m py_compile backend/main.py backend/radar.py backend/briefing_job.py scripts/update_hit_rates.py
```

`.env.example` 를 `.env` 로 복사해 값을 바꿀 수 있습니다(`DATA_DIR`, `RADAR_TTL_SEC`, `OPENAI_API_KEY` 등).

## 화면 구성

**탭 1 · 🐋 고래 레이더**
- **수급 우위 · 과거 통계 참고**: BTC·ETH 각각 신호 5개(고래 순포지션·테이커 수급·계정 과열·펀딩비·OI 추세)를 *과거 적중률 × 표본 신뢰도*로 가중한 판정. 기간 칩 `1h/4h/12h/24h/48h`.
  `1h` 선택 시 "수익 시 다음 3시간 내 최고/마감 평균", `4h` 선택 시 "다음 12시간" 기준의 가중 평균을 함께 표시.
- **OKX 수급 지표**: 롱/숏 계정비, 테이커 매수 비중(매수/매도), OI, 펀딩비, 고래 순포지션. 코인(BTC/ETH)·시간(1H/4H) 칩, 각 신호의 현재 기간 정확도 태그, 미니 추이선, 테이커 익절 참고. **OI 카드**에는 같은 기간 OI 변화율 + 같은 완료봉 가격 변화율로 추정한 **롱 우세 / 숏 우세 / 롱·숏 중립(숏 청산·롱 청산) / 중립·보합** 배지가 붙습니다.
- **Hyperliquid 상위 고래 실포지션**: 전체/BTC/ETH 순포지션 합계와 상위 15명의 포지션(진입가·청산가·레버리지·미실현 손익).
  - **고래별 / 최신 변화순 (코인별)** 전환 탭(선택은 `sessionStorage` 로 기억) + 동적 코인 필터 칩(전체·BTC·ETH 우선, 최신 활동순). 최근 1시간 이내 변경은 주황 테두리로 강조.
  - 포지션 배지: **신규·추가·일부청산·반전** + **방금 전 / N분 전 / N시간 전 / N일 전** (Hyperliquid `userFills` 최근 2,000건 + 직전 스냅샷 비교, 1시간 이내 강조). 고래 카드 상단에는 **최근 N분 전** 표시.
  - **트레이딩 스타일 배지**: 초단타 · 단타 · 스윙 · 장기보유 (24h 거래량 회전율 + 체결 기간·공백으로 분류, 하단에 `일 회전 N배 · 활동 시각` 근거).
- **📊 신호별 과거 적중률**: 11개 신호의 0~100% 막대(50% 기준선), 표본 수·평균 수익률·역행폭/순행폭·익절 참고, 판정 규칙. 합산/BTC/ETH, 기간 칩. 데이터는 GitHub Actions 가 매일 재계산합니다.
- **오프라인 폴백**: 서버에 못 붙으면 내장 샘플 데이터(또는 마지막 캐시)로 화면이 깨지지 않고, 상단에 경고 배너를 띄웁니다.

**탭 2 · ☀️ 아침 브리핑**
- 규칙 기반 한국어 요약 불릿(+선택형 AI 문장 요약), BTC·ETH USD/KRW 시세·24h 변동·김프, 공포·탐욕 지수, OKX 최근 청산(최근 표본, 롱/숏 비율), 펀딩비, OI, 업비트 거래대금, 미국 주요 일정(앞으로 약 40시간), Google News 한국어 헤드라인.

## 데이터 출처와 한계

| 데이터 | 출처 | 한계 |
|---|---|---|
| 고래 포지션 | Hyperliquid 공개 리더보드(39MB, 1시간 캐시) + `clearinghouseState` + `userFills` | 공개 과거 포지션 이력 없음 → `whale_net`은 2026-12-22부터 실측 누적(표본 적음). 변경 시각·스타일은 최근 체결 기록 기준 추정 |
| 롱/숏 계정비·테이커·OI | OKX rubik 공개 통계 | OI 1H 약 60일, OI 4H 약 240일, 롱/숏·테이커 30일만 조회 가능. 4H 롱/숏·테이커는 1H 4개 자체 집계 |
| 펀딩비·마크가 | Hyperliquid `metaAndAssetCtxs` | — |
| 시세·김프 | CoinGecko, Upbit, open.er-api.com | 환전·수수료 미반영 단순 비교 |
| 공포·탐욕 | alternative.me | 하루 1회 갱신 |
| 청산 | OKX 공개 청산 주문(체결) | 최근 수백 건 표본만(24시간 전체 아님). 1장 계약 크기(ctVal) 반영 |
| 일정 | ForexFactory 주간 캘린더 피드 | 미국(USD) 중·상 영향만 |
| 헤드라인 | Google News RSS (한국어) | 제목·출처만 표시, 링크는 Google News로 이동 |

> 공개 API의 이용약관·호출 한도는 각 사업자가 바꿀 수 있습니다. 상업적 재배포 전에는 각 약관을 확인하세요(`DEPLOY_GUIDE_KO.md` Step 5 참고).

## 배포

→ **[DEPLOY_GUIDE_KO.md](DEPLOY_GUIDE_KO.md)** 를 따라 하세요. 요약하면:
1. GitHub 저장소에 push → Render Blueprint(`render.yaml`)로 무료 배포
2. 안드로이드 크롬에서 "홈 화면에 추가"로 설치
3. 나중에 `Bubblewrap`으로 `.aab`을 만들어 Play Console에 올리기($25 1회, 비공개 테스트 12명×14일)
4. 이후에는 `git push`만 하면 자동 배포 + 사용자 앱은 다음 열기에서 새 버전으로 전환
