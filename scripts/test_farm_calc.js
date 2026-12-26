// Unit tests for the Farm / Operations tab helpers (scripts/farm_calc.js).
// Usage: node scripts/test_farm_calc.js
const assert = require('assert');
const F = require('./farm_calc.js');
let n = 0; const ok = (c, m) => { n++; assert.ok(c, m); };
const near = (a, b, m, eps = 1e-6) => ok(Math.abs(a - b) < eps, `${m}: ${a} vs ${b}`);

// constants match scripts/eto_daily.py
ok(F.C.KC === 0.95 && F.C.EFF === 0.85 && F.C.FRAC === 0.6 && F.C.CAP === 20 && F.C.LOOKBACK === 14, 'constants');

// --- rain credit (mirrors eto_daily.py)
const today = '2026-12-26';
const hist = {};
for (let k = 14; k >= 1; k--) hist[F.addDays(today, -k)] = { rain: 0, et0: 6 };
let rc = F.rainCredit(hist, today, 0);
near(rc.credit, 0, 'dry history -> no credit');
// live case 26 Dec: verification history
const live = { '2026-12-12': [0, 7.7], '2026-12-13': [0, 5.74], '2026-12-14': [38.6, 7.53], '2026-12-15': [0, 8.47], '2026-12-16': [0, 7.95], '2026-12-17': [0, 8.13], '2026-12-18': [43.6, 5.64], '2026-12-19': [0, 5.8], '2026-12-20': [0, 7.11], '2026-12-21': [0, 7.06], '2026-12-22': [38.2, 6.17], '2026-12-23': [0, 7.35], '2026-12-24': [0, 6.27], '2026-12-25': [22.2, 7.18] };
const H = Object.fromEntries(Object.entries(live).map(([d, [r, e]]) => [d, { rain: r, et0: e }]));
rc = F.rainCredit(H, today, 0.2);
near(rc.credit, 11.767, 'live credit matches eto_daily.py (11.78)', 1e-3);
// cap at 20
const big = Object.assign({}, H, { '2026-12-25': { rain: 60, et0: 5 } });
near(F.rainCredit(big, today, 0).credit, 20, 'credit capped at 20');
// yesterday missing -> unknown
const noY = Object.assign({}, H); delete noY['2026-12-25'];
ok(F.rainCredit(noY, today, 0).credit === null, 'yesterday missing -> credit unknown');
ok(F.rainCredit(H, today, null).credit === null, 'today rain missing -> credit unknown');
// older gap restarts at 0 (not unknown)
const gap = Object.assign({}, H); delete gap['2026-12-20'];
ok(F.rainCredit(gap, today, 0).credit !== null, 'older gap does not make credit unknown');

// --- irrigation
let ir = F.irrigation(9.25, 11.767);
near(ir.mm, 0, 'covered by rain'); ok(ir.status === 'full', 'status full');
ir = F.irrigation(6.4, 2.5);
near(ir.mm, Math.round((0.95 * 6.4 - 2.5) / 0.85 * 10) / 10, 'partial'); ok(ir.status === 'partial', 'status partial');
ir = F.irrigation(7.5, 0);
near(ir.mm, Math.round(7.5 * 0.95 / 0.85 * 10) / 10, 'needed'); ok(ir.status === 'none', 'status none');
ir = F.irrigation(7.5, null);
near(ir.mm, Math.round(7.5 * 0.95 / 0.85 * 10) / 10, 'rain missing -> full figure'); ok(ir.status === 'norain', 'status norain');

// --- 7-day outlook: credit carries forward, forecast rain never added
const ol = F.outlook([9.3, 6.4, 7.5, 7.1, 8.0, 7.7, 6.5], 11.3);
ok(ol.length === 7, '7 days');
near(ol[0].irr.mm, 0, 'today covered');
near(ol[1].creditBefore, 11.3 - 0.95 * 9.3, 'credit after today', 0.006);
near(ol[2].creditBefore, 0, 'credit used up');
ok(ol.slice(2).every(o => o.irr.status === 'none'), 'later days needed');
// credit only decreases
for (let i = 1; i < ol.length; i++) ok(ol[i].creditBefore <= ol[i - 1].creditBefore, 'credit never grows without measured rain');
const olU = F.outlook([5, 5], null);
ok(olU.every(o => o.irr.status === 'norain'), 'unknown credit stays unknown');

