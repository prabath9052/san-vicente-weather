#!/usr/bin/env python3
"""Daily 08:00 (America/Argentina/Cordoba, UTC-3) Web Push: TODAY's FORECAST reference ET0 + YESTERDAY's station ET0 and rain.
Two lines, today first:
  EN "Today, Wed 23 Dec: ET0 6.9 mm (forecast)" / "Yesterday, Tue 22 Dec: ET0 6.3 mm · rain 38.2 mm"
  ES "Hoy, mié 23 dic: ET0 6.9 mm (pronóstico)" / "Ayer, mar 22 dic: ET0 6.3 mm · lluvia 38.2 mm"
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
    return l1 + "\n" + l2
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
             forecastEt0=fet, forecastDate=ts_, forecastSrc=fsrc)
json.dump(state, open(ST, "w"), indent=1)
from alert_log import log_alert
log_alert(now.isoformat(timespec="minutes"), "eto", et if et is not None else fet, body("en"), body("es"), None, st.get("observed"))
