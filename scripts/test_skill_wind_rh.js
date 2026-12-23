#!/usr/bin/env node
// Offline test of redesign/skill.js wind & RH bias correction, calm-hour lock, bounds, and backward compatibility.
const fs = require('fs');
const vm = require('vm');
const assert = require('assert');
const path = require('path');

const skillPath = path.resolve(__dirname, '../../redesign/skill.js');
const skillSrc = fs.readFileSync(skillPath, 'utf8');
const W2M = 4.87 / Math.log(67.8 * 10 - 5.42);
const MODELS = ['ecmwf_ifs025', 'gfs_seamless', 'icon_seamless', 'gem_seamless', 'best_match'];

function loadSkill(skObj) {
  const store = skObj ? { svSkill: JSON.stringify(skObj) } : {};
  const noteEl = { hidden: true, textContent: '' };
  const ctx = {
    window: {},
    document: { getElementById: id => id === 'skNote' ? noteEl : null, addEventListener: () => {} },
    localStorage: { getItem: k => store[k] || null, setItem: (k, v) => { store[k] = v; } },
    setTimeout: () => {},
    Math, JSON, Object, Array, Number, String, isFinite,
  };
  ctx.window = ctx;
  ctx.window.addEventListener = () => {};
  vm.runInNewContext(skillSrc, ctx);
  ctx._noteEl = noteEl;
  return ctx;
}

// 1. Backward compatibility: old svSkill JSON without mcorr / wind / RH fields
{
  const oldSk = {
    n: 30,
    weights: { tmax: { ecmwf_ifs025: 0.2 }, tmin: { ecmwf_ifs025: 0.2 }, rain: { ecmwf_ifs025: 0.2 } },
    corr: { tmax: 1.5, tmin: -1.0 },
  };
  const ctx = loadSkill(oldSk);
  const D = { ecmwf_ifs025: { '2026-12-24': { tmax: 28, tmin: 14, rain: 0, wind: 20 } } };
  const r = { d: '2026-12-24', tx: [28], tn: [14], rn: [0], wi: [20], rMed7: 0 };
  ctx.svSkillApply([r], D, ['ecmwf_ifs025']);
  assert.strictEqual(r.wi[0], 20, 'old skill must leave daily wind untouched');
  assert.ok(Math.abs(r.txB - 29.5) < 1e-6, 'old skill still corrects tmax');
  ctx.SVR = [r];
  const out = Array.from({ length: 24 }, (_, h) => ({
    H: String(h).padStart(2, '0') + ':00', t: [14 + h * 0.5], fl: 14 + h * 0.5,
    w: 12, wm: [12], rh: 55, rhm: [55],
  }));
  out.models = ['ecmwf_ifs025'];
  ctx.svSkillHours('2026-12-24', out);
  assert.strictEqual(out[12].w, 12, 'old skill must leave hourly wind untouched');
  assert.strictEqual(out[12].rh, 55, 'old skill must leave hourly RH untouched');
  ctx.svSkillNote();
  assert.strictEqual(ctx._noteEl.hidden, false);
  assert.ok(!ctx._noteEl.textContent.includes('max wind'), 'old skill note omits wind');
}