// --- cutting & drying
const dry = k => ({ d: F.addDays(today, k), rain: 0, tmax: 31, rh: 45, wind: 12, sun: 11 });
let cut = F.cutting([0, 1, 2, 3, 4].map(dry));
ok(cut[0].rate === 'good' && cut[0].stretch === 3, '3 dry days + fast drying -> good');
cut = F.cutting([dry(0), Object.assign(dry(1), { rain: 5 }), dry(2), dry(3)]);
ok(cut[0].rate === 'poor' && cut[0].wetIdx === 1, 'rain tomorrow (1 dry day) -> poor');
ok(cut[1].rate === 'poor' && cut[1].wetIdx === 0, 'rain on the day -> poor');
cut = F.cutting([dry(0), dry(1), Object.assign(dry(2), { rain: 3 }), dry(3)]);
ok(cut[0].rate === 'marginal' && cut[0].wetIdx === 2, 'rain in 2 days -> marginal');
const slow = k => ({ d: F.addDays(today, k), rain: 0, tmax: 19, rh: 74, wind: 3, sun: 3 });
cut = F.cutting([0, 1, 2].map(slow));
ok(cut[0].rate !== 'good', 'dry but slow drying is not good');
cut = F.cutting([Object.assign(dry(0), { rain: 0.5 }), dry(1), dry(2)]);
ok(cut[0].rate === 'good', 'trace rain < 1 mm counts as dry');

// --- baling
ok(F.balingHour({ rh: 55, temp: 18, dew: 9, rain: 0 }) === 'good', 'RH 55 good');
ok(F.balingHour({ rh: 30, temp: 25, dew: 5, rain: 0 }) === 'no', 'too dry');
ok(F.balingHour({ rh: 37, temp: 25, dew: 8, rain: 0 }) === 'marginal', 'RH 35-40 marginal');
ok(F.balingHour({ rh: 85, temp: 15, dew: 12, rain: 0 }) === 'no', 'too wet');
ok(F.balingHour({ rh: 75, temp: 15, dew: 10, rain: 0 }) === 'marginal', 'RH 70-80 marginal');
ok(F.balingHour({ rh: 60, temp: 14, dew: 13, rain: 0 }) === 'no', 'temp near dew point');
ok(F.balingHour({ rh: 55, temp: 18, dew: 9, rain: 0.4 }) === 'no', 'rain');
const hrs = [];
const push = (d, h, rh) => hrs.push({ t: `${d}T${String(h).padStart(2, '0')}:00`, rh, temp: 18, dew: 8, rain: 0 });
for (let h = 0; h < 24; h++) push('2026-12-26', h, h >= 21 || h < 9 ? 55 : 30);
for (let h = 0; h < 9; h++) push('2026-12-27', h, 55);
for (let h = 9; h < 24; h++) push('2026-12-27', h, h >= 21 ? 55 : 30);
let bw = F.balingWindows(hrs);
ok(bw.windows.length >= 2, 'windows found');
ok(bw.windows.some(w => w.startT === '2026-12-26T21:00' && w.endT === '2026-12-27T09:00' && w.cls === 'good'), 'overnight window crosses midnight: ' + JSON.stringify(bw.windows));
ok(bw.windows.every(w => w.n >= 2), 'short windows dropped');
ok(!bw.windows.some(w => +w.startT.slice(11, 13) >= 9 && +w.startT.slice(11, 13) < 18), 'no daytime windows');

// --- field risks
let r = F.fieldRisk([{ gust: 30, temp: 20 }, { gust: 45, temp: 36 }, { gust: 40, temp: 1.5 }]);
ok(r.gustHours === 2 && r.maxGust === 45, 'gusts >= 40 counted');
ok(r.heatHours === 1 && r.tmax === 36, 'heat >= 35');
ok(r.frost === true && r.tmin === 1.5, 'frost <= 2');
r = F.fieldRisk([{ gust: 39.9, temp: 34.9 }, { gust: 10, temp: 2.1 }]);
ok(r.gustHours === 0 && r.heatHours === 0 && r.frost === false, 'thresholds exclusive below');
r = F.fieldRisk([{ gust: null, temp: null }]);
ok(r.maxGust === null && r.frost === null, 'missing data');

console.log(`test_farm_calc: ${n} checks passed`);
