#!/usr/bin/env node
/**
 * TubeMap Travel - Playwright Headless Browser E2E Smoke Test
 *
 * 사용법:
 *   node scripts/e2e_browser_test.mjs                  # 로컬 정적 서버 띄워서 검증 (CI 배포 전 게이트)
 *   node scripts/e2e_browser_test.mjs --url https://bywalk.github.io/tubemap/  # 라이브 사이트 검증
 */

import http from 'http';
import fs from 'fs';
import path from 'path';
import { fileURLToPath } from 'url';
import { chromium } from 'playwright';

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const ROOT_DIR = path.dirname(__dirname);

const MIME_TYPES = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'application/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.png': 'image/png',
  '.jpg': 'image/jpeg',
  '.svg': 'image/svg+xml',
  '.ico': 'image/x-icon',
};

function startLocalServer(port = 8765) {
  return new Promise((resolve) => {
    const server = http.createServer((req, res) => {
      const cleanUrl = (req.url || '/').split('?')[0];
      let filePath = path.join(ROOT_DIR, cleanUrl === '/' ? 'index.html' : cleanUrl);
      if (!fs.existsSync(filePath) || fs.statSync(filePath).isDirectory()) {
        res.writeHead(404);
        res.end('Not Found');
        return;
      }
      const ext = path.extname(filePath).toLowerCase();
      res.writeHead(200, { 'Content-Type': MIME_TYPES[ext] || 'application/octet-stream' });
      fs.createReadStream(filePath).pipe(res);
    });
    server.listen(port, '127.0.0.1', () => resolve(server));
  });
}

function assert(cond, msg) {
  if (!cond) {
    throw new Error(`❌ E2E ASSERTION FAILED: ${msg}`);
  }
}

