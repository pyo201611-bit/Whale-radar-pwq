# 🚀 배포·업데이트·Google Play TWA 가이드 (한국어)

이 문서는 `whale-radar-pwa/` 를 **① 무료로 인터넷에 올려 PWA로 설치**하고, **② 나중에 Google Play 스토어에 TWA(.aab)로 올린 뒤**, **③ `git push` 한 번으로 사용자 앱을 업데이트**하는 전체 순서를 담고 있습니다.
모든 명령은 이 폴더(`whale-radar-pwa/`)를 저장소 루트로 가정합니다.

---

## 전체 구조도

```
┌──────────────────────── 사용자 안드로이드 폰 ────────────────────────┐
│  Chrome(홈 화면 설치한 PWA) 또는 Play에서 설치한 TWA(.aab) 껍데기        │
│   └─ WebView → https://<도메인>/                                     │
│        ├─ index.html + styles.css + app.js  (2탭 UI)                  │
│        ├─ sw.js (Service Worker: 네트워크 우선 + 오프라인 캐시)          │
│        └─ manifest.webmanifest + icons/                               │
└───────────────────────────────┬──────────────────────────────────────┘
                                │ HTTPS (GET /api/...)
┌───────────────────────────────▼──────────────────────────────────────┐
│                 컨테이너 서버 (Render / Fly / Railway)                  │
│   Dockerfile → FastAPI (backend/main.py)                               │
│     ├─ GET /api/radar      ← 파일 캐시(60초) ── backend/radar.py        │
│     │       ├─ Hyperliquid 공개 API (고래 포지션·userFills 체결 시각·펀딩비·마크가)│
│     │       └─ OKX rubik 공개 API (계정비·테이커·OI·1H/4H 캔들)           │
│     ├─ GET /api/hit-rates  ← backend/data/hit_rates.json (매일 갱신)    │
│     ├─ GET /api/briefing   ← backend/data/briefing/latest.json         │
│     │       (없거나 30시간 넘으면 그 자리에서 briefing_job.py 실행)        │
│     └─ GET /               ← public/ 정적 파일                           │
└───────────────▲───────────────────────────────────────┬───────────────┘
                │ git push → 자동 배포(autoDeploy)        │ 매일 06:50 / 06:20 KST
┌───────────────┴──────────────┐              ┌─────────▼────────────────┐
│ GitHub 저장소                  │  commit      │ GitHub Actions 크론         │
│  (이 폴더 전체)                 │◀────────────│ morning-briefing.yml      │
│                               │              │  briefing_job.py          │
│                               │              │ daily-hit-rates.yml       │
│                               │              │  update_hit_rates.py      │
└───────────────────────────────┘              └───────────────────────────┘

[나중에] Google Play Console: TWA(.aab) 껍데기 = 같은 https URL을 감싼 앱
         Digital Asset Links: https://<도메인>/.well-known/assetlinks.json
```

**설계 요점**
- 프런트엔드는 빌드 도구가 없는 정적 파일(`public/`)이라, 서버가 새 파일을 내려주면 끝입니다.
- 아침 브리핑은 무거운 작업을 **GitHub Actions** 가 매일 한 번 돌려 JSON 으로 저장소에 커밋합니다. 서버가 잠들어 있어도(무료 티어) 시간 맞춰 데이터가 갱신됩니다.
- 신호별 과거 적중률(`backend/data/hit_rates.json`)도 **GitHub Actions**(`daily-hit-rates.yml`, 매일 06:20 KST)가 `scripts/update_hit_rates.py` 로 다시 계산해 커밋합니다.
- 서버는 파일 캐시(`backend/data/cache/`)로 공개 API 호출을 아껴 레이트리밋을 피합니다. 고래 체결(`userFills`)은 별도 파일 캐시(`whale_fills.json`, 기본 5분) + 요청 간격 + 429 쿨다운으로 보호하고, 실패하면 오래된 캐시로 폴백합니다. 무료 티어 디스크는 재배포 때 초기화되지만, 캐시가 없으면 다시 받으면 되므로 문제되지 않습니다.

---

## Step 0. GitHub 저장소 만들기

```bash
cd whale-radar-pwa
git init
git add .
git commit -m "feat: whale radar + morning briefing standalone PWA"
# GitHub에서 빈 저장소(예: whale-radar-pwa)를 만든 뒤
git branch -M main
git remote add origin https://github.com/<본인계정>/whale-radar-pwa.git
git push -u origin main
```

- `.gitignore` 가 `.env`, `backend/data/cache/`, `__pycache__` 를 제외합니다.
- `backend/data/briefing/latest.json` 은 **커밋 대상**입니다(아침 브리핑 스냅샷).
- 저장소는 **Public** 을 권장합니다: GitHub Actions 무료 사용 시간에 제한이 없고, 외부인이 봐도 되는 정보만 들어 있습니다(비밀번호·토큰 없음). Private 이어도 월 2,000분 무료 한도 안에서 충분히 돕니다(하루 1~2분).
- ⚠️ `OPENAI_API_KEY` / `GEMINI_API_KEY` 같은 비밀값은 **절대 파일에 쓰지 말고** Render/Fly 환경변수 또는 GitHub Secrets 에만 넣습니다.

---

## Step 1. 무료 배포 — Render(권장) / Fly.io / Railway 비교

### ⚡ 0원(무료) Render 배포 — 이 순서만 따라 하면 됩니다

