/* Farm / Operations tab (preview): alfalfa irrigation & water balance, cutting & drying, baling & dew, field risks + SMN radar.
   Data: Open-Meteo forecast (5 app models, median), private station series + verification history via svFetchPriv. */
(function () {
  const F = window.SVFarm; if (!F) return;
  const MODELS = ['ecmwf_ifs025', 'gfs_seamless', 'icon_seamless', 'gem_seamless', 'best_match'];
  const W2M = 4.87 / Math.log(67.8 * 10 - 5.42);
  const ES = () => window.SV_LANG === 'es';
  const L = (en, es) => ES() ? es : en;
  const num = v => typeof v === 'number' && isFinite(v);
  const median = a => { a = a.filter(num).sort((x, y) => x - y); if (!a.length) return null; const m = a.length >> 1; return a.length % 2 ? a[m] : (a[m - 1] + a[m]) / 2; };
  const fmt = (v, d = 1) => !num(v) ? '—' : (ES() ? v.toFixed(d).replace('.', ',') : v.toFixed(d));
  const esc = s => String(s ?? '').replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
  const nowART = () => new Date(Date.now() - 3 * 3600e3);
  const todayART = () => nowART().toISOString().slice(0, 10);
  const dlabel = d => { const x = new Date(d + 'T12:00:00Z'); const dw = ES() ? ['dom', 'lun', 'mar', 'mié', 'jue', 'vie', 'sáb'] : ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat']; return `${dw[x.getUTCDay()]} ${x.getUTCDate()}`; };
  let LANG = false, FC = null, SER = null, VER = null, STN = null, loading = null, lastErr = null;

  async function getJSON(url) { const r = await fetch(url); if (!r.ok) throw new Error('HTTP ' + r.status); return r.json(); }
  async function priv(name) { try { if (!window.svFetchPriv) return null; const r = await Promise.race([svFetchPriv(name, 'about:blank'), new Promise(res => setTimeout(() => res(null), 15000))]); return r && r.ok ? await r.json() : null; } catch (e) { return null; } }
  async function loadData() {
    if (loading) return loading;
    loading = (async () => {
      const q = `https://api.open-meteo.com/v1/forecast?latitude=-31.8506&longitude=-65.4294&timezone=America%2FArgentina%2FBuenos_Aires&forecast_days=9&past_days=1&wind_speed_unit=kmh&models=${MODELS.join(',')}` +
        '&hourly=et0_fao_evapotranspiration,temperature_2m,relative_humidity_2m,dew_point_2m,precipitation,wind_speed_10m,wind_gusts_10m,sunshine_duration,cloud_cover';
      try { FC = await getJSON(q); lastErr = null; } catch (e) { lastErr = e.message; }
      [SER, VER, STN] = await Promise.all([priv('stationSeries'), priv('verification'), priv('station')]);
    })();
    try { await loading; } finally { loading = null; }
  }
  /* median across models of an hourly variable at index i */
  function hmed(v, i) { const h = FC.hourly; return median(MODELS.map(m => h[`${v}_${m}`] ? h[`${v}_${m}`][i] : (h[v] ? h[v][i] : null))); }
  function hourIndex() { const T = FC.hourly.time, ix = {}; T.forEach((t, i) => ix[t] = i); return ix; }
  /* local day D totals: hours D 01:00 .. D+1 00:00 for rain/ET0 (preceding-hour convention) */
  function dayHours(d, preceding) {
    const ix = hourIndex(), out = [];
    for (let h = 0; h < 24; h++) {
      let key;
      if (preceding) { const x = new Date(d + 'T00:00:00Z'); x.setUTCHours(h + 1); key = x.toISOString().slice(0, 16); }
      else key = `${d}T${String(h).padStart(2, '0')}:00`;
      if (key in ix) out.push(ix[key]);
    }
    return out;
  }
  function fcDay(d) {
    const ids = dayHours(d, true), all = dayHours(d, false);
    const per = MODELS.map(m => { const c = FC.hourly[`et0_fao_evapotranspiration_${m}`]; if (!c || ids.length < 24) return null; const v = ids.map(i => c[i]); return v.every(num) ? v.reduce((a, b) => a + b, 0) : null; });
    const sum = v => { const vals = ids.map(i => hmed(v, i)); return vals.length >= 24 && vals.every(num) ? vals.reduce((a, b) => a + b, 0) : null; };
    const mean = (v, conv = 1) => { const vals = all.map(i => hmed(v, i)).filter(num); return vals.length ? vals.reduce((a, b) => a + b, 0) / vals.length * conv : null; };
    const mx = v => { const vals = all.map(i => hmed(v, i)).filter(num); return vals.length ? Math.max(...vals) : null; };
    const mn = v => { const vals = all.map(i => hmed(v, i)).filter(num); return vals.length ? Math.min(...vals) : null; };
    const sun = ids.map(i => hmed('sunshine_duration', i)).filter(num);
    return { d, et0: median(per), rain: sum('precipitation'), tmax: mx('temperature_2m'), tmin: mn('temperature_2m'), rh: mean('relative_humidity_2m'),
      wind: mean('wind_speed_10m', W2M), sun: sun.length >= 24 ? sun.reduce((a, b) => a + b, 0) / 3600 : null };
  }
  /* station daily history from station series (last ~7 days) + verification history (older days) */
  function stationDaily() {
    const H = {};
    const V = VER && Array.isArray(VER.days) ? VER.days : [];
    for (const r of V) { const o = r.o || {}; if (num(o.rain) || num(o.et0)) H[r.d] = { rain: num(o.rain) ? o.rain : null, et0: num(o.et0) ? o.et0 : null, src: 'verification' }; }
    if (SER && SER.h) {
      const h = SER.h, by = {};
      for (let i = 0; i < h.n; i++) {
        const t = new Date(h.t0 + i * h.step - 3 * 3600e3).toISOString(); const d = t.slice(0, 10);
        const b = by[d] = by[d] || { n: 0, rain: 0, rn: 0, et: null };
        if (!num(h.v.t[i])) continue;
        b.n++; if (num(h.v.r[i])) { b.rain += h.v.r[i]; b.rn++; }
        if (num(h.v.e0[i])) b.et = b.et === null ? h.v.e0[i] : Math.max(b.et, h.v.e0[i]);
      }
      /* series fills only what verification lacks, so past days use the same device daily values as the 08:00 alert */
      for (const d in by) { const b = by[d]; if (b.n < 22) continue; const o = H[d] || {};
        H[d] = { rain: num(o.rain) ? o.rain : (b.rn ? b.rain : null), et0: num(o.et0) ? o.et0 : b.et, src: num(o.rain) && num(o.et0) ? 'verification' : 'series' }; }
    }
    return H;
  }
  function todayRain(today) {
    if (!SER || !SER.h) return null;
    try { const o = new Date(STN && STN.observed); if (!STN || isNaN(o) || new Date(o.getTime() - 3 * 3600e3).toISOString().slice(0, 10) !== today || Date.now() - o.getTime() > 3 * 3600e3) return null; } catch (e) { return null; }
    const h = SER.h; let s = 0, n = 0;
    for (let i = 0; i < h.n; i++) { const d = new Date(h.t0 + i * h.step - 3 * 3600e3).toISOString().slice(0, 10); if (d === today && num(h.v.r[i])) { s += h.v.r[i]; n++; } }
    return n ? s : null;
  }
  const statusTxt = st => st === 'full' ? L('No irrigation needed (enough rain)', 'No hace falta regar (lluvia suficiente)') : st === 'partial' ? L('Rain deducted', 'Lluvia descontada') : st === 'norain' ? L('Rain data missing', 'Faltan datos de lluvia') : L('Irrigation needed', 'Hace falta regar');
  const statusCls = st => st === 'full' ? 'covered' : st === 'partial' ? 'partial' : st === 'norain' ? 'marg' : 'needed';

  function render() {
    const B = document.getElementById('farmBody'); if (!B) return;
    if (!FC) { const TL = document.getElementById('farmTail'); if (TL) TL.innerHTML = ''; B.innerHTML = `<section class="box"><p>${L('Forecast unavailable', 'Pronóstico no disponible')}${lastErr ? ' (' + esc(lastErr) + ')' : ''}</p></section>`; return; }
    const today = todayART();
    const days = [...Array(8)].map((_, k) => fcDay(F.addDays(today, k)));
    const H = stationDaily();
    const tr = todayRain(today);
    const rc = F.rainCredit(H, today, tr);
    const credit = rc.credit;
    const t0 = days[0];
    const irr = F.irrigation(t0.et0, credit);
    let h = '';
    // ---- 1. irrigation
    h += `<section class="box"><h2>💧 ${L('Alfalfa irrigation & water balance', 'Riego de alfalfa y balance hídrico')} <small>${dlabel(today)} · ART</small></h2>`;
    if (irr) {
      const cls = irr.status === 'full' ? 'main' : 'need';
      h += `<div class="fm-hero"><div class="fm-kpi ${cls}"><div class="k">${L('Alfalfa irrigation today', 'Riego de alfalfa hoy')}</div><div class="v">${irr.status === 'full' ? L('None', 'Nada') : fmt(irr.mm) + ' mm'}</div><div class="s"><span class="fm-badge ${statusCls(irr.status)}">${statusTxt(irr.status)}</span></div></div>`;
      h += `<div class="fm-kpi"><div class="k">${L('Forecast ET0 today', 'ET0 pronosticada hoy')}</div><div class="v">${fmt(t0.et0)} mm</div><div class="s">${L('crop use', 'uso del cultivo')} ${fmt(0.95 * t0.et0)} mm</div></div>`;
      h += `<div class="fm-kpi"><div class="k">${L('Rain credit left', 'Crédito de lluvia disponible')}</div><div class="v">${num(credit) ? fmt(credit) + ' mm' : '—'}</div><div class="s">${L('60% of measured rain, max 20 mm', '60% de la lluvia medida, máx. 20 mm')}${num(tr) ? ' · ' + L('rain today', 'lluvia hoy') + ' ' + fmt(tr) + ' mm' : ''}</div></div></div>`;
      if (irr.status !== 'full') h += `<p class="fm-note">${L('Full amount without rain credit', 'Cantidad completa sin crédito de lluvia')}: ${fmt(irr.full)} mm.</p>`;
    } else h += `<p>${L('Forecast ET0 unavailable', 'ET0 pronosticada no disponible')}</p>`;
    // outlook
    const ol = F.outlook(days.slice(0, 7).map(x => x.et0), credit);
    h += `<div class="fm-sub">${L('7-day irrigation outlook', 'Pronóstico de riego a 7 días')}</div><table class="fm-tbl"><thead><tr><th>${L('Day', 'Día')}</th><th>${L('Forecast ET0', 'ET0 pron.')}</th><th>${L('Credit', 'Crédito')}</th><th>${L('Irrigation', 'Riego')}</th><th class="l">${L('Status', 'Estado')}</th></tr></thead><tbody>`;
    ol.forEach((o, k) => {
      const st = o.irr ? o.irr.status : null;
      h += `<tr><td>${k === 0 ? L('Today', 'Hoy') : dlabel(days[k].d)}</td><td>${fmt(o.et0)} mm</td><td>${num(o.creditBefore) ? fmt(o.creditBefore) + ' mm' : '—'}</td><td><b>${o.irr ? fmt(o.irr.mm) + ' mm' : '—'}</b></td><td class="l">${st ? `<span class="fm-badge ${statusCls(st)}">${st === 'full' ? L('covered by rain', 'cubierto por lluvia') : st === 'partial' ? L('rain deducted', 'lluvia descontada') : st === 'norain' ? L('rain data missing', 'faltan datos de lluvia') : L('needed', 'necesario')}</span>` : ''}</td></tr>`;
    });
    h += `</tbody></table><p class="fm-note">${L('Gross pivot depth = max(0, 0.95 × forecast ET0 − rain credit) ÷ 0.85. Credit carries over day to day and is used up by crop use; forecast rain is not counted as credit.', 'Lámina bruta del pívot = máx(0; 0,95 × ET0 pronosticada − crédito de lluvia) ÷ 0,85. El crédito pasa de un día a otro y se consume con el uso del cultivo; la lluvia pronosticada no cuenta como crédito.')}</p>`;
    // 14-day summary
    const past = [...Array(14)].map((_, k) => F.addDays(today, k - 14));
    const vals = past.map(d => H[d] || {});
    const maxV = Math.max(1, ...vals.map(v => Math.max(num(v.et0) ? v.et0 : 0, num(v.rain) ? v.rain : 0)));
    const sET = vals.reduce((a, v) => a + (num(v.et0) ? v.et0 : 0), 0), sR = vals.reduce((a, v) => a + (num(v.rain) ? v.rain : 0), 0);
    const nMiss = vals.filter(v => !num(v.et0) || !num(v.rain)).length;
    h += `<div class="fm-sub">${L('Last 14 days: station ET0 vs rain', 'Últimos 14 días: ET0 vs lluvia de la estación')} <small style="font-weight:500;color:var(--mut)">· ET0 ${fmt(sET, 0)} mm · ${L('rain', 'lluvia')} ${fmt(sR, 0)} mm</small></div>`;
    h += `<div class="fm-bars">` + vals.map(v => `<div class="b"><i class="et" style="height:${num(v.et0) ? (v.et0 / maxV * 100).toFixed(0) : 0}%" title="ET0 ${fmt(v.et0)} mm"></i><i class="rn" style="height:${num(v.rain) ? (v.rain / maxV * 100).toFixed(0) : 0}%" title="${fmt(v.rain)} mm"></i></div>`).join('') + `</div>`;
    h += `<div class="fm-xl">` + past.map(d => `<span>${+d.slice(8)}</span>`).join('') + `</div>`;
    h += `<div class="fm-lg"><span><i style="background:#3f9a3c"></i>${L('Station ET0', 'ET0 de la estación')}</span><span><i style="background:#2a7fd4"></i>${L('Station rain', 'Lluvia de la estación')}</span></div>`;
    h += `<p class="fm-note">${L('Rain is measured at the station only.', 'La lluvia se mide solo en la estación.')}${nMiss ? ' ' + L(`${nMiss} day(s) without data.`, `${nMiss} día(s) sin datos.`) : ''}</p></section>`;

    // ---- 2. cutting & drying
    const cut = F.cutting(days.slice(0, 7));
    const rname = r => r === 'good' ? L('Good', 'Bueno') : r === 'marginal' ? L('Marginal', 'Regular') : L('Poor', 'Malo');
    h += `<section class="box"><h2>🌾 ${L('Cutting & drying windows', 'Ventanas de corte y secado')} <small>${L('next 7 days', 'próximos 7 días')}</small></h2><div class="fm-cut">`;
    cut.forEach((c, k) => {
      let why;
      if (c.wetIdx === 0) why = L('Rain expected today', 'Lluvia prevista ese día');
      else if (c.wetIdx > 0) why = L(`Rain in ${c.wetIdx} day${c.wetIdx > 1 ? 's' : ''}`, `Lluvia en ${c.wetIdx} día${c.wetIdx > 1 ? 's' : ''}`);
      else why = L(`${c.stretch} dry day${c.stretch === 1 ? '' : 's'}`, `${c.stretch} día${c.stretch === 1 ? '' : 's'} seco${c.stretch === 1 ? '' : 's'}`);
      const pw = c.power >= 0.6 ? L('fast dry-down', 'secado rápido') : c.power >= 0.4 ? L('moderate drying', 'secado moderado') : L('slow drying', 'secado lento');
      h += `<div class="fm-cd"><b>${k === 0 ? L('Today', 'Hoy') : dlabel(c.d)}</b><span class="r ${c.rate}">${rname(c.rate)}</span><small>${why}${c.wetIdx === 0 ? '' : ' · ' + pw}</small><small>${fmt(days[k].rain)} mm · ${fmt(days[k].tmax, 0)}°</small></div>`;
    });
    h += `</div><p class="fm-note">${L('Looks at rain on the day and the next 2 days (windrows) plus drying power: temperature, sunshine, humidity and wind. Guide only.', 'Considera la lluvia del día y de los 2 días siguientes (andanas) más el poder de secado: temperatura, sol, humedad y viento. Solo como guía.')}</p></section>`;

    // ---- 3. baling & dew
    const ix = hourIndex();
    const hrs = [];
    for (let k = 0; k < 3; k++) {
      const d = F.addDays(today, k);
      for (let hh = 0; hh < 24; hh++) { const key = `${d}T${String(hh).padStart(2, '0')}:00`; if (key in ix) { const i = ix[key]; hrs.push({ t: key, rh: hmed('relative_humidity_2m', i), temp: hmed('temperature_2m', i), dew: hmed('dew_point_2m', i), rain: hmed('precipitation', i) }); } }
    }
    // include the morning after the 3rd day so its overnight window is complete
    for (let hh = 0; hh < 9; hh++) { const key = `${F.addDays(today, 3)}T0${hh}:00`; if (key in ix) { const i = ix[key]; hrs.push({ t: key, rh: hmed('relative_humidity_2m', i), temp: hmed('temperature_2m', i), dew: hmed('dew_point_2m', i), rain: hmed('precipitation', i) }); } }
    const bw = F.balingWindows(hrs);
    const nowKey = nowART().toISOString().slice(0, 13);
    h += `<section class="box"><h2>🚜 ${L('Baling & dew windows', 'Ventanas de enfardado y rocío')} <small>${L('next 3 days · evening to morning · ART', 'próximos 3 días · de la tarde a la mañana · ART')}</small></h2>`;
    for (let k = 0; k < 3; k++) {
      const d = F.addDays(today, k);
      const row = bw.hours.filter(x => x.t.startsWith(d));
      if (!row.length) continue;
      h += `<div class="fm-bw"><div class="sp-dh"><b>${k === 0 ? L('Today', 'Hoy') : dlabel(d)}</b><span class="sp-ws">`;
      // a window belongs to the evening it starts in; a morning tail (before 09:00) belongs to the previous evening
      const owner = w => +w.startT.slice(11, 13) < 9 ? F.addDays(w.startT.slice(0, 10), -1) : w.startT.slice(0, 10);
      const mine = bw.windows.filter(w => owner(w) === d || (k === 0 && owner(w) < d && w.endT.slice(0, 16) > nowKey + ':00'));
      if (!mine.length) h += `<span class="sp-none">${L('no suitable baling hours in the evening/night', 'sin horas aptas para enfardar por la tarde/noche')}</span>`;
      mine.forEach(w => {
        const rh = w.rh.reduce((a, b) => a + b, 0) / w.rh.length;
        const sd = w.startT.slice(0, 10), ed = w.endT.slice(0, 10);
        const tag = x => x === d ? '' : ' ' + dlabel(x);
        const past = w.endT.slice(0, 13) <= nowKey;
        h += `<span class="sp-w ${w.cls === 'good' ? 'good' : 'marg'}"${past ? ' style="opacity:.55"' : ''}>${w.startT.slice(11, 16)}${tag(sd)}–${w.endT.slice(11, 16)}${tag(ed)} <small>${w.cls === 'good' ? L('good', 'bueno') : L('marginal', 'regular')} · ${L('RH', 'HR')} ${fmt(rh, 0)}%${past ? ' · ' + L('ended', 'terminada') : ''}</small></span>`;
      });
      h += `</span></div><div class="fm-strip">`;
      for (let hh = 0; hh < 24; hh++) { const x = row.find(r => +r.t.slice(11, 13) === hh); const bt = hh >= 18 || hh < 9; h += `<i class="${x ? x.cls : 'na'}${bt ? '' : 'day'}" title="${String(hh).padStart(2, '0')}:00 ${x && num(x.rh) ? 'RH ' + Math.round(x.rh) + '%' : ''}"></i>`; }
      h += `</div><div class="sp-ax"><span>00</span><span>06</span><span>12</span><span>18</span><span>24</span></div></div>`;
    }
    h += `<div class="sp-lg"><span><i style="background:#3f9a3c"></i>${L('Good: RH 40–70%', 'Bueno: HR 40–70%')}</span><span><i style="background:#e8b443"></i>${L('Marginal', 'Regular')}</span><span><i style="background:#d36b5a"></i>${L('Too dry, dew/too wet or rain', 'Muy seco, rocío/muy húmedo o lluvia')}</span></div>`;
    h += `<p class="fm-note">${L('Evening-to-morning hours (18:00–09:00) are highlighted; daytime hours are faded. Too dry (RH < 35–40%) shatters leaves; RH > 75–80%, temperature near dew point or rain makes bales too wet.', 'Se destacan las horas de la tarde a la mañana (18:00–09:00); las horas diurnas se ven atenuadas. Muy seco (HR < 35–40%) quiebra las hojas; HR > 75–80%, temperatura cerca del punto de rocío o lluvia humedece los fardos.')}</p></section>`;

    B.innerHTML = h; h = '';
    // ---- 4. risks + radar (rendered after Spray windows, into #farmTail)
    h += `<section class="box"><h2>⚠️ ${L('Field risk outlook', 'Riesgos para el campo')} <small>${L('next 7 days', 'próximos 7 días')}</small></h2><table class="fm-tbl"><thead><tr><th>${L('Day', 'Día')}</th><th>${L('Gusts ≥ 40 km/h', 'Ráfagas ≥ 40 km/h')}</th><th>${L('Heat ≥ 35°C', 'Calor ≥ 35°C')}</th><th>${L('Frost ≤ 2°C', 'Helada ≤ 2°C')}</th></tr></thead><tbody>`;
    for (let k = 0; k < 7; k++) {
      const d = F.addDays(today, k), ids = dayHours(d, false);
      const r = F.fieldRisk(ids.map(i => ({ gust: hmed('wind_gusts_10m', i), temp: hmed('temperature_2m', i) })));
      h += `<tr><td>${k === 0 ? L('Today', 'Hoy') : dlabel(d)}</td>`;
      h += `<td><span class="fm-risk ${r.gustHours ? 'on' : ''}">${r.gustHours ? r.gustHours + ' h · ' + L('max', 'máx') + ' ' + fmt(r.maxGust, 0) + ' km/h' : L('max', 'máx') + ' ' + fmt(r.maxGust, 0) + ' km/h'}</span></td>`;
      h += `<td><span class="fm-risk ${r.heatHours ? 'on' : ''}">${r.heatHours ? r.heatHours + ' h · ' : ''}${fmt(r.tmax, 0)}°C</span></td>`;
      h += `<td><span class="fm-risk ${r.frost ? 'cold' : ''}">${r.frost ? L('frost risk', 'riesgo de helada') + ' · ' : ''}${fmt(r.tmin, 0)}°C</span></td></tr>`;
    }
    h += `</tbody></table><div class="fm-sub">📡 ${L('Live SMN radar & satellite', 'Radar y satélite del SMN en vivo')}</div><div class="fm-links"><a href="https://www.smn.gob.ar/radar" target="_blank" rel="noopener">📡 ${L('SMN radar', 'Radar SMN')} ↗</a><a href="https://www.smn.gob.ar/satelite" target="_blank" rel="noopener">🛰 ${L('SMN satellite', 'Satélite SMN')} ↗</a></div>`;
    h += `<p class="fm-note">${L('Opens the official SMN site in a new tab.', 'Abre el sitio oficial del SMN en una pestaña nueva.')}</p></section>`;
    const TL = document.getElementById('farmTail'); if (TL) TL.innerHTML = h; else B.innerHTML += h;
  }
  async function refresh() { await loadData(); render(); }
  window.svFarmRefresh = refresh;
  const start = () => { refresh(); };
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start); else start();
  document.querySelectorAll('#tabs button').forEach(b => b.addEventListener('click', () => { if (b.dataset.t === 'farm') refresh(); }));
  window.addEventListener('svseries', e => { SER = e.detail; render(); });
  setInterval(refresh, 30 * 60e3);
  // re-render on language change
  document.querySelectorAll('.lang button').forEach(b => b.addEventListener('click', () => setTimeout(render, 0)));
  new MutationObserver(() => { if (LANG !== ES()) { LANG = ES(); render(); } }).observe(document.documentElement, { attributes: true, attributeFilter: ['lang'] });
})();
