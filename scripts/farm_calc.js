/* Farm / Operations tab calculations (pure functions, no DOM). Used by index.html and scripts/test_farm_calc.js.
   Irrigation uses the same constants and rules as scripts/eto_daily.py (grass-reference FAO ET0). */
(function (root) {
  const C = { KC: 0.95, EFF: 0.85, FRAC: 0.6, CAP: 20, LOOKBACK: 14 };
  const num = v => typeof v === 'number' && isFinite(v);
  const r1 = (x, n = 1) => Math.round(x * 10 ** n) / 10 ** n;
  const addDays = (d, k) => { const x = new Date(d + 'T12:00:00Z'); x.setUTCDate(x.getUTCDate() + k); return x.toISOString().slice(0, 10); };

  /* hist: {d: {rain, et0}} measured station daily values for full days; todayRain: measured rain today so far (or null).
     Returns {credit, missing, days:[...]} ; credit null when yesterday's or today's rain is unknown. */
  function rainCredit(hist, today, todayRain) {
    let credit = 0; const days = [];
    for (let i = C.LOOKBACK; i >= 1; i--) {
      const d = addDays(today, -i), h = hist[d] || {};
      const r = num(h.rain) ? h.rain : null, e = num(h.et0) ? h.et0 : null;
      if (r === null || e === null) {
        if (i === 1) return { credit: null, missing: d, days };
        days.push({ d, rain: r, et0: e, credit: 0, gap: true }); credit = 0; continue;
      }
      credit = Math.min(C.CAP, Math.max(0, credit + C.FRAC * r - C.KC * e));
      days.push({ d, rain: r1(r), et0: r1(e, 2), credit: r1(credit, 2) });
    }
    if (!num(todayRain)) return { credit: null, missing: today, days };
    credit = Math.min(C.CAP, credit + C.FRAC * todayRain);
    return { credit, days, todayRain };
  }
  /* gross irrigation (mm) from forecast ET0 and credit (credit null = rain unknown -> full figure) */
  function irrigation(fcEt0, credit) {
    if (!num(fcEt0)) return null;
    const full = fcEt0 * C.KC / C.EFF;
    if (!num(credit)) return { mm: r1(full), status: 'norain', full: r1(full) };
    const mm = r1(Math.max(0, C.KC * fcEt0 - credit) / C.EFF);
    let status = credit <= 0 ? 'none' : (mm === 0 ? 'full' : 'partial');
    if (status === 'none' && mm === 0) status = 'full';
    return { mm, status, full: r1(full) };
  }
  /* 7-day outlook. fcEt0: array of forecast ET0 for today..today+6. Credit carries forward using forecast crop use
     (0.95 x forecast ET0); forecast rain is never added as credit. */
  function outlook(fcEt0, credit) {
    const out = []; let c = credit;
    for (let i = 0; i < fcEt0.length; i++) {
      const f = fcEt0[i];
      const ir = irrigation(f, c);
      out.push({ i, et0: f, creditBefore: num(c) ? r1(c, 2) : null, irr: ir });
      if (num(c) && num(f)) c = Math.min(C.CAP, Math.max(0, c - C.KC * f));
    }
    return out;
  }
  /* Cutting & drying. days: [{d, rain, tmax, rh, wind, sun}] (sun = sunshine hours or null, rh = mean RH %, wind km/h 2 m).
     Rain-free stretch: this day + next 2 days. */
  function cutting(days) {
    return days.map((x, i) => {
      const nxt = [days[i + 1], days[i + 2]];
      const rains = [x.rain, ...nxt.map(n => n ? n.rain : null)];
      const known = rains.filter(num);
      const wetIdx = rains.findIndex(v => num(v) && v >= 1);
      const stretch = wetIdx < 0 ? known.length : wetIdx;
      // drying power 0..1
      const tS = num(x.tmax) ? Math.max(0, Math.min(1, (x.tmax - 18) / 14)) : 0.5;
      const hS = num(x.rh) ? Math.max(0, Math.min(1, (75 - x.rh) / 35)) : 0.5;
      const wS = num(x.wind) ? Math.max(0, Math.min(1, x.wind / 15)) : 0.5;
      const sS = num(x.sun) ? Math.max(0, Math.min(1, x.sun / 10)) : 0.5;
      const power = 0.3 * tS + 0.3 * hS + 0.15 * wS + 0.25 * sS;
      let rate;
      if (wetIdx === 0 || (num(x.rain) && x.rain >= 1)) rate = 'poor';
      else if (stretch >= 3 && power >= 0.5) rate = 'good';
      else if (stretch >= 2 && power >= 0.35) rate = 'marginal';
      else if (stretch >= 3) rate = 'marginal';
      else rate = 'poor';
      if (wetIdx === 1 && rate === 'good') rate = 'marginal';
      return { d: x.d, rate, stretch, wetIdx, power: r1(power, 2), dryKnown: known.length };
    });
  }
  /* Baling & dew. hours: [{t:'YYYY-MM-DDTHH:MM', rh, temp, dew, rain, night}] sorted.
     Classes: good (RH 40-70, dew spread >= 2.5, dry), marginal (RH 35-40 or 70-80, or spread 1.5-2.5), no otherwise.
     Only evening/night/early morning hours (18:00-09:00) are baling hours. */
  function balingHour(h) {
    if (num(h.rain) && h.rain >= 0.1) return 'no';
    if (!num(h.rh)) return 'na';
    const spread = num(h.temp) && num(h.dew) ? h.temp - h.dew : null;
    if (h.rh < 35 || h.rh > 80) return 'no';
    if (spread !== null && spread < 1.5) return 'no';
    if (h.rh < 40 || h.rh > 70 || (spread !== null && spread < 2.5)) return 'marginal';
    return 'good';
  }
  function balingWindows(hours) {
    const hs = hours.map(h => ({ ...h, cls: balingHour(h), hr: +h.t.slice(11, 13) }));
    const wins = []; let cur = null;
    for (const h of hs) {
      const balingTime = h.hr >= 18 || h.hr < 9;
      const ok = balingTime && (h.cls === 'good' || h.cls === 'marginal');
      if (ok && cur && cur.cls === h.cls && cur.endT === h.t) { cur.endT = addHour(h.t); cur.n++; cur.rh.push(h.rh); }
      else { if (cur) wins.push(cur); cur = ok ? { startT: h.t, endT: addHour(h.t), cls: h.cls, n: 1, rh: [h.rh] } : null; }
    }
    if (cur) wins.push(cur);
    return { hours: hs, windows: wins.filter(w => w.n >= 2) };
  }
  function addHour(t) { const d = new Date(t + ':00Z'); d.setUTCHours(d.getUTCHours() + 1); return d.toISOString().slice(0, 16); }
  /* Field risks per day: hours [{t, gust, temp, rain}] -> {gustHours, maxGust, heatHours, tmax, frost, tmin} */
  function fieldRisk(hours) {
    const g = hours.map(h => h.gust).filter(num), tp = hours.map(h => h.temp).filter(num);
    return {
      gustHours: g.filter(v => v >= 40).length, maxGust: g.length ? Math.max(...g) : null,
      heatHours: tp.filter(v => v >= 35).length, tmax: tp.length ? Math.max(...tp) : null,
      tmin: tp.length ? Math.min(...tp) : null, frost: tp.length ? Math.min(...tp) <= 2 : null
    };
  }
  const api = { C, addDays, rainCredit, irrigation, outlook, cutting, balingHour, balingWindows, fieldRisk };
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  root.SVFarm = api;
})(typeof window !== 'undefined' ? window : globalThis);
