import http from 'k6/http';
import { sleep, check, group } from 'k6';
import { Counter, Rate, Trend } from 'k6/metrics';

// ─────────────────────────────────────────────
// CONFIG (CLI ENV)
// ─────────────────────────────────────────────
const BASE_URL = __ENV.BASE_URL || 'https://rica-design.mau.ninja/secret_url_to_start_testing_g';
const PROFILE  = __ENV.PROFILE || 'quick';   // quick | ramp | stress | spike
const MAX_VUS  = Number(__ENV.VUS) || 100;
const DURATION = __ENV.DURATION || '2m';

// ─────────────────────────────────────────────
// CUSTOM METRICS
// ─────────────────────────────────────────────
const errorCount   = new Counter('errors');
const errorRate    = new Rate('error_rate');
const pageLoadTime = new Trend('page_load_time', true);

// ─────────────────────────────────────────────
// LOAD PROFILES
// ─────────────────────────────────────────────
function getStages() {
  switch (PROFILE) {

    case 'quick':
      return [
        { duration: '30s', target: MAX_VUS },
        { duration: DURATION, target: MAX_VUS },
        { duration: '30s', target: 0 },
      ];

    case 'ramp':
      return [
        { duration: '1m', target: MAX_VUS / 2 },
        { duration: '2m', target: MAX_VUS },
        { duration: '1m', target: 0 },
      ];

    case 'stress':
      return [
        { duration: '2m', target: MAX_VUS },
        { duration: '3m', target: MAX_VUS },
        { duration: '1m', target: 0 },
      ];

    case 'spike':
      return [
        { duration: '30s', target: MAX_VUS },
        { duration: '1m', target: MAX_VUS * 2 },
        { duration: '30s', target: 0 },
      ];

    default:
      return [
        { duration: '30s', target: MAX_VUS },
        { duration: DURATION, target: MAX_VUS },
        { duration: '30s', target: 0 },
      ];
  }
}

// ─────────────────────────────────────────────
// OPTIONS
// ─────────────────────────────────────────────
export const options = {
  stages: getStages(),

  thresholds: {
    http_req_duration: ['p(95)<3000'],
    http_req_failed: ['rate<0.05'],
    error_rate: ['rate<0.05'],
    page_load_time: ['p(95)<3000'],
  },
};

// ─────────────────────────────────────────────
// HELPERS
// ─────────────────────────────────────────────
function randomSleep() {
  sleep(Math.random() * 2 + 1); // 1–3 seconds
}

// ─────────────────────────────────────────────
// MAIN LOAD TEST
// ─────────────────────────────────────────────
export default function () {

  // ── Homepage ──────────────────────────────
  group('Homepage', () => {
    const start = Date.now();
    const res = http.get(BASE_URL);

    pageLoadTime.add(Date.now() - start);

    const ok = check(res, {
      'status 200': (r) => r.status === 200,
      '< 3s': (r) => r.timings.duration < 3000,
    });

    errorRate.add(!ok);
    if (!ok) errorCount.add(1);
  });

  randomSleep();

  // ── Random Traffic (simulate many users) ──
  const variations = ['', '?v=1', '?v=2', '?v=3', '?v=4'];
  const randomPath = variations[Math.floor(Math.random() * variations.length)];

  group('Random Traffic', () => {
    const res = http.get(`${BASE_URL}${randomPath}`);

    const ok = check(res, {
      'status ok': (r) => r.status >= 200 && r.status < 400,
    });

    errorRate.add(!ok);
    if (!ok) errorCount.add(1);
  });

  randomSleep();
}

// ─────────────────────────────────────────────
// SETUP
// ─────────────────────────────────────────────
export function setup() {
  console.log(`🚀 Running ${PROFILE} test`);
  console.log(`👥 VUs: ${MAX_VUS}`);
  console.log(`⏱ Duration: ${DURATION}`);
  console.log(`🌐 Target: ${BASE_URL}`);

  const res = http.get(BASE_URL);
  if (res.status !== 200) {
    throw new Error(`❌ Site down: ${res.status}`);
  }

  console.log('✅ Site is reachable');
}

// ─────────────────────────────────────────────
// TEARDOWN
// ─────────────────────────────────────────────
export function teardown() {
  console.log('✅ Test complete');
}