1. **GitHub에 빈 저장소** `whale-radar-pwa` 를 만들고, 이 폴더를 push 합니다(아래 Step 0 명령).
2. [Render](https://render.com) 가입 → **New → Blueprint** → GitHub 연결 → `whale-radar-pwa` 선택 → **Apply**.
   - 카드에 뜨는 금액은 **$0 / month (Free)** 이어야 합니다. `render.yaml` 에 `plan: free` 가 이미 들어 있습니다.
3. 3~5분 뒤 `https://<서비스이름>.onrender.com/api/health` 가 `"ok": true` 로 열리면 완료.
4. 폰 Chrome에서 그 주소를 열고 **⋮ → 홈 화면에 추가** → 설치(무료 HTTPS 자동).
5. 배포 전 한 줄만: `public/privacy.html` 의 `[여기에 연락용 이메일을 입력하세요]` 를 실제 연락용 이메일로 바꿔 commit·push (아래 "privacy.html 이메일" 참고).

**무료 티어에서 꼭 알아 둘 점**
- **15분 동안 아무도 접속하지 않으면 서버가 잠들고, 첫 접속 때 30~60초** 걸려 깨어납니다(그동안 화면은 "불러오는 중…"). 두 번째부터는 빠릅니다.
- 잠들었다 깨어날 때 서버 디스크(파일 캐시)가 비워질 수 있어, 첫 화면은 리더보드(약 39MB)를 다시 받느라 5~20초 더 걸릴 수 있습니다.
- 무료 인스턴스 시간은 월 750시간이라 24시간 켜 둬도 월 730시간 선이라 무료 범위 안입니다(잠들면 시간을 안 씀).
- 잠드는 게 싫으면 Render 유료(Starter $7/월~)나 `fly.toml`(Fly.io)로 옮기면 됩니다.
- 아침 브리핑·적중률 갱신은 **GitHub Actions** 가 저장소에 커밋하므로 서버가 잠들어 있어도 시간 맞춰 갱신됩니다.

**privacy.html 이메일 (배포 전 1줄)**
- `public/privacy.html` 의 10번 문의처에 `[여기에 연락용 이메일을 입력하세요]` 플레이스홀더가 있습니다. 실제 받을 이메일로 바꾸고 commit·push 하면 끝입니다(임의 주소를 넣지 마세요).

### 비용 비교 (2026년 기준, 달라질 수 있음 — 가입 전 요금 페이지 확인)

| 항목 | Render (Free) | Fly.io | Railway |
|---|---|---|---|
| 무료 여부 | **무료 플랜 있음** (512MB RAM · 0.1 CPU) | 무료 티어 없음(신규 가입) · 사용량 과금 | 무료 티어 없음 · Hobby $5/월 크레딧 포함 |
| 예상 월 비용 | **$0** | 소형 1대 월 $2~5 수준 | 약 $5/월 |
| 잠들기 | 15분 무트래픽 시 잠들고 첫 요청에 **30~60초** 깨어남 | `min_machines_running=0` 이면 잠들기(첫 요청 몇 초) | 설정에 따라 상시 |
| 자동 배포 | **`git push` → autoDeploy** (Blueprint 지원) | `fly deploy` 또는 GitHub Actions | GitHub 연동 |
| HTTPS·도메인 | 무료 `*.onrender.com` + 무료 TLS | 무료 `*.fly.dev` + 무료 TLS | 무료 `*.up.railway.app` |
| 이 앱 적합도 | **MVP·무료 시작에 최적** (아침 첫 접속만 30초 기다리면 됨) | 안정적 상시 깨어 있길 원할 때 | 간단하지만 유료 |

> 이 MVP 는 **Render Free 로 시작**하는 것을 권합니다. 나중에 "아침에 앱을 열면 30초씩 멈춘다"가 싫어지면 `fly.toml` 로 옮기거나 Render 유료(Starter $7/월~)로 올리면 됩니다.

### 1-A. Render Blueprint 로 배포 (실제 설정값)

1. [Render](https://render.com) 가입 → 대시보드 → **New → Blueprint** → GitHub 저장소 연결 → `whale-radar-pwa` 저장소 선택.
2. 저장소 루트의 **`render.yaml`** 을 그대로 읽습니다. 그대로 **Apply**.
   - 서비스 이름: `whale-radar-pwa`
   - Region: `singapore` (서울에서 가장 가까운 무료 리전 중 하나)
   - Runtime: Docker (`./Dockerfile`), Plan: `free`
   - Health Check Path: `/api/health`
   - Auto Deploy: 켜짐
3. 첫 배포가 끝나면 `https://whale-radar-pwa.onrender.com/api/health` 를 열어 확인:
   ```json
   {"ok":true,"service":"whale-radar-pwa","version":"1.0.0", ...}
   ```
4. (선택) 커스텀 도메인: Render → Settings → Custom Domains → 예: `radar.example.com` → DNS CNAME 을 Render 가 알려 주는 값으로. 무료 TLS 자동 발급.
5. 환경변수는 Render → Environment 에서 추가합니다(대부분 기본값으로 충분).
   - `CANDIDATES_PER_LABEL=20` : 무료 티어 메모리를 아끼려면(고래 후보 계좌 수)
   - `OPENAI_API_KEY` 또는 `GEMINI_API_KEY` (선택) : 아침 브리핑 AI 문장 요약
   - `APP_VERSION` : 화면/health 에 표시되는 버전(예: `1.0.1`)
6. GitHub 저장소 → **Settings → Secrets and variables → Actions** 에 `OPENAI_API_KEY` / `GEMINI_API_KEY` 를 (선택) 등록하면 매일 크론에서도 AI 요약이 붙습니다.

> 무료 티어 주의: 첫 요청이 30~60초 걸릴 수 있고, 그동안 화면은 "불러오는 중…"을 보여 줍니다. `/api/radar` 첫 수집은 리더보드(약 39MB) 다운로드 때문에 추가로 5~20초 걸릴 수 있습니다. 두 번째부터는 캐시로 빠릅니다. 무료 인스턴스 시간은 월 750시간이라 하루 종일 켜 두어도 730시간 선에서 아슬아슬하게 무료 범위입니다(잠들면 시간을 안 씀).

### 1-B. Fly.io (상시 깨어 있게 할 때 — 선택)

```bash
# flyctl 설치 후 로그인
fly auth login
cd whale-radar-pwa
fly launch --copy-config --no-deploy   # 앱 이름이 겹치면 fly.toml 의 app 값을 바꿔 달라는 안내가 나옴
fly deploy
fly logs
```

- `fly.toml` 주요 값: `primary_region = "nrt"`(도쿄), `internal_port = 8000`, `min_machines_running = 0`(비용 절약; 항상 켜려면 `1`), `memory = "256mb"`(리더보드 파싱이 빡빡하면 `512mb`).
- 비밀값: `fly secrets set OPENAI_API_KEY=... GEMINI_API_KEY=...`
- GitHub 연동 자동 배포는 Fly 대시보드의 GitHub App 연동 또는 `fly deploy` 를 Actions 에 추가.

### 1-C. Railway (가장 간단하지만 유료)

1. Railway → New Project → Deploy from GitHub repo → `whale-radar-pwa` 선택.
2. Dockerfile 을 자동 감지합니다. `PORT` 환경변수는 Railway 가 주는 값을 그대로 사용(`Dockerfile` 의 CMD 가 `${PORT:-8000}`).
3. Settings → Networking → Generate Domain.
4. Variables 에 `CANDIDATES_PER_LABEL=20` 등 설정. Hobby $5/월에 사용량 크레딧 포함.

### 배포 직후 확인 체크리스트

- [ ] `https://<도메인>/api/health` → `ok: true`
- [ ] `https://<도메인>/api/radar` → `scores.BTC`, `whales.list` 값이 보임
- [ ] `https://<도메인>/api/hit-rates` → `signals: 11`
- [ ] `https://<도메인>/api/briefing` → `summary_bullets` 값 (처음 요청 시 5~30초 걸릴 수 있음)
- [ ] `https://<도메인>/sw.js` 응답 헤더에 `Cache-Control: no-cache, no-store, must-revalidate`
- [ ] `https://<도메인>/privacy` 개인정보 처리방침이 열림

---

## Step 2. 안드로이드 크롬에서 홈 화면 설치 (PWA)

1. 안드로이드 **Chrome** 에서 `https://<도메인>/` 를 엽니다. (HTTPS 필수 — Render/Fly/Railway 기본 제공)
2. 주소창 오른쪽 **⋮ 메뉴 → 홈 화면에 추가(Install app / 앱 설치)** → 설치.
   - "홈 화면에 추가"가 안 보이면: Chrome 버전이 오래됐거나 이미 설치된 경우입니다. 데스크톱 크롬에서는 주소창 오른쪽 **설치 아이콘**.
3. 홈 화면의 🐋 아이콘으로 열면 주소창 없는 **standalone** 화면으로 열립니다.
   - 첫 실행 후 잠시 뒤 "오프라인 사용 준비 완료" 토스트가 뜨면 Service Worker 가 앱 셸을 캐시한 것입니다.
   - 비행기 모드에서 다시 열어도 마지막 데이터/샘플 데이터로 화면이 열립니다.
4. iOS(참고): Safari → 공유 버튼 → **홈 화면에 추가**. (아이콘·standalone 은 동작, Service Worker 캐시는 iOS 정책에 따라 조금 다름)

**업데이트 확인 방법(개발자용)**: 앱을 완전히 닫았다 다시 열면 새 배포를 받습니다. 화면 상단 `기준 … KST · n초 전 갱신` 과 `새로고침` 으로 즉시 확인할 수 있습니다.

---

## Step 3. 나중에 Google Play 스토어 TWA(.aab) 껍데기 씌우기

TWA(Trusted Web Activity)는 **이미 만든 웹앱을 그대로 감싸는 안드로이드 껍데기**입니다. 안에 든 화면·로직·서버는 하나도 바뀌지 않고, 이후에도 `git push` 로 웹을 고치면 스토어 앱도 같이 최신이 됩니다(스토어 재심사 없음).

### 준비물

| 준비물 | 비고 |
|---|---|
| Google Play Console 계정 | **1회 $25**(약 3.5만 원) 등록비. 개인 개발자 계정은 신분 확인 필요 |
| Node.js 18+ | Bubblewrap CLI 용 |
| JDK 17 (OpenJDK) | Android 빌드 도구 |
| Android SDK | Bubblewrap 이 첫 실행 때 자동 설치 안내 |
| 패키지 ID | 예: `com.<본인식별자>.whaleradar` (한 번 정하면 바꿀 수 없음, 소문자·점만) |
| 서명 키(keystore) | Bubblewrap 이 만들어 줌. **비밀번호와 파일을 반드시 백업**(잃으면 업데이트 불가) |

### 3-1. Bubblewrap 설치와 프로젝트 생성

```bash
npm install -g @bubblewrap/cli
cd whale-radar-pwa
mkdir twa && cd twa
bubblewrap init --manifest https://<도메인>/manifest.webmanifest
```

대화형 질문에서:
- **Domain / Application ID**: `com.<본인식별자>.whaleradar`
- **App name**: `고래 레이더` (Play 스토어에는 조금 더 설명적인 이름도 가능: "고래 레이더 - 코인 수급·아침 브리핑")
- **Short name**: `고래 레이더`
- **Display mode**: `standalone`
- **급여/버전(code)**: 1 부터, **versionName**: `1.0.0`
- **Signing key**: 새로 생성 → 키스토어 경로(예: `android.keystore`)와 비밀번호를 **안전한 곳에 백업** (비밀번호 관리자 등)

### 3-2. 빌드

```bash
bubblewrap build
# 결과물: app-release-bundle.aab  (Play 업로드용), app-release-signed.apk (기기 설치 테스트용)
# 빌드 마지막에 assetlinks.json 출력 내용을 보여 줍니다 — 복사해 둡니다.
```

### 3-3. Digital Asset Links 연결 (주소창 숨김 검증)

TWA 는 "이 앱은 이 도메인의 주인"이라는 증거가 없으면 위쪽에 브라우저 주소바가 남습니다. 그 증거가 `assetlinks.json` 입니다.

1. `public/.well-known/assetlinks.json.example` 을 **`public/.well-known/assetlinks.json`** 으로 복사합니다.
2. 내용을 Bubblewrap 이 출력한 값으로 바꿉니다:
   ```json
   [
     {
       "relation": ["delegate_permission/common.handle_all_urls"],
       "target": {
         "namespace": "android_app",
         "package_name": "com.<본인식별자>.whaleradar",
         "sha256_cert_fingerprints": [
           "업로드 키 SHA-256 (keytool -list -v -keystore android.keystore)",
           "Play 앱 서명 키 SHA-256 (Play Console → 앱 무결성 → 앱 서명 키 인증서)"
         ]
       }
     }
   ]
   ```
   - 로컬 테스트만 할 때는 업로드 키 지문 1개면 됩니다.
   - Play 스토어 배포 후에는 **Play 앱 서명 키의 SHA-256** 이 반드시 들어가야 합니다(Play Console → **Test and release → App integrity → App signing key certificate → SHA-256**).
   - 지문 형식: `AA:BB:CC:...` 콜론 포함 대문자.
3. 커밋·push → Render 자동 배포를 기다립니다.
4. 확인: 브라우저에서 `https://<도메인>/.well-known/assetlinks.json` 이 200 으로 위 내용을 보여 주면 성공.
   (Google 검증 도구: https://developers.google.com/digital-asset-links/tools/generator 에서 도메인·패키지·지문으로 상태 확인)

### 3-4. Play Console 등록 순서

1. **앱 만들기**: 앱 이름, 기본 언어(한국어), 앱/게임(앱), 무료(광고 없음).
2. **앱 설정**
   - 광고 포함: **아니요**
   - 앱 액세스: **로그인 없이 모든 기능을 사용할 수 있음** (계정 없음)
   - 콘텐츠 등급 설문: 금융 정보 뉴스/지표 → 등급 결과 확인
   - 대상 연령: **18세 이상**(투자 정보 포함, 아동 대상 아님)
   - 금융 기능: "금융 정보/교육" 성격임을 표시. **거래·투자 중개·자산 운용 기능 없음**을 명확히.
   - 데이터 안전(Data safety): 앱이 개인정보를 **수집하지 않음**으로 신고(서버 접속 로그는 개인정보 처리방침에 명시). 광고·분석 SDK 없음.
   - 개인정보 처리방침 URL: `https://<도메인>/privacy` (문의 이메일 placeholder `[여기에 연락용 이메일을 입력하세요]` 를 실제 주소로 바꿔 commit)
3. **앱 콘텐츠**
   - 앱 아이콘 512×512: `public/icons/icon-512.png` 그대로 사용 가능
   - 특성 그래픽 1024×500 (직접 제작: 앱 이름 + "공개 데이터 기반 참고 지표" 문구)
   - 스크린샷 최소 2장(세로): `docs/screenshots/radar-top.png`, `briefing-top.png` 사용 가능
   - 앱 설명: 아래 문구 예시 참고
4. **비공개 테스트(Closed testing) — 12명 × 14일**
   - **개인 개발자 계정**(2023-11-13 이후 생성)은 프로덕션 출시 전에 **최소 12명의 테스터가 14일 연속(중도 이탈 불가) 비공개 테스트에 참여**해야 합니다. Android 사용자 이메일 목록(또는 Google 그룹)을 등록하고 초대 링크를 보냅니다.
   - 테스터는 Play 스토어에서 **초대 링크로 앱을 설치**하고 14일 동안 한 번 이상 열어 둡니다. 테스터 제거·교체는 14일 타이머에 영향을 줄 수 있으니 **처음부터 넉넉히(12명 이상, 15~16명 권장)** 모집하세요.
   - 14일이 지나면 **프로덕션 출시 신청** → Google 심사(보통 수일~2주).
   - 업로드: Play Console → Testing → Closed testing → Create track → **Upload `app-release-bundle.aab`** → 테스터 목록 → Start rollout.
5. **버전 업데이트**: 웹만 바꾸면 TWA 껍데기 버전은 그대로라도 화면은 최신 웹을 보여 줍니다. Play 스토어 자체의 "업데이트"가 필요할 때만(아이콘·앱 이름·targetSdk 변경 등) Bubblewrap `versionCode` 를 올려 새 `.aab` 제출.

### 자주 막히는 지점

- **점검 시 "앱이 설치되어 있지 않습니다"**: 테스터 이메일이 등록 목록과 다르거나, 초대 링크를 받지 않은 경우. Play 스토어 앱에서 계정을 바꿔 확인.
- **주소바가 남음(볼 수 없음)**: `assetlinks.json` 의 패키지명/지문 오타, 혹은 Play 앱 서명 키 지문 누락. 수정 후 재배포하고 앱 캐시 지우고 다시 설치.
- **앱을 열면 이상한 오류**: 서버가 잠들어 콜드스타트 중일 수 있음(30~60초). 1~2회 당겨서 새로고침.
- **keystore 분실**: Play 앱 서명을 쓰고 있으면 Play Console 에서 업로드 키 재설정(Reset upload key)으로 복구 가능합니다. Play 앱 서명을 켜는 것을 권장합니다.

---

## Step 4. `git push` 한 번으로 자동 업데이트 — 원리와 `sw.js` 버전 전략

### 자동 흐름

```
① 로컬에서 수정 → git push (main)
② GitHub → Render autoDeploy → Docker 이미지 새로 빌드 → 새 컨테이너 기동
③ 사용자가 앱을 다음에 열 때:
   - 브라우저가 /sw.js(no-cache) 를 다시 확인 → 내용이 바뀌면 새 Service Worker 설치
   - 새 SW: install() 에서 skipWaiting() → activate() 에서 clients.claim()
   - 페이지(app.js) 의 controllerchange → "새 버전으로 업데이트되었습니다" 토스트 → 자동 reload
④ 새 SW 는 모든 요청을 "네트워크 우선"으로 처리하므로 HTML/JS/CSS/API 가 즉시 새 버전을 받음
```

### 무슨 파일을 고치면 언제 바뀌나

| 수정 위치 | 배포 방법 | 사용자 반영 |
|---|---|---|
| `public/*` (화면·스크립트·스타일) | `git push` | 다음에 앱 열 때(또는 백그라운드에서 돌아올 때) 자동. 네트워크 우선이라 **버전 문자열을 안 올려도** 새 파일을 받음 |
| `backend/*.py` (지표·API·브리핑 생성) | `git push` | 배포 완료 후 다음 API 호출부터. `/api/radar` 캐시 TTL 60초 |
| `backend/data/briefing/*.json` | Actions 가 매일 커밋 or 수동 커밋 | `/api/briefing` 이 `latest.json`을 읽음(파일이 30시간 초과거나 날짜가 바뀌면 서버가 즉석 생성) |
| `backend/data/hit_rates.json` | `daily-hit-rates.yml` Actions 가 매일 06:20 KST 커밋 or `python3 scripts/update_hit_rates.py` 수동 실행 | 다음 `/api/hit-rates` 호출부터 |
| `manifest.webmanifest`·아이콘 | `git push` | PWA 설치 앱은 매니페스트를 주기적으로 재검사(크롬에서 최대 하루 정도 걸릴 수 있음) |
| TWA 껍데기(`.aab`, 앱 이름, 아이콘, targetSdk) | Bubblewrap 재빌드 + Play Console 업로드 | Play 심사 후 |

### `sw.js` 의 `CACHE_VERSION` 은 언제 올리나

`sw.js` 상단의 `CACHE_VERSION = "v1.0.0"` 은 **오프라인 캐시 이름**입니다. `activate` 에서 이전 버전 캐시를 지웁니다.

- **올리지 않아도 되는 경우**: HTML/CSS/JS 텍스트 수정, API 로직 변경, 서버 배포. → 모든 요청이 네트워크 우선이므로 다음 열기에서 최신을 받고, 캐시는 오프라인 폴백용으로만 갱신됩니다.
- **올려야 하는 경우**
  1. `SHELL_ASSETS` 목록에서 파일을 **지우거나 이름을 바꿀 때** (옛 캐시가 남지 않게)
  2. 오프라인 동작 방식 자체를 바꿀 때(캐시 우선으로 바꾸는 등)
  3. 아이콘·매니페스트처럼 오래 캐시될 수 있는 파일을 강제 교체하고 싶을 때
- 화면에 버전을 보여 주고 싶으면 `public/app.js` 의 `APP_VERSION` 과 `sw.js` 의 `CACHE_VERSION` 을 함께 올리고, `APP_VERSION` 환경변수도 맞춰 주세요(`/api/health` 에 표시).

### 배포 확인 순서 (권장 루틴)

1. `git push` → Render Deploy 로그에서 성공 확인
2. `https://<도메인>/api/health` 의 `version`·`time_utc` 확인
3. 안드로이드 폰에서 앱을 완전히 닫고 다시 열기 → 상단 `새로고침` → 바뀐 화면 확인
4. (개발자) 데스크톱 크롬 DevTools → Application → Service Workers → **Update** 로 즉시 새 SW 테스트

---

## Step 5. 스토어 심사·법적 체크리스트

### 5-1. 문구 원칙 (투자 권유 회피)

이 앱은 **중립적인 공개 데이터 대시보드**로 포지셔닝합니다.

| 쓰지 말 것 ❌ | 대신 쓸 것 ✅ |
|---|---|
| "지금 롱이 유리 / 숏이 유리" | "**수급 우위 · 롱 쪽 / 숏 쪽**" (neutral 표현: "수급 우위"·"과거 통계 참고") |
| "매수 추천", "매도 타이밍", "진입하세요" | "**과거 정확도 NN%**", "**과거 통계 참고**", "**판정 방향**" |
| "수익 보장", "적중률 100%", "무조건 오릅니다" | "과거 표본 N번 중 M번", "표본 적음", "역지표 주의" |
| "투자 신호", "시그널", "급등 예측" | "참고 지표", "과거 적중률", "수급 데이터" |
| 롱/숏 강조 색으로 "지금 사세요" 같은 화살표 | 방향성 없는 0~100% 게이지, 50% = 반반 |

- 앱 상단에 **항상** 면책 배너를 노출합니다: *"공개 온체인·거래소 데이터 기반 참고 지표이며 투자 권유가 아닙니다. 과거 통계는 미래를 보장하지 않습니다."*
- 이 문구는 `public/index.html` 과 `public/app.js` 의 `DISCLAIMER`, API 응답의 `disclaimer`, `public/privacy.html` 에 모두 들어 있습니다. 바꿀 때는 **한 곳이 아니라 모두** 바꾸세요.
- 스토어 설명·스크린샷에도 같은 면책을 넣으세요. 예시:

  > **짧은 설명 (80자 이내)**: 공개 데이터로 보는 고래 포지션·수급 지표와 매일 아침 코인 브리핑. 참고용이며 투자 권유가 아닙니다.
  >
  > **전체 설명**: Hyperliquid 공개 리더보드의 상위 고래 실포지션과 OKX 롱/숏 계정비·테이커 수급·미결제약정·펀딩비를 한 화면에서 보여 줍니다. 신호별 과거 적중률과 1시간/4시간/12시간/24시간/48시간 뒤 결과 통계, 수익 시 익절 참고 평균도 함께 제공합니다. 아침 탭에서는 BTC·ETH 시세, 김프(국내외 가격차), 공포·탐욕 지수, OKX 청산 표본, 미국 주요 일정, 헤드라인을 자동 요약합니다. 모든 수치는 공개 데이터 기반 참고 지표이며 투자 권유·자문·매매 추천이 아닙니다. 과거 통계는 미래 수익을 보장하지 않으며, 투자 판단과 결과는 이용자 본인의 책임입니다.

### 5-2. Google Play 정책 관점

- **금융 상품·서비스 정책**: 거래소·중개·자산운용·대출·결제 기능이 없고, 거래 버튼·계좌 연결·입출금 링크도 없습니다. "금융 정보/교육" 성격의 정보 제공 앱으로 신고하면 됩니다. **거래소 제휴 링크·추천 링크·광고는 넣지 마세요** — 심사가 복잡해집니다.
- **암호화폐**: 지갑·거래·전송 기능이 없으므로 "Crypto Exchange/Wallet" 정책 대상이 아닙니다. 다만 앱 설명에 "거래·지갑·송금 기능 없음"을 부정문으로 명확히 적어 두면 심사자가 오해하지 않습니다.
- **개인정보**: 계정·수집 없음. Play Console 데이터 안전 양식에서 "앱이 사용자 데이터를 수집하거나 공유하지 않음"으로 신고하고, 개인정보 처리방침 URL 을 반드시 입력.
- **광고**: "광고 포함: 아니요". 광고 SDK·분석 SDK 가 없습니다.
- **타깃 고객층**: 만 18세 이상(성인). 아동 대상 아님.
- **콘텐츠 등급**: 설문에서 금융 정보·뉴스 항목이 나오면 성인 등급이 나올 수 있습니다. 정직하게 답변.
- **앱 액세스**: 로그인 없음 → "모든 기능을 로그인 없이 사용할 수 있음".
- **미리보기 스크린샷**: "롱 유리" 같은 표현이 없는지, 면책 문구가 보이는지 확인. 실제 화면 캡처 사용.

### 5-3. 데이터 API·콘텐츠 이용약관 (상업용 한계)

이 앱은 **키 없이 쓰는 공개 API**를 사용합니다. 무료 공개 API 는 보통 "개인적·비상업적 정보 제공"을 전제로 하며, 호출 한도·출처 표기를 요구합니다. 스토어에 올려 많은 사람이 쓰게 되면 아래를 사업자 약관에서 확인하세요(약관은 바뀔 수 있으므로 배포 전 재확인).

| 출처 | 이 앱에서 쓰는 것 | 유의점 |
|---|---|---|
| Hyperliquid `api.hyperliquid.xyz` | 마크가·펀딩·OI·공개 리더보드·`clearinghouseState` | 공개 API, 호출 한도 여유. 리더보드 39MB 다운로드 → 1시간 캐시로 호출 최소화 |
| OKX `www.okx.com/api/v5/rubik`, `market/candles`, `liquidation-orders` | 계정비·테이커·OI·캔들·청산 주문 | OKX API 이용약관·레이트리밋 준수. 4H 롱/숏·테이커는 자체 집계(원지표 아님을 화면에 표시) |
| CoinGecko `simple/price` | 시세·24h 변동 | 무료 티어는 출처 표기·호출 한도(분당 소수 회) 조건. 트래픽이 커지면 Demo/Pro 유료 키 필요할 수 있음 |
| Upbit `ticker` | 원화 시세·거래대금·USDT/KRW | 공개 시세 API. 약관 확인 |
| alternative.me `fng` | 공포·탐욕 지수 | 출처 표기 |
| open.er-api.com | USD/KRW 환율 | 무료 엔드포인트, 일 1회 갱신 수준 |
| ForexFactory `ff_calendar_thisweek.json` | 미국 지표 일정 | 개인 용도 무료 제공(상업 재배포 제한이 있을 수 있음). 불안하면 일정 섹션을 끄거나 유료 캘린더로 교체 |
| Google News RSS | 헤드라인 제목·링크 | 피드 리더 용도. 제목만 보여 주고 원문 링크로 보냄. 상업적 뉴스 재배포는 원 매체 약관 확인 필요 — 불안하면 헤드라인 섹션 제거 또는 유료 뉴스 API 로 교체 |

**안전한 대응**: 스토어 설명과 `privacy.html` 에 출처를 명시하고, 문제가 생길 수 있는 섹션(일정·헤드라인)은 해당 수집 함수(`briefing_job.py`)만 비우면 화면에서 자연스럽게 "데이터 없음" 처리됩니다. 데이터 출처를 바꿀 때는 `backend/radar.py` / `backend/briefing_job.py` 의 fetcher 만 교체하면 됩니다.

### 5-4. AI 요약 사용 시(선택)

`OPENAI_API_KEY`/`GEMINI_API_KEY` 를 켜면 아침 브리핑 상단에 AI 문장 요약이 붙습니다.
- 프롬프트에 "제공된 숫자·사실만 사용, 매수·매도 추천·투자 권유 금지, 마지막 문장은 '참고 지표이며 투자 권유가 아닙니다.'" 를 넣어 두었습니다.
- 실패하면 자동으로 규칙 기반 요약만 표시합니다.
- 스토어 "AI 생성 콘텐츠" 신고 항목이 있다면 "AI가 생성한 요약이 일부 포함됨"으로 표시하고, 키가 없으면 해당 없음입니다.

### 5-5. 출시 전 최종 체크리스트

- [ ] `privacy.html` 의 `[여기에 연락용 이메일을 입력하세요]` 를 실제 이메일로 교체
- [ ] `https://<도메인>/privacy` 공개 접속 확인 (Play Console URL 입력)
- [ ] 앱 화면·스토어 문구에 "롱 유리/숏 유리", "매수 추천", "수익 보장" 표현이 없는지 검색
- [ ] 면책 문구가 첫 화면에 보이는지(스크린샷 포함)
- [ ] `https://<도메인>/.well-known/assetlinks.json` 이 Play 앱 서명 키 지문 포함해 200 응답
- [ ] 데이터 안전 양식·광고·대상 연령·앱 액세스 항목 입력
- [ ] 비공개 테스트 12명×14일 완료(개인 신규 계정), 테스터 피드백 반영
- [ ] 서버 로그에 비밀번호·토큰·개인정보가 찍히지 않는지 확인(현재 코드는 로그 출력 없음)
- [ ] 무료 티어 잠들기로 아침 첫 접속이 느리면 유료 전환 또는 Fly.io 검토

---

## 부록 A. 환경변수

| 변수 | 기본값 | 설명 |
|---|---|---|
| `PORT` | `8000` | 서버 포트 (Render/Fly/Railway 가 주입) |
| `DATA_DIR` | `backend/data` | 캐시·브리핑 JSON 저장 위치 |
| `APP_VERSION` | `1.1.0` | `/api/health` 에 표시 |
| `RADAR_TTL_SEC` | `60` | `/api/radar` 캐시 유효 시간 |
| `LEADERBOARD_TTL_SEC` | `3600` | Hyperliquid 리더보드(39MB) 캐시 시간 |
| `WHALE_LIMIT` | `15` | 표시·집계 고래 수 |
| `CANDIDATES_PER_LABEL` | `30` | 리더보드에서 뽑는 후보 수(무료 티어에선 20 권장) |
| `WHALE_FILLS_TTL_SEC` | `300` | 고래 `userFills` 캐시 유효 시간(초) |
| `WHALE_FILLS_STALE_MAX_SEC` | `21600`(6h) | 429·오류 시 허용하는 오래된 체결 캐시 |
| `WHALE_FILLS_MIN_GAP_SEC` | `0.15` | `userFills` 요청 시작 간 최소 간격(초) |
| `WHALE_FILLS_COOLDOWN_SEC` | `60` | 429·과부하 시 전체 휴지 시간(초) |
| `WHALE_FILLS_WORKERS` | `3` | `userFills` 동시 요청 수 |
| `WHALE_STATE_TTL_SEC` | `10800`(3h) | 직전 스냅샷 비교 기준 유효 시간(초) |
| `HIT_RATES_CACHE_DIR` | `scripts/hit_rates_cache` | 적중률 갱신 스크립트의 누적 캐시 폴더(로컬/CI) |
| `WHALE_SIGNAL_LOG` | `backend/data/whale_signal_log.jsonl` | `whale_net` 실측 채점용 신호 기록 경로 |
| `BRIEFING_AUTO_BUILD` | `1` | 브리핑 파일이 없거나 오래되면 서버가 즉석 생성 |
| `BRIEFING_MAX_AGE_SEC` | `108000`(30h) | 브리핑 스냅샷 최대 허용 나이 |
| `OPENAI_API_KEY` / `OPENAI_MODEL` | — / `gpt-4o-mini` | 선택: AI 문장 요약 |
| `GEMINI_API_KEY` / `GEMINI_MODEL` | — / `gemini-2.0-flash` | 선택: AI 문장 요약(대체) |

## 부록 B. 문제 해결

| 증상 | 원인/해결 |
|---|---|
| 첫 접속이 30~60초 멈춤 | Render 무료 티어가 잠들었다 깨어나는 중. 정상. `/api/health` 로 깨운 뒤 새로고침 |
| 고래 목록이 "불러오지 못했습니다" | 리더보드(39MB) 다운로드 실패 또는 아직 캐시 없음. 새로고침하면 재시도. `CANDIDATES_PER_LABEL` 을 줄이면 빨라짐 |
| 고래 체결 시각 배지가 "이전 포지션"만 뜸 | `userFills` 가 429 등으로 막혔거나 실제 체결 기록(최근 2,000건)에 해당 코인이 없는 경우. `radar.get_radar_snapshot` 응답 `whales.meta`(`fills_ok/cached/stale/failed`)를 확인하고, 실패가 이어지면 `WHALE_FILLS_COOLDOWN_SEC` 를 늘려 주세요 |
| `/api/briefing` 이 오래된 날짜 | GitHub Actions 크론이 꺼져 있거나 실패. 저장소 Actions 탭에서 `Morning briefing snapshot` 로그 확인 → 수동 `Run workflow`. 서버는 파일이 30시간 넘으면 즉석 생성함 |
| 적중률(`/api/hit-rates`) 날짜가 멈춤 | 저장소 Actions 탭에서 `Daily hit-rates refresh` 로그 확인 → 수동 `Run workflow`. 로컬에서는 `python3 scripts/update_hit_rates.py --offline` 로 캐시만 재계산해 볼 수 있음 |
| 화면에 "샘플 데이터" 배너 | 서버 연결 실패. 오프라인 폴백이 동작한 것. 연결 후 새로고침 |
| 새 배포가 폰에 안 보임 | 앱을 완전히 닫고 다시 열기 → 상단 `새로고침`. 그래도 안 되면 Chrome 설정 → 사이트 설정 → 저장된 데이터 삭제 후 재접속 |
| `assetlinks.json` 404 | 파일 이름이 `assetlinks.json` 인지 확인(`.example` 아님), `.well-known` 폴더 위치 확인, push 후 재배포 확인 |
| Play 업로드 시 "버전 코드 중복" | Bubblewrap `versionCode` 를 1 올려 재빌드 |

## 부록 C. 이 패키지의 검증 기록 (2026-12-23 · 2026-12-25 갱신)

### 2026-12-25 — 최신 미니앱 기능 4종 동기화 (v1.1.0)

- **고래 체결 시각·방향**: `backend/radar.py` 에 Hyperliquid `userFills(aggregateByTime)` 기반 `_enrich_whale_timestamps`(신규/추가/일부청산/반전, 방금 전·N분 전·N시간 전·N일 전) 이식. 파일 캐시(`whale_fills.json`, 2.2MB·15명) + 요청 간격 + 429 쿨다운 + 오래된 캐시 폴백.
  - 실데이터 검증: 고래 15명, `fills_ok=15, fills_failed=0`, 포지션 92개 중 57개에 체결 시각(`ct`) 표시. TTL 내 재호출은 네트워크 0회(`fills_cached=15`), 429 주입 시 오래된 캐시로 폴백(`fills_stale=15`)하고 쿨다운 설정됨.
- **트레이딩 스타일 배지**: 초단타 8 · 장기보유 4 · 단타 2 · 스윙 1 (실측 15명).
- **보기 탭·코인 필터**: `고래별` / `최신 변화순 (코인별)` + 동적 코인 칩(전체 92 · BTC 13 · ETH 11 · ZEC 8 …), `sessionStorage` 기억(새로고침 후에도 유지 확인), 1시간 이내 주황 테두리.
- **적중률·OI 방향**: `backend/data/hit_rates.json` 을 미니앱 최신(2026-12-25 02:01 UTC, 11신호, `whale_net` 실측 2번 중 0번·unverified false)으로 동기화. 매일 갱신 스크립트 `scripts/update_hit_rates.py` + `.github/workflows/daily-hit-rates.yml` 추가(실행 성공, 143,633B 저장). OKX OI 카드에 롱 우세/숏 우세/숏 청산/롱 청산 배지(4H 는 `price_4h` 기준) 추가.
- **스모크 테스트**: `/api/health` 200(v1.1.0) · `/api/radar?refresh=1` 200(4.9초, errors 0) · `/api/hit-rates` 200 · `/`, `/sw.js`(no-cache), `/manifest.webmanifest`, `/privacy` 200.
- **Playwright 390×844**: 고래별/최신 변화순 탭 전환, BTC 필터, 4H 전환, 다크모드 확인. 콘솔·페이지 오류 0, Service Worker 제어 확인. 대표 스크린샷 `downloads/whale_radar_pwa_preview.png`.
- 기존 미니앱(`mini-apps/whale-radar/`)·스케줄(`scheduled-actions/`)·`work/whale-radar-hit-rates/` 파일은 읽기만 하고 수정하지 않음(해시 동일).

### 2026-12-23 (초기 MVP)

- `python -m py_compile` : `backend/main.py`, `backend/radar.py`, `backend/briefing_job.py`, `scripts/generate_icons.py` 통과
- JSON 유효성 : `public/manifest.webmanifest`, `public/.well-known/assetlinks.json.example`, `backend/data/hit_rates.json` 통과
- JS 문법 : `public/app.js`, `public/sw.js` 파싱 통과
- 실데이터 스모크 테스트(FastAPI TestClient) : `/api/health` 200 · `/api/radar` 200(실수집 2.1초, 캐시 히트 0.0초) · `/api/hit-rates` 200(11신호) · `/api/briefing` 200(즉석 생성 4.0초) · `/`, `/sw.js`(no-cache 헤더), `/manifest.webmanifest`, `/privacy`, `/icons/*` 200
- 헤드리스 Chromium(모바일 390×844) : 라이트/다크 렌더, 기간·코인·시간 칩 상호작용, 탭 전환, Service Worker `active` 확인, 콘솔/페이지 오류 0건. 스크린샷은 `docs/screenshots/`
- 아침 브리핑 생성 : 7개 요약 불릿, 헤드라인 6건(매체 최대 2건), 일정 3건, 청산 표본 1,000건 — 모두 실데이터
- 기존에 사용하던 원본 미니앱과 자동 감지 스케줄은 **읽기만 하고 수정하지 않음**(해시 동일), 이 패키지는 완전히 독립된 파일로만 구성