// 2. Active wind + RH per-model corrections, calm-hour protection, physical bounds
{
  const sk = {
    n: 30,
    weights: {
      tmax: { ecmwf_ifs025: 0.5, gfs_seamless: 0.5 },
      tmin: { ecmwf_ifs025: 0.5, gfs_seamless: 0.5 },
      rain: { ecmwf_ifs025: 0.5, gfs_seamless: 0.5 },
      wmean: { ecmwf_ifs025: 0.6, gfs_seamless: 0.4 },
      wmax: { ecmwf_ifs025: 0.6, gfs_seamless: 0.4 },
      rh: { ecmwf_ifs025: 0.6, gfs_seamless: 0.4 },
    },
    corr: { tmax: 1.0, tmin: -0.5, wmean: 1.2, wmax: 3.6, rh: -1.0 },
    mcorr: {
      wmean: { ecmwf_ifs025: 2.0, gfs_seamless: 0.0 },
      wmax: { ecmwf_ifs025: 4.0, gfs_seamless: -2.0 },
      rh: { ecmwf_ifs025: -3.0, gfs_seamless: 12.0 },
    },
  };
  const ctx = loadSkill(sk);
  const D = {
    ecmwf_ifs025: { '2026-12-24': { tmax: 28, tmin: 14, rain: 0, wind: 15 } },
    gfs_seamless: { '2026-12-24': { tmax: 29, tmin: 13, rain: 0, wind: 25 } },
  };
  const r = { d: '2026-12-24', tx: [28, 29], tn: [14, 13], rn: [0, 0], wi: [15, 25], rMed7: 0 };
  ctx.svSkillApply([r], D, ['ecmwf_ifs025', 'gfs_seamless']);
  // ECMWF wind increases by 4.0/W2M (~+5.35), GFS wind decreases by -2.0/W2M (~-2.67)
  assert.ok(r.wi[0] > 20 && r.wi[0] < 21, `ECMWF wind should increase to ~20.35, got ${r.wi[0]}`);
  assert.ok(r.wi[1] > 22 && r.wi[1] < 23, `GFS wind should decrease to ~22.33, got ${r.wi[1]}`);
  assert.ok(r.wiB > 20, `r.wiB should be set, got ${r.wiB}`);

  // Hourly checks: calm hour (2 km/h at 2 m = 2.67 at 10 m) MUST stay untouched!
  ctx.SVR = [r];
  const out = Array.from({ length: 24 }, (_, h) => {
    const w10 = h < 6 ? 2.0 / W2M : (h < 12 ? 6.0 / W2M : 14.0 / W2M);
    return {
      H: String(h).padStart(2, '0') + ':00',
      t: [14 + h * 0.5, 14 + h * 0.5], fl: 14 + h * 0.5,
      w: w10, wm: [w10, w10],
      rh: h === 0 ? 96 : (h === 1 ? 2 : 60),
      rhm: h === 0 ? [98, 95] : (h === 1 ? [1, 1] : [60, 45]),
    };
  });
  out.models = ['ecmwf_ifs025', 'gfs_seamless'];
  ctx.svSkillHours('2026-12-24', out);
  // Calm hour untouched
  assert.ok(Math.abs(out[2].w * W2M - 2.0) < 1e-6, `calm hour distorted: ${out[2].w * W2M}`);
  // Windy hour (>= 12 km/h at 2 m) uses wmax blend: 0.6*(14+4) + 0.4*(14-2) = 15.6 km/h at 2 m
  assert.ok(Math.abs(out[15].w * W2M - 15.6) < 0.05, `windy hour expected ~15.6, got ${out[15].w * W2M}`);
  // RH clamped to [0, 100]
  assert.ok(out[0].rh <= 100 && out[0].rh >= 0, `RH upper clamp failed: ${out[0].rh}`);
  assert.ok(out[1].rh <= 100 && out[1].rh >= 0, `RH lower clamp failed: ${out[1].rh}`);
  // Normal hour RH: 0.6*(60-3) + 0.4*(45+12) = 57.0%
  assert.ok(Math.abs(out[12].rh - 57.0) < 0.05, `RH expected 57.0, got ${out[12].rh}`);
  // Note includes wind & RH
  ctx.svSkillNote();
  assert.ok(ctx._noteEl.textContent.includes('max wind') && ctx._noteEl.textContent.includes('RH'), ctx._noteEl.textContent);
}

// 3. Wind never drops below 0 even with huge negative correction
{
  const sk = {
    n: 30,
    weights: { tmax: { ecmwf_ifs025: 1 }, tmin: { ecmwf_ifs025: 1 }, rain: { ecmwf_ifs025: 1 }, wmean: { ecmwf_ifs025: 1 }, wmax: { ecmwf_ifs025: 1 }, rh: { ecmwf_ifs025: 1 } },
    corr: { tmax: 0, tmin: 0, wmean: -6, wmax: -10, rh: -20 },
    mcorr: { wmean: { ecmwf_ifs025: -6 }, wmax: { ecmwf_ifs025: -10 }, rh: { ecmwf_ifs025: -20 } },
  };
  const ctx = loadSkill(sk);
  const D = { ecmwf_ifs025: { '2026-12-24': { tmax: 20, tmin: 10, rain: 0, wind: 2 } } };
  const r = { d: '2026-12-24', tx: [20], tn: [10], rn: [0], wi: [2], rMed7: 0 };
  ctx.svSkillApply([r], D, ['ecmwf_ifs025']);
  assert.strictEqual(r.wi[0], 0, 'daily wind must clamp at 0');
  assert.strictEqual(r.wiB, 0, 'daily wind blend must clamp at 0');
}

console.log('skill_wind_rh: all checks passed');
