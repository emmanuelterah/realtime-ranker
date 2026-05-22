// k6 load test for cluster environments (locally use scripts/loadtest.py).
//   k6 run -e BASE_URL=https://ranker.example.com scripts/loadtest.js

import http from 'k6/http';
import { check } from 'k6';

export const options = {
  scenarios: {
    steady: {
      executor: 'constant-arrival-rate',
      rate: Number(__ENV.RPS || 200),
      timeUnit: '1s',
      duration: __ENV.DURATION || '30s',
      preAllocatedVUs: 50,
      maxVUs: 400,
    },
  },
  thresholds: {
    http_req_duration: ['p(99)<50'],
    http_req_failed: ['rate<0.01'],
  },
};

const BASE_URL = __ENV.BASE_URL || 'http://localhost:8000';
const USERS = Array.from({ length: 200 }, (_, i) => `u_${String(i).padStart(6, '0')}`);
const SURFACES = ['home_feed', 'search', 'item_page'];

export default function () {
  const payload = JSON.stringify({
    user_id: USERS[Math.floor(Math.random() * USERS.length)],
    k: 10,
    context: {
      surface: SURFACES[Math.floor(Math.random() * SURFACES.length)],
      locale: 'en-US',
      device: 'mobile',
    },
  });

  const res = http.post(`${BASE_URL}/v1/recommend`, payload, {
    headers: { 'Content-Type': 'application/json' },
    tags: { endpoint: 'recommend' },
  });

  check(res, { 'status is 200': (r) => r.status === 200 });
}