async function run() {
  const urlArgIdx = process.argv.indexOf('--url');
  const externalUrl = urlArgIdx !== -1 ? process.argv[urlArgIdx + 1] : null;

  let server = null;
  let targetUrl = externalUrl;
  if (!targetUrl) {
    server = await startLocalServer(8765);
    targetUrl = 'http://127.0.0.1:8765/';
  }

  console.log(`🌐 E2E 브라우저 스모크 테스트 시작: ${targetUrl}`);
  const browser = await chromium.launch({ headless: true });

  try {
    const context = await browser.newContext({ viewport: { width: 1440, height: 900 } });
    const page = await context.newPage();

    const pageErrors = [];
    const consoleErrors = [];
    page.on('pageerror', (err) => pageErrors.push(err.message));
    page.on('console', (msg) => {
      if (msg.type() === 'error') {
        const txt = msg.text();
        // 외부 분석/타일 네트워크 노이즈 제외, 앱 자체 오류만 집계
        if (!txt.includes('umami.is') && !txt.includes('Failed to load resource')) {
          consoleErrors.push(txt);
        }
      }
    });

    // 1. 초기 로딩 검증 (신규 방문자)
    await page.goto(targetUrl, { waitUntil: 'domcontentloaded', timeout: 30000 });
    await page.waitForSelector('.video-card', { timeout: 15000 });
    await page.waitForSelector('.leaflet-container', { timeout: 15000 });

    const stats = await page.evaluate(() => {
      const cards = Array.from(document.querySelectorAll('.video-card'));
      const emptyTitles = cards.filter((c) => !(c.querySelector('.video-card-title')?.textContent || '').trim()).length;
      const pins = document.querySelectorAll('.leaflet-marker-icon').length;
      const totalLoaded = typeof travelVideos !== 'undefined' ? travelVideos.length : 0;
      const userStateSize = (localStorage.getItem('tubemap_user_state_v1') || '').length;
      return { cardCount: cards.length, emptyTitles, pins, totalLoaded, userStateSize };
    });

    console.log('   [1/4] 초기 렌더링:', JSON.stringify(stats));
    assert(stats.totalLoaded >= 1000, `travelVideos 개수 비정상: ${stats.totalLoaded}`);
    assert(stats.cardCount === 20, `1페이지 카드 수 비정상: ${stats.cardCount}`);
    assert(stats.emptyTitles === 0, `1페이지에 빈 제목 카드 발견: ${stats.emptyTitles}`);
    assert(stats.pins > 0, `지도 마커/클러스터 미표시: ${stats.pins}`);
    assert(stats.userStateSize < 10000, `localStorage 용량 비정상: ${stats.userStateSize}`);

    // 2. 검색, 영상 모달, 다크모드, 찜하기 상호작용 검증
    await page.fill('#searchInput', '빠니보틀');
    await page.waitForTimeout(300);
    const searchCards = await page.locator('.video-card').count();
    assert(searchCards > 0, '빠니보틀 검색 결과 없음');

    await page.locator('.video-card .video-thumb-wrapper').first().click();
    await page.waitForSelector('#videoModal.active', { timeout: 5000 });
    const modalTitle = await page.locator('#modalVideoTitle').textContent();
    assert(modalTitle && modalTitle.trim().length > 0, '영상 모달 제목이 비어있음');
    await page.click('#closeVideoModalBtn');
    await page.waitForTimeout(200);

    await page.click('#themeToggleBtn');
    const themeAfter = await page.evaluate(() => document.documentElement.getAttribute('data-theme'));
    assert(themeAfter === 'dark' || themeAfter === 'light', `테마 토글 실패: ${themeAfter}`);

    await page.locator('.video-card .card-icon-btn').first().click();
    const myMapCount = await page.locator('#myMapTabCount').textContent();
    assert(Number(myMapCount) >= 1, `찜하기 카운트 미반영: ${myMapCount}`);
    console.log(`   [2/4] UI 상호작용 통과 (검색 ${searchCards}건, 모달 OK, 테마 ${themeAfter}, 찜 ${myMapCount}건)`);

    // 3. 구버전 대용량 localStorage(v7/v8)가 남아있는 기존 방문자 회귀 테스트
    await page.evaluate(() => {
      localStorage.removeItem('tubemap_user_state_v1');
      const fakeBigPad = 'X'.repeat(1500000); // ~3MB in UTF-16
      localStorage.setItem(
        'tubemap_travel_videos_k_creators_v7',
        JSON.stringify([
          { id: 'custom-e2e-1', youtubeId: 'dQw4w9WgXcQ', creator: 'E2E', title: '테스트 스팟', country: '일본', city: '도쿄', locationName: '시부야', lat: 35.65, lng: 139.7, bookmarked: true },
        ])
      );
      localStorage.setItem('tubemap_travel_videos_k_creators_v6', fakeBigPad);
    });

    await page.reload({ waitUntil: 'domcontentloaded', timeout: 30000 });
    await page.waitForSelector('.video-card', { timeout: 15000 });

    const migrationCheck = await page.evaluate(() => {
      const legacyLeft = ['v8', 'v7', 'v6', 'v5', 'v4', 'v3'].filter(
        (v) => localStorage.getItem(`tubemap_travel_videos_k_creators_${v}`) !== null
      );
      const customExists = travelVideos.some((v) => v.id === 'custom-e2e-1' && v.bookmarked);
      const deltaSize = (localStorage.getItem('tubemap_user_state_v1') || '').length;
      return { legacyLeft, customExists, deltaSize, total: travelVideos.length };
    });

    console.log('   [3/4] 기존 방문자 localStorage 마이그레이션:', JSON.stringify(migrationCheck));
    assert(migrationCheck.legacyLeft.length === 0, `구버전 키 미정리: ${migrationCheck.legacyLeft}`);
    assert(migrationCheck.customExists, '마이그레이션 중 커스텀/찜 데이터 유실');
    assert(migrationCheck.deltaSize < 10000, `마이그레이션 후 용량 초과: ${migrationCheck.deltaSize}`);

    // 4. 콘솔 및 런타임 오류 0건 확인
    assert(pageErrors.length === 0, `Uncaught pageerror 발생:\n${pageErrors.join('\n')}`);
    assert(consoleErrors.length === 0, `Console error 발생:\n${consoleErrors.join('\n')}`);
    console.log('   [4/4] 런타임/콘솔 에러 0건 확인 완료!');
    console.log('🎉 E2E 브라우저 스모크 테스트 전체 통과!');
  } finally {
    await browser.close();
    if (server) server.close();
  }
}

run().catch((err) => {
  console.error(err);
  process.exit(1);
});
