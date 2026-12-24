#!/usr/bin/env python3
"""Daily 08:00 (America/Argentina/Cordoba, UTC-3) Web Push: TODAY's FORECAST reference ET0 + YESTERDAY's station ET0 and rain.
Three lines, today first:
  EN "Today, Wed 23 Dec: ET0 6.9 mm (forecast)" / "Alfalfa irrigation: 7.7 mm" / "Yesterday, Tue 22 Dec: ET0 6.3 mm · rain 38.2 mm"
  ES "Hoy, mié 23 dic: ET0 6.9 mm (pronóstico)" / "Riego alfalfa: 7.7 mm" / "Ayer, mar 22 dic: ET0 6.3 mm · lluvia 38.2 mm"
Alfalfa irrigation (gross pivot depth) = max(0, ALFALFA_KC x today's forecast ET0 - rain credit) / PIVOT_EFFICIENCY,
where rain credit = leftover effective rain, RAIN_EFFECTIVE_FRACTION x station-measured rain (see rain_credit); omitted when the forecast is unavailable.
Forecast ET0 = median across the app's 5 Open-Meteo models (ECMWF IFS, GFS, ICON, GEM, best match) of the
hourly FAO ET0 summed over today's local day (hours 01:00 .. next day 00:00, the A-06 preceding-hour rule),
the same blend and day total as the app's forecast-accuracy panel (verify.py), but from today's latest
forecast instead of the 1-day-ahead run. Secondary: Open-Meteo's daily ET0 total for the same models/day.
Short timeouts and limited retries; if no forecast for today is available the today line says so.
Yesterday (unchanged from before): the station's own daily reference ET for yesterday (data/station.json
'etYesterday'); fallback = day max of the computed cumulative e0 series (as verify.py); rain = sum of
yesterday's hourly station rain (needs >= 22 station hours, else rain is left out, as before).
If yesterday's ET0 is unavailable the yesterday line says so. Yesterday's value is NEVER put on the today line.
Recipients: alertNominees/{uid}.eto == true (prabath9052 on unless set false).
Exactly once per day: state data/eto-state.json {lastSentDate} = the day BEFORE the send day (unchanged
meaning), mirrored to Firestore private/etoState by fs_sync.
WAIT_UNTIL_8=1: sleep until 08:00 local (max 90 min) before sending. Before 08:00 without waiting -> skip.
Test: TEST=1 sends ONE message to prabath9052 only, no state change, no alertsLog entry. DRY_RUN=1: compute only.
Secrets (env): VAPID_PRIVATE_KEY, FB_BOT_EMAIL, FB_BOT_PASSWORD."""
import json, os, sys, time, statistics as stt, datetime as dt, urllib.request, urllib.error, urllib.parse
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from verify import hourly_station, obs_day
KEY = "AIzaSyD2kxZAxQw2Ux46PVBSI6HsuD0-Pc1ko0I"
FS = "https://firestore.googleapis.com/v1/projects/san-vicente-weather/databases/(default)/documents"
TZ = dt.timezone(dt.timedelta(hours=-3)); ST = os.environ.get("STATE_FILE", "data/eto-state.json")
TEST = os.environ.get("TEST") == "1"; DRY = os.environ.get("DRY_RUN") == "1"
# --- Alfalfa irrigation (gross, what the pivot applies) = today's forecast ET0 x ALFALFA_KC / PIVOT_EFFICIENCY ---
ALFALFA_KC = 0.95        # FAO-56 Table 12, alfalfa hay, averaged over cutting effects, for GRASS-reference ET0 (the forecast is FAO grass ET0; do not use alfalfa-reference ETr factors)
PIVOT_EFFICIENCY = 0.85  # typical center-pivot application efficiency (assumption; change here if Adrian gives another value)
RAIN_CREDIT_CAP = 20.0   # mm: most leftover measured rain carried over to later days (assumption)
RAIN_EFFECTIVE_FRACTION = 0.6  # share of measured rain that counts for the crop (Adrian, 24 Dec 2026: 60%; 20 mm rain gives 12 mm credit)
RAIN_LOOKBACK_DAYS = 14  # full ART days before today used to rebuild the rain credit (stateless, oldest to newest)
DOW = {"en": "Mon Tue Wed Thu Fri Sat Sun".split(), "es": "lun mar mié jue vie sáb dom".split()}
MON = {"en": "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split(), "es": "ene feb mar abr may jun jul ago sep oct nov dic".split()}
LAT, LON = -31.8506, -65.4294
MODELS = ["ecmwf_ifs025", "gfs_seamless", "icon_seamless", "gem_seamless", "best_match"]
FC_URL = os.environ.get("ETO_FORECAST_URL", "https://api.open-meteo.com/v1/forecast")
FC_TIMEOUT = float(os.environ.get("ETO_FORECAST_TIMEOUT", "8"))       # seconds per request
FC_ATTEMPTS = int(os.environ.get("ETO_FORECAST_ATTEMPTS", "3"))       # primary attempts
FC_RETRY_WAIT = float(os.environ.get("ETO_FORECAST_RETRY_WAIT", "3"))  # seconds between attempts
def req(url, data=None, tok=None, method=None):
    h = {"Content-Type": "application/json"}
    if tok: h["Authorization"] = "Bearer " + tok
    r = urllib.request.Request(url, data=json.dumps(data).encode() if data is not None else None, headers=h, method=method)
    return json.load(urllib.request.urlopen(r, timeout=30))
def fc_get():
    q = (f"{FC_URL}?latitude={LAT}&longitude={LON}&timezone=America%2FArgentina%2FBuenos_Aires"
         "&hourly=et0_fao_evapotranspiration&daily=et0_fao_evapotranspiration&models=" + ",".join(MODELS) + "&forecast_days=3")
    return json.load(urllib.request.urlopen(urllib.request.Request(q, headers={"User-Agent": "san-vicente-weather"}), timeout=FC_TIMEOUT))
def hourly_day(d, day):
    """median over models of the local-day sum of hourly ET0 (hours day 01:00 .. next day 00:00); None if no model has all 24."""
    h = d.get("hourly") or {}; T = h.get("time") or []
    nxt = (dt.date.fromisoformat(day) + dt.timedelta(days=1)).isoformat() + "T00:00"
    ids = [i for i, t in enumerate(T) if (t.startswith(day) and not t.endswith("T00:00")) or t == nxt]
    if len(ids) != 24: return None
    vals = []
    for m in MODELS:
        col = h.get(f"et0_fao_evapotranspiration_{m}") or (h.get("et0_fao_evapotranspiration") if len(MODELS) == 1 else None)
        if col and all(isinstance(col[i], (int, float)) for i in ids): vals.append(sum(col[i] for i in ids))
    return stt.median(vals) if vals else None
def daily_day(d, day):
    """secondary: median over models of Open-Meteo's daily ET0 total for 'day'."""
    dd = d.get("daily") or {}; T = dd.get("time") or []
    if day not in T: return None
    i = T.index(day); vals = []
    for m in MODELS:
        col = dd.get(f"et0_fao_evapotranspiration_{m}") or (dd.get("et0_fao_evapotranspiration") if len(MODELS) == 1 else None)
        if col and i < len(col) and isinstance(col[i], (int, float)): vals.append(col[i])
    return stt.median(vals) if vals else None
def forecast_et0(day):
    """(value mm or None, source). Never raises."""
    last = None
    for a in range(max(1, FC_ATTEMPTS)):
        try:
            d = fc_get()
            v = hourly_day(d, day)
            if v is not None and 0 <= v <= 20: return round(v, 2), "open-meteo hourly median (5 models)"
            v = daily_day(d, day)
            if v is not None and 0 <= v <= 20: return round(v, 2), "open-meteo daily median (5 models)"
            last = d  # got a response but no usable value for today: try again, it may be a partial response
            print(f"forecast ET0 for {day} missing in response (attempt {a+1})")
        except Exception as e:
            print(f"forecast ET0 fetch failed (attempt {a+1}): {type(e).__name__} {e}")
        if a + 1 < FC_ATTEMPTS: time.sleep(FC_RETRY_WAIT)
    if last is not None:
        try:  # one more try at the secondary source in the last response
            v = daily_day(last, day)
            if v is not None and 0 <= v <= 20: return round(v, 2), "open-meteo daily median (5 models)"
        except Exception: pass
    return None, "unavailable"
# ---- rain credit for the alfalfa irrigation line (station-measured rain only, never forecast rain) ----
HL_API = os.environ.get("ETO_HOBO_URL", "https://api.licor.cloud/v2"); HL_DEV = "20537254"
RAIN_SENSOR, ET_DEV_SENSOR = "10704900-1", "20537254-1"
def hobo_history():
    """raw HOBOlink records from RAIN_LOOKBACK_DAYS+1 days ago to now (read-only), or None."""
    path_file = os.environ.get("ETO_HISTORY_FILE")  # tests: raw records from a file ("fail" = simulate failure)
    if path_file:
        if path_file == "fail": raise OSError("simulated history failure")
        return json.load(open(path_file))
    tok = os.environ.get("HOBOLINK_API_TOKEN")
    if not tok: return None
    end = int(now.timestamp() * 1000)
    start = int(dt.datetime.combine(today - dt.timedelta(days=RAIN_LOOKBACK_DAYS + 1), dt.time(0), TZ).timestamp() * 1000)
    out = {}; path = f"/data?deviceSerialNumber={HL_DEV}&startTime={start}&endTime={end}"
    for _ in range(400):
        d = json.load(urllib.request.urlopen(urllib.request.Request(HL_API + path, headers={"Authorization": "Bearer " + tok}), timeout=20))
        for sn in d.get("sensors", []):
            for blk in sn.get("data", []): out.setdefault(sn["sensorSerialNumber"], []).extend(r for r in blk["records"] if r[1] is not None)
        if not d.get("moreResults") or not d.get("nextStartTime"): break
        path = f"/data?deviceSerialNumber={HL_DEV}&startTime={d['nextStartTime']}&endTime={end}"
    for v in out.values(): v.sort()
    return out
def rain_credit():
    """(credit mm or None, info dict). None = recent rain (yesterday or today) unknown -> show full figure."""
    info = {"days": [], "source": None}
    raw = None
    for a in range(2):
        try: raw = hobo_history(); break
        except Exception as e: print(f"rain history fetch failed (attempt {a+1}): {type(e).__name__}"); time.sleep(2 if a == 0 else 0)
    Hs = hourly_station(["data/station-series.json"])
    day_rain, day_et, day_hours = {}, {}, {}
    if raw and raw.get(RAIN_SENSOR):
        info["source"] = "hobolink"
        hrs = {}
        for tms, x in raw[RAIN_SENSOR]:
            t = dt.datetime.fromtimestamp((tms - 1) / 1000, TZ)  # record stamped at interval end
            if t > now: continue
            k = t.strftime("%Y-%m-%dT%H"); hrs.setdefault(k, 0.0); hrs[k] += x
        for k, v in hrs.items():
            d = k[:10]; day_rain[d] = day_rain.get(d, 0.0) + v; day_hours[d] = day_hours.get(d, 0) + 1
        for tms, x in raw.get(ET_DEV_SENSOR, []):  # device daily ET0, stamped at the start of that local day
            day_et[dt.datetime.fromtimestamp(tms / 1000, TZ).date().isoformat()] = x
    else:
        info["source"] = "station-series"
        for k, r in Hs.items():
            d = k[:10]; day_hours[d] = day_hours.get(d, 0) + 1
            if r.get("r") is not None: day_rain[d] = day_rain.get(d, 0.0) + r["r"]
    # ET0 per day: device daily value, else day max of the computed cumulative e0 (series), else verification history
    try: V = {r["d"]: (r.get("o") or {}) for r in json.load(open("data/verification.json")).get("days", [])}
    except Exception: V = {}
    def et_of(d):
        if d in day_et: return day_et[d]
        od_ = obs_day(Hs, d)
        if od_ and od_.get("et0") is not None: return od_["et0"]
        return V.get(d, {}).get("et0")
    def rain_of(d):
        if day_hours.get(d, 0) >= 22 and d in day_rain: return day_rain[d]
        if info["source"] == "hobolink":  # fall back to stored series / verification for that day
            od_ = obs_day(Hs, d)
            if od_ and od_.get("rain") is not None: return od_["rain"]
        return V.get(d, {}).get("rain")
    credit = 0.0
    for i in range(RAIN_LOOKBACK_DAYS, 0, -1):
        d = (today - dt.timedelta(days=i)).isoformat()
        r_, e_ = rain_of(d), et_of(d)
        if r_ is None or e_ is None:
            if i == 1: info["missing"] = d; return None, info   # yesterday missing: recent rain unknown
            # older gap: restart the balance after the gap (credit 0). Carry-over lasts only a few days
            # (cap 20 mm, ~6 mm/day crop use), so a gap older than yesterday rarely matters.
            info["days"].append({"d": d, "rain": r_, "et0": e_, "credit": 0.0, "gap": True}); credit = 0.0; continue
        credit = min(RAIN_CREDIT_CAP, max(0.0, credit + RAIN_EFFECTIVE_FRACTION * r_ - ALFALFA_KC * e_))
        info["days"].append({"d": d, "rain": round(r_, 1), "et0": round(e_, 2), "credit": round(credit, 2)})
    # today's station rain from 00:00 to send time (today's hourly rows, each hour once)
    tk = sorted(k for k in Hs if k.startswith(ts_))
    today_rain = None
    if raw and raw.get(RAIN_SENSOR):
        vals = [x for tms, x in raw[RAIN_SENSOR] if dt.datetime.fromtimestamp((tms - 1) / 1000, TZ).date() == today and dt.datetime.fromtimestamp((tms - 1) / 1000, TZ) <= now]
        today_rain = sum(vals) if vals else None
    if today_rain is None and tk:
        rv = [Hs[k]["r"] for k in tk if Hs[k].get("r") is not None]
        today_rain = sum(rv) if rv else None
    try:
        obs_ = dt.datetime.fromisoformat(st.get("observed")).astimezone(TZ)
        if obs_.date() != today or (now - obs_).total_seconds() > 3 * 3600: today_rain = None  # stale station data
    except Exception: today_rain = None
    if today_rain is None: info["missing"] = ts_; return None, info
    credit = min(RAIN_CREDIT_CAP, credit + RAIN_EFFECTIVE_FRACTION * today_rain)
    info["todayRain"] = round(today_rain, 1); info["rainEffectiveFraction"] = RAIN_EFFECTIVE_FRACTION; info["credit"] = round(credit, 2)
    return credit, info

now = dt.datetime.now(TZ)
if os.environ.get("ETO_NOW"): now = dt.datetime.fromisoformat(os.environ["ETO_NOW"]).replace(tzinfo=TZ)  # tests only
if os.environ.get("WAIT_UNTIL_8") == "1" and not TEST:
    t8 = now.replace(hour=8, minute=0, second=0, microsecond=0)
    if now < t8 and (t8 - now).total_seconds() <= 90 * 60:
        print("waiting", int((t8 - now).total_seconds()), "s until 08:00 local"); time.sleep((t8 - now).total_seconds()); now = dt.datetime.now(TZ)
if not TEST and now.hour < 8: print("before 08:00 local; skipping"); sys.exit(0)
today = now.date(); ts_ = today.isoformat()
yd = (now.date() - dt.timedelta(days=1)); ys = yd.isoformat()
state = json.load(open(ST)) if os.path.exists(ST) else {}
# dedupe key unchanged: lastSentDate = day before the send day. Also accept today's date in case it was ever stored that way.
def already(s): return (s or {}).get("lastSentDate") in (ys, ts_)
if not TEST and already(state): print("already sent for", ys); sys.exit(0)
try: st = json.load(open("data/station.json"))
except Exception: st = {}
try: fetched = dt.datetime.fromisoformat(st["observed"])
except Exception: fetched = None
# yesterday's measured station ET0 / rain, exactly as before
et = st.get("etYesterday") if fetched and fetched.astimezone(TZ).date() == now.date() else None
od = obs_day(hourly_station(["data/station-series.json"]), ys)
src = "station"
if et is None and od and od.get("et0") is not None: et, src = od["et0"], "computed"
rain = od.get("rain") if od else None
print(f"{ys}: ET0={et} ({src}) computed={od and od.get('et0')} rain={rain} hours={od and od.get('hours')} observed={st.get('observed')}")
fet, fsrc = forecast_et0(ts_)
print(f"{ts_}: forecast ET0={fet} ({fsrc})")
# irrigation only from today's forecast (unrounded); never from yesterday's value
irr = None; credit = None; rinfo = {}; irr_status = None; gross_full = None
if fet is not None:
    gross_full = fet * ALFALFA_KC / PIVOT_EFFICIENCY
    try: credit, rinfo = rain_credit()
    except Exception as e: print("rain credit failed:", type(e).__name__, e); credit, rinfo = None, {}
    use = ALFALFA_KC * fet
    if credit is None: irr, irr_status = round(gross_full, 1), "norain"
    else:
        net = max(0.0, use - credit)
        irr = round(net / PIVOT_EFFICIENCY, 1)
        irr_status = "none" if credit <= 0 else ("full" if irr == 0 else "partial")
        if irr_status == "none" and irr == 0: irr_status = "full"
print(f"{ts_}: alfalfa irrigation={irr} ({irr_status}) rain credit={credit} Kc {ALFALFA_KC} eff {PIVOT_EFFICIENCY} cap {RAIN_CREDIT_CAP} info={json.dumps({k: v for k, v in rinfo.items() if k != 'days'})}")
for dd_ in rinfo.get("days", []): print("  balance", dd_)
def body(lang):
    t = f"{DOW[lang][today.weekday()]} {today.day} {MON[lang][today.month-1]}"
    y = f"{DOW[lang][yd.weekday()]} {yd.day} {MON[lang][yd.month-1]}"
    if lang == "es":
        l1 = f"Hoy, {t}: pronóstico de hoy no disponible" if fet is None else f"Hoy, {t}: ET0 {fet:.1f} mm (pronóstico)"
        if et is None: l2 = f"Ayer, {y}: datos de ayer no disponibles"
        else:
            r = f" · lluvia {rain:.1f} mm" if rain is not None else ""
            l2 = f"Ayer, {y}: ET0 {et:.1f} mm{r}"
    else:
        l1 = f"Today, {t}: today's forecast not available" if fet is None else f"Today, {t}: ET0 {fet:.1f} mm (forecast)"
        if et is None: l2 = f"Yesterday, {y}: yesterday's data not available"
        else:
            r = f" · rain {rain:.1f} mm" if rain is not None else ""
            l2 = f"Yesterday, {y}: ET0 {et:.1f} mm{r}"
    lines = [l1]
    if irr is not None:  # left out entirely when today's forecast is unavailable
        es = lang == "es"
        if irr_status == "full": lines.append("Alfalfa: no hace falta regar (lluvia suficiente)" if es else "Alfalfa: no irrigation needed (enough rain)")
        elif irr_status == "partial": lines.append(f"Riego alfalfa: {irr:.1f} mm (lluvia descontada)" if es else f"Alfalfa irrigation: {irr:.1f} mm (rain deducted)")
        elif irr_status == "norain": lines.append(f"Riego alfalfa: {irr:.1f} mm (faltan datos de lluvia)" if es else f"Alfalfa irrigation: {irr:.1f} mm (rain data missing)")
        else: lines.append(f"Riego alfalfa: {irr:.1f} mm" if es else f"Alfalfa irrigation: {irr:.1f} mm")
    lines.append(l2)
    return "\n".join(lines)
TITLE = {"en": "🌱 Daily ET0", "es": "🌱 ET0 diaria"}
print("message:", TITLE["en"], "|", body("en").replace("\n", " / "), "||", TITLE["es"], "|", body("es").replace("\n", " / "))
if DRY: sys.exit(0)
if not os.environ.get("VAPID_PRIVATE_KEY") or not os.environ.get("FB_BOT_PASSWORD"): print("missing secrets; not sending"); sys.exit(0)
from pywebpush import webpush, WebPushException
from py_vapid import Vapid01
tok = req(f"https://identitytoolkit.googleapis.com/v1/accounts:signInWithPassword?key={KEY}",
          {"email": os.environ["FB_BOT_EMAIL"], "password": os.environ["FB_BOT_PASSWORD"], "returnSecureToken": True})["idToken"]
VK = Vapid01.from_pem(os.environ["VAPID_PRIVATE_KEY"].encode())
adm = req(FS + "/usernames/prabath9052").get("fields", {}).get("authUid", {}).get("stringValue")
if not TEST:  # re-check shared state right before sending (another run may have sent meanwhile)
    try:
        raw = req(f"{FS}/private/etoState", tok=tok).get("fields", {}).get("json", {}).get("stringValue")
        if raw and already(json.loads(raw)): print("already sent for", ys, "(Firestore)"); sys.exit(0)
    except urllib.error.HTTPError as e:
        if e.code != 404: print("etoState check failed HTTP", e.code, "; not sending"); sys.exit(1)
if TEST: uids = [adm] if adm else []
else:
    noms = req(FS + "/alertNominees?pageSize=300", tok=tok).get("documents", [])
    eto = {d["name"].rsplit("/", 1)[1]: d.get("fields", {}).get("eto", {}).get("booleanValue") for d in noms}
    if adm and eto.get(adm) is None: eto[adm] = True
    uids = [u for u, v in eto.items() if v]
sent = 0
for uid in uids:
    try: doc = req(f"{FS}/pushSubs/{uid}", tok=tok)
    except urllib.error.HTTPError as e: print(uid[:6], "no subs", e.code); continue
    f = doc.get("fields", {}); lang = "es" if f.get("lang", {}).get("stringValue") == "es" else "en"
    subs = f.get("subs", {}).get("mapValue", {}).get("fields", {}); dead = []
    for k, v in subs.items():
        try:
            r = webpush(json.loads(v["stringValue"]), json.dumps({"title": TITLE[lang] + (" (test)" if TEST else ""), "body": body(lang), "tag": "eto", "url": "./", "sound": "none"}),
                        vapid_private_key=VK, vapid_claims={"sub": "mailto:prabath9052@users.noreply.github.com"}, ttl=6 * 3600)
            sent += 1; print(uid[:6], urllib.parse.urlparse(json.loads(v["stringValue"])["endpoint"]).netloc, "HTTP", r.status_code)
        except WebPushException as e:
            code = e.response.status_code if e.response is not None else None
            print(uid[:6], k, "push failed", code)
            if code in (404, 410): dead.append(k)
    if dead and not TEST:
        keep = {k: v for k, v in subs.items() if k not in dead}
        req(f"{FS}/pushSubs/{uid}?updateMask.fieldPaths=subs", {"fields": {"subs": {"mapValue": {"fields": keep}}}}, tok=tok, method="PATCH")
print("sent", sent, "to", len(uids), "users", "(TEST)" if TEST else "")
if TEST: sys.exit(0)
state.update(lastSentDate=ys, sentAt=now.isoformat(timespec="minutes"), et0=et, rain=rain, src=src, sent=sent,
             forecastEt0=fet, forecastDate=ts_, forecastSrc=fsrc,
             alfalfaIrrigation=irr, alfalfaIrrigationStatus=irr_status, rainCredit=None if credit is None else round(credit, 2),
             rainCreditTodayRain=rinfo.get("todayRain"), rainCreditSource=rinfo.get("source"), rainCreditDays=rinfo.get("days"),
             alfalfaKc=ALFALFA_KC, pivotEfficiency=PIVOT_EFFICIENCY, rainCreditCap=RAIN_CREDIT_CAP,
             rainEffectiveFraction=RAIN_EFFECTIVE_FRACTION)
json.dump(state, open(ST, "w"), indent=1)
from alert_log import log_alert
log_alert(now.isoformat(timespec="minutes"), "eto", et if et is not None else fet, body("en"), body("es"), None, st.get("observed"))
