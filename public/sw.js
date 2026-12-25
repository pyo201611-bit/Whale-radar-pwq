/* 🐋 고래 레이더 + ☀️ 아침 브리핑 — Service Worker
 *
 * 업데이트 전략: "네트워크 우선(network-first) + 오프라인 폴백 캐시"
 *  - 온라인일 때는 모든 요청(HTML·JS·CSS·/api/*)을 네트워크에서 먼저 받는다.
 *    → git push 로 서버가 새로 배포되면 사용자는 다음 열기에서 바로 새 버전을 받는다(버전 문자열을 꼭 올리지 않아도 됨).
 *  - 서버가 /sw.js 를 Cache-Control: no-cache 로 내려주므로 브라우저가 새 SW 를 즉시 확인한다.
 *  - 새 SW 는 install 때 skipWaiting(), activate 때 clients.claim() → 열려 있던 화면도 바로 새 버전으로 전환.
 *  - 네트워크가 끊기면 캐시(앱 셸 + 마지막 API 응답)로 동작한다.
 *
 * CACHE_VERSION 은 배포 메모용으로만 쓰고, 캐시 정리 기준이 된다(바꾸면 예전 캐시 삭제).
 */
const CACHE_VERSION = "v1.2.0";
const SHELL_CACHE = `whale-radar-shell-${CACHE_VERSION}`;
const RUNTIME_CACHE = `whale-radar-runtime-${CACHE_VERSION}`;

const SHELL_ASSETS = [
  "/",
  "/index.html",
  "/styles.css",
  "/app.js",
  "/manifest.webmanifest",
  "/privacy.html",
  "/icons/icon.svg",
  "/icons/icon-192.png",
  "/icons/icon-512.png",
  "/icons/icon-maskable-512.png",
  "/icons/apple-touch-icon.png",
];

self.addEventListener("install", (event) => {
  event.waitUntil(
    (async () => {
      const cache = await caches.open(SHELL_CACHE);
      // HTTP 캐시를 건너뛰고 최신 파일을 받아 둔다 (일부 파일이 없어도 설치 자체는 진행)
      await Promise.all(
        SHELL_ASSETS.map((url) =>
          cache.add(new Request(url, { cache: "reload" })).catch(() => null)
        )
      );
      await self.skipWaiting();
    })()
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    (async () => {
      const keys = await caches.keys();
      await Promise.all(
        keys
          .filter((k) => k !== SHELL_CACHE && k !== RUNTIME_CACHE)
          .map((k) => caches.delete(k))
      );
      await self.clients.claim();
    })()
  );
});

self.addEventListener("message", (event) => {
  if (event.data && event.data.type === "SKIP_WAITING") self.skipWaiting();
});

async function networkFirst(request, options = {}) {
  const cache = await caches.open(options.cacheName || RUNTIME_CACHE);
  try {
    const fresh = await fetch(request, options.init || {});
    if (fresh && fresh.ok) {
      cache.put(options.cacheKey || request, fresh.clone()).catch(() => {});
    }
    return fresh;
  } catch (err) {
    const cached = await cache.match(options.cacheKey || request, { ignoreSearch: true });
    if (cached) return cached;
    // 앱 셸 캐시에서도 찾아본다
    const shell = await caches.open(SHELL_CACHE);
    const s = await shell.match(options.fallbackUrl || request, { ignoreSearch: true });
    if (s) return s;
    if (options.fallbackUrl && options.fallbackUrl !== request.url) {
      const idx = await shell.match(options.fallbackUrl, { ignoreSearch: true });
      if (idx) return idx;
    }
    throw err;
  }
}

self.addEventListener("fetch", (event) => {
  const req = event.request;
  if (req.method !== "GET") return;

  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return; // 외부 요청은 건드리지 않는다

  // 1) API: 네트워크 우선, 실패 시 마지막 성공 응답 캐시
  if (url.pathname.startsWith("/api/")) {
    // /api/health 는 캐시하지 않는다
    if (url.pathname === "/api/health" || url.pathname.startsWith("/api/docs") || url.pathname.startsWith("/api/openapi")) {
      return;
    }
    event.respondWith(
      networkFirst(req, { cacheName: RUNTIME_CACHE, cacheKey: req }).catch(
        () =>
          new Response(JSON.stringify({ ok: false, error: "offline", offline: true }), {
            status: 503,
            headers: { "Content-Type": "application/json; charset=utf-8" },
          })
      )
    );
    return;
  }

  // 2) 페이지 이동(navigation): 네트워크 우선 → 실패 시 캐시된 index.html
  if (req.mode === "navigate") {
    event.respondWith(
      networkFirst(req, { cacheName: SHELL_CACHE, cacheKey: "/index.html", fallbackUrl: "/index.html" })
    );
    return;
  }

  // 3) 그 밖의 정적 파일: 네트워크 우선 → 실패 시 캐시
  event.respondWith(
    networkFirst(req, { cacheName: SHELL_CACHE, cacheKey: url.pathname }).catch(
      () => new Response("offline", { status: 503, headers: { "Content-Type": "text/plain; charset=utf-8" } })
    )
  );
});
