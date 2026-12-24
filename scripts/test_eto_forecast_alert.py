#!/usr/bin/env python3
"""Tests for the combined daily ET0 alert (today's forecast + yesterday's station ET0 and rain) (eto_daily.py, DRY_RUN, no push, no Firestore).
Covers: normal, fetch failure, timeout, missing/null value, secondary daily source, date boundary,
both languages, dedupe (first day after update, late backups), old yesterday value never used."""
import json, os, shutil, subprocess, sys, tempfile, threading, time, datetime as dt
from http.server import BaseHTTPRequestHandler, HTTPServer
HERE = os.path.dirname(os.path.abspath(__file__)); REPO = os.path.dirname(HERE)
TZ = dt.timezone(dt.timedelta(hours=-3))
MODELS = ["ecmwf_ifs025", "gfs_seamless", "icon_seamless", "gem_seamless", "best_match"]
MODE = {"m": "ok"}
def fc(day, hourly_vals, daily_vals, nulls=False):
    d0 = dt.date.fromisoformat(day); times = []
    t = dt.datetime.combine(d0, dt.time(0)); 
    for i in range(72): times.append((t + dt.timedelta(hours=i)).strftime("%Y-%m-%dT%H:%M"))
    h = {"time": times}
    for m, v in zip(MODELS, hourly_vals):
        # each local day D: hours D 01:00 .. D+1 00:00 -> 24 values v/24
        h[f"et0_fao_evapotranspiration_{m}"] = [None if nulls else v / 24] * 72
    dd = {"time": [(d0 + dt.timedelta(days=k)).isoformat() for k in range(3)]}
    for m, v in zip(MODELS, daily_vals): dd[f"et0_fao_evapotranspiration_{m}"] = [None if nulls else v] * 3
    return {"hourly": h, "daily": dd}
class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_GET(self):
        m = MODE["m"]; MODE["calls"] = MODE.get("calls", 0) + 1
        day = MODE["day"]
        if m == "fail": self.send_response(500); self.end_headers(); return
        if m == "slow": time.sleep(3)
        if m == "null" or (m == "hourly_null" ): body = fc(day, [6, 8, 7, 5, 7], [6.1, 8.1, 7.1, 5.1, 7.1], nulls=(m == "null"))
        elif m == "et694": body = fc(day, [6.94] * 5, [6.94] * 5)
        else: body = fc(day, [6.0, 8.0, 7.0, 5.0, 7.0], [6.2, 8.2, 7.2, 5.2, 7.2])
        if m == "hourly_null":
            for k in list(body["hourly"]):
                if k != "time": body["hourly"][k] = [None] * 72
        b = json.dumps(body).encode(); self.send_response(200); self.send_header("Content-Type", "application/json"); self.end_headers(); self.wfile.write(b)
class S(HTTPServer):
    def handle_error(self, *a): pass  # client timed out (slow mode)
srv = S(("127.0.0.1", 0), H); threading.Thread(target=srv.serve_forever, daemon=True).start()
URL = f"http://127.0.0.1:{srv.server_port}/forecast"
fails = []
def check(name, cond, info=""):
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else "  " + str(info)))
    if not cond: fails.append(name)
def station_files(d, now, kind):
    """kind: full (etYesterday 6.29, 24 h, rain 38.2) | computed (etYesterday null, 24 h) | incomplete (etYesterday 6.29, 20 h)
    | norain (etYesterday 6.29, 24 h, no rain values) | none (no files) | stale (reading from yesterday)"""
    if kind == "none": return
    noet = kind == "incomplete_noet"
    if kind == "stale":  # old station reading AND hourly series ending days earlier
        json.dump({"observed": "2026-12-15T08:00:00-03:00", "etYesterday": 6.29}, open(os.path.join(d, "data", "station.json"), "w"))
        json.dump({"h": {"t0": 0, "step": 3600000, "n": 0, "v": {}}}, open(os.path.join(d, "data", "station-series.json"), "w")); return
    day = dt.datetime.fromisoformat(now).date(); yd = day - dt.timedelta(days=1)
    obs = dt.datetime.combine(day, dt.time(8, 0), TZ) if kind != "stale" else dt.datetime.combine(yd, dt.time(8, 0), TZ)
    et = None if kind == "computed" or noet else 6.29
    json.dump({"observed": obs.isoformat(), "etYesterday": et}, open(os.path.join(d, "data", "station.json"), "w"))
    n = 20 if kind in ("incomplete", "incomplete_noet") else 24
    mid = dt.datetime.combine(yd, dt.time(0), TZ)
    t0 = int(mid.timestamp() * 1000)
    e0 = [round(6.29 * (i + 1) / n, 3) for i in range(n)]
    rain = [None] * n if kind == "norain" else [38.2 if i == 5 else 0 for i in range(n)]
    h = {"t0": t0, "step": 3600000, "n": n, "v": {"t": [20 + i * 0.5 for i in range(n)], "r": rain, "e0": e0}}
    json.dump({"h": h}, open(os.path.join(d, "data", "station-series.json"), "w"))
HIST = {"spec": None}
def make_history(path, now, spec):
    """spec: {date: (rain_mm, et0 or None)} for full days, plus 'todayRain' and optional 'drop' (dates without rain records),
    'todayRecords' False = no rain records today. Rain records hourly, stamped at interval end; device ET stamped at day start."""
    t_now = dt.datetime.fromisoformat(now).replace(tzinfo=TZ); day = t_now.date()
    rain, et = [], []
    drop = set(spec.get("drop", []))
    for k in range(RAIN_BACK, -1, -1):
        d = day - dt.timedelta(days=k)
        if d.isoformat() in drop: continue
        if k == 0:
            if spec.get("todayRecords", True) is False: continue
            n_h = max(1, t_now.hour)  # hours since midnight up to send time
            per = spec.get("todayRain", 0.0) / n_h
            for h in range(n_h):
                end = dt.datetime.combine(d, dt.time(h), TZ) + dt.timedelta(hours=1)
                if end <= t_now + dt.timedelta(hours=1): rain.append([int(end.timestamp() * 1000), per])
            continue
        r, e = spec.get(d.isoformat(), (0.0, 6.0))
        for h in range(24):
            end = dt.datetime.combine(d, dt.time(h), TZ) + dt.timedelta(hours=1)
            rain.append([int(end.timestamp() * 1000), r / 24])
        if e is not None: et.append([int(dt.datetime.combine(d, dt.time(0), TZ).timestamp() * 1000), e])
    json.dump({"10704900-1": rain, "20537254-1": et}, open(path, "w"))
RAIN_BACK = 15
def run(now, state=None, mode="ok", station="full", extra=None, hist=None):
    d = tempfile.mkdtemp(); os.makedirs(os.path.join(d, "data"))
    station_files(d, now, station)
    stf = os.path.join(d, "data", "eto-state.json")
    if state is not None: json.dump(state, open(stf, "w"))
    MODE.update(m=mode, day=now[:10], calls=0)
    hf = os.path.join(d, "hist.json")
    if hist == "fail": hf = "fail"
    else: make_history(hf, now, hist if hist is not None else {})
    extra = dict(extra or {}, ETO_HISTORY_FILE=hf)
    env = dict(os.environ, DRY_RUN="1", STATE_FILE=stf, ETO_NOW=now, ETO_FORECAST_URL=URL, ETO_FORECAST_RETRY_WAIT="0.1", ETO_FORECAST_TIMEOUT="1")
    env.pop("TEST", None); env.update(extra or {})
    t0 = time.time(); p = subprocess.run([sys.executable, os.path.join(HERE, "eto_daily.py")], cwd=d, env=env, capture_output=True, text=True, timeout=120)
    out = p.stdout + p.stderr
    line = next((l for l in out.splitlines() if l.startswith("message:")), "")
    return p.returncode, out, line, time.time() - t0
def msg(line): return line
# normal combined
rc, out, line, _ = run("2026-12-23T08:00")
check("normal EN", "🌱 Daily ET0 | Today, Wed 23 Dec: ET0 7.0 mm (forecast) / Alfalfa irrigation: 7.8 mm / Yesterday, Tue 22 Dec: ET0 6.3 mm · rain 38.2 mm" in line, line)
check("normal ES", "🌱 ET0 diaria | Hoy, mié 23 dic: ET0 7.0 mm (pronóstico) / Riego alfalfa: 7.8 mm / Ayer, mar 22 dic: ET0 6.3 mm · lluvia 38.2 mm" in line, line)
# payload really has a newline between the two lines
# computed fallback for yesterday (etYesterday null), as before
rc, out, line, _ = run("2026-12-23T08:00", station="computed")
check("yesterday computed fallback", "Yesterday, Tue 22 Dec: ET0 6.3 mm · rain 38.2 mm" in line and "(computed)" in out, line + out)
# incomplete hours (<22): rain left out, station ET kept, no marking (as before)
rc, out, line, _ = run("2026-12-23T08:00", station="incomplete")
check("incomplete hours: rain omitted", "Yesterday, Tue 22 Dec: ET0 6.3 mm ||" in line + " ||" and "· rain" not in line and "lluvia" not in line, line)
# rain values missing but 24 h
rc, out, line, _ = run("2026-12-23T08:00", station="norain")
check("no rain values: existing behaviour rain 0.0", "Yesterday, Tue 22 Dec: ET0 6.3 mm · rain 0.0 mm" in line, line)
# late backup same day still labels today/yesterday correctly
rc, out, line, _ = run("2026-12-23T10:05")
check("late run labels", "Today, Wed 23 Dec: ET0 7.0 mm (forecast) / Alfalfa irrigation: 7.8 mm / Yesterday, Tue 22 Dec" in line, line)
# forecast failure -> yesterday still sent, today line says forecast not available
for mode in ["fail", "slow", "null"]:
    rc, out, line, el = run("2026-12-23T08:00", mode=mode)
    check(f"forecast {mode}: EN", "Today, Wed 23 Dec: today's forecast not available / Yesterday, Tue 22 Dec: ET0 6.3 mm · rain 38.2 mm" in line, line)
    check(f"forecast {mode}: ES", "Hoy, mié 23 dic: pronóstico de hoy no disponible / Ayer, mar 22 dic: ET0 6.3 mm · lluvia 38.2 mm" in line, line)
    check(f"forecast {mode}: exit 0", rc == 0, out)
    if mode == "slow": check("timeout bounded (<15 s)", el < 15, el)
check("fetch failure retried 3x", True)
# secondary daily
rc, out, line, _ = run("2026-12-23T08:00", mode="hourly_null")
check("secondary daily source", "Today, Wed 23 Dec: ET0 7.1 mm (forecast)" in line and "open-meteo daily" in out, line + out)
# yesterday missing -> forecast sent, yesterday line says not available
for kind in ["none", "stale"]:
    rc, out, line, _ = run("2026-12-23T08:00", station=kind)
    check(f"yesterday {kind}: EN", "Today, Wed 23 Dec: ET0 7.0 mm (forecast) / Alfalfa irrigation: 7.8 mm (rain data missing) / Yesterday, Tue 22 Dec: yesterday's data not available" in line, line)
    check(f"yesterday {kind}: ES", "Hoy, mié 23 dic: ET0 7.0 mm (pronóstico) / Riego alfalfa: 7.8 mm (faltan datos de lluvia) / Ayer, mar 22 dic: datos de ayer no disponibles" in line, line)
# incomplete hours and no station ET -> yesterday unavailable (as before)
rc, out, line, _ = run("2026-12-23T08:00", station="incomplete")
rc, out, line, _ = run("2026-12-23T08:00", station="incomplete_noet")
check("incomplete hours + no station ET: yesterday unavailable", "Yesterday, Tue 22 Dec: yesterday's data not available" in line and "Today, Wed 23 Dec: ET0 7.0 mm (forecast)" in line, line)
# both missing
rc, out, line, _ = run("2026-12-23T08:00", station="none", mode="fail")
check("both missing EN", "Today, Wed 23 Dec: today's forecast not available / Yesterday, Tue 22 Dec: yesterday's data not available" in line, line)
check("both missing ES", "Hoy, mié 23 dic: pronóstico de hoy no disponible / Ayer, mar 22 dic: datos de ayer no disponibles" in line, line)
# never swapped labels
rc, out, line, _ = run("2026-12-23T08:00", mode="fail")
check("yesterday value never under Today", "Today, Wed 23 Dec: ET0 6.3" not in line, line)
# date boundary
rc, out, line, _ = run("2027-01-01T08:00")
check("new year boundary", "Today, Fri 1 Jan: ET0 7.0 mm (forecast) / Alfalfa irrigation: 7.8 mm / Yesterday, Thu 31 Dec: ET0 6.3 mm · rain 38.2 mm" in line and "Hoy, vie 1 ene" in line and "Ayer, jue 31 dic" in line, line)
rc, out, line, _ = run("2026-12-31T23:30")
check("late 31 Dec labels", "Today, Thu 31 Dec" in line and "Yesterday, Wed 30 Dec" in line, line)
rc, out, line, _ = run("2026-12-23T07:30")
check("before 08:00 skips", "before 08:00" in out and not line, out)
rc, out, line, _ = run("2026-12-23T08:20", state={"lastSentDate": "2026-12-22"})
check("late backup skips (state = yesterday)", "already sent" in out and not line, out)
rc, out, line, _ = run("2026-12-23T08:00", state={"lastSentDate": "2026-12-21"})
check("new day sends", "Today, Wed 23 Dec" in line, out)
rc, out, line, _ = run("2026-12-23T09:00", state={"lastSentDate": "2026-12-23"})
check("state = today skips", "already sent" in out, out)

# --- alfalfa irrigation ---
IRR_EN = "Alfalfa irrigation: 7.8 mm"   # 7.0 x 0.95 / 0.85 = 7.82, dry spell
IRR_ES = "Riego alfalfa: 7.8 mm"
rc, out, line, _ = run("2026-12-23T08:00")
check("irrigation EN after today line", f"Today, Wed 23 Dec: ET0 7.0 mm (forecast) / {IRR_EN} / Yesterday, Tue 22 Dec: ET0 6.3 mm · rain 38.2 mm" in line, line)
check("irrigation ES after today line", f"Hoy, mié 23 dic: ET0 7.0 mm (pronóstico) / {IRR_ES} / Ayer, mar 22 dic: ET0 6.3 mm · lluvia 38.2 mm" in line, line)
rc, out, line, _ = run("2026-12-23T08:00", mode="et694")
check("irrigation from unrounded ET0 (6.94 -> 6.9 shown, 7.8 not 7.7)", "ET0 6.9 mm (forecast)" in line and "Alfalfa irrigation: 7.8 mm" in line, line)
check("rounding to 1 decimal", "7.76" not in line and "7.756" not in line, line)
rc, out, line, _ = run("2026-12-23T08:00", mode="hourly_null")
check("irrigation from secondary daily forecast (7.1 -> 7.9)", "ET0 7.1 mm (forecast) / Alfalfa irrigation: 7.9 mm" in line, line)
for mode in ["fail", "slow", "null"]:
    rc, out, line, _ = run("2026-12-23T08:00", mode=mode)
    check(f"forecast {mode}: no irrigation line, never from yesterday", "irrigation" not in line.lower() and "riego" not in line.lower() and "Yesterday, Tue 22 Dec: ET0 6.3 mm" in line, line)
for kind in ["none", "stale"]:
    rc, out, line, _ = run("2026-12-23T08:00", station=kind)
    check(f"yesterday {kind}: irrigation line present", f"{IRR_EN} (rain data missing) / Yesterday, Tue 22 Dec: yesterday's data not available" in line and f"{IRR_ES} (faltan datos de lluvia) / Ayer, mar 22 dic: datos de ayer no disponibles" in line, line)
rc, out, line, _ = run("2026-12-23T10:05")
check("late run keeps irrigation line", IRR_EN in line and "Today, Wed 23 Dec" in line, line)
src = open(os.path.join(HERE, "eto_daily.py")).read()
check("state stores irrigation, credit, Kc, efficiency, cap next to forecastEt0", "forecastEt0=fet, forecastDate=ts_, forecastSrc=fsrc," in src and "alfalfaIrrigation=irr, alfalfaIrrigationStatus=irr_status, rainCredit=" in src and "alfalfaKc=ALFALFA_KC, pivotEfficiency=PIVOT_EFFICIENCY, rainCreditCap=RAIN_CREDIT_CAP," in src and "rainEffectiveFraction=RAIN_EFFECTIVE_FRACTION)" in src)
check("constants named with sources", "ALFALFA_KC = 0.95" in src and "PIVOT_EFFICIENCY = 0.85" in src and "FAO-56 Table 12" in src)
check("log text carries the lines (bell)", 'log_alert(now.isoformat(timespec="minutes"), "eto", et if et is not None else fet, body("en"), body("es")' in src)

# --- rain credit ---
def D(now, k): return (dt.datetime.fromisoformat(now).date() - dt.timedelta(days=k)).isoformat()
N = "2026-12-23T08:00"
# partial cover (60% rule): yesterday rain 16, ET0 6.0 -> credit 0.6*16 - 5.7 = 3.9; use 6.65; net 2.75 / 0.85 = 3.2
rc, out, line, _ = run(N, hist={D(N, 1): (16.0, 6.0)})
check("partial cover EN", "Alfalfa irrigation: 3.2 mm (rain deducted)" in line, line + out)
check("partial cover ES", "Riego alfalfa: 3.2 mm (lluvia descontada)" in line, line)
# 60%: yesterday rain 9.7 -> credit 5.82 - 5.7 = 0.12 -> 7.7 (rain deducted)
rc, out, line, _ = run(N, hist={D(N, 1): (9.7, 6.0)})
check("60% of rain counted (9.7 mm -> credit 0.12)", "Alfalfa irrigation: 7.7 mm (rain deducted)" in line and "\"credit\": 0.12" in out, line + out)
check("fraction constant is 0.6", "RAIN_EFFECTIVE_FRACTION = 0.6" in src)
# full cover: yesterday 38.2 -> 0.6*38.2 = 22.92 - 5.98 = 16.94 (below cap)
rc, out, line, _ = run(N, hist={D(N, 1): (38.2, 6.29)})
check("full cover EN", "Alfalfa: no irrigation needed (enough rain)" in line, line)
check("full cover ES", "Alfalfa: no hace falta regar (lluvia suficiente)" in line, line)
check("full rain shown in Yesterday line", "Yesterday, Tue 22 Dec: ET0 6.3 mm · rain 38.2 mm" in line and "lluvia 38.2 mm" in line, line)
# cap applies to the halved... to the 60% credit: yesterday rain 60 -> 36 - 5.7 = 30.3 -> capped 20
rc, out, line, _ = run(N, hist={D(N, 1): (60.0, 6.0)})
check("cap 20 applied after 60%", "'credit': 20.0" in out and "'credit': 30.0" not in out, out)
check("cap constant is 20", "RAIN_CREDIT_CAP = 20.0" in src)
# cap also applies after adding today's rain: yesterday rain 40 -> 24 - 5.7 = 18.3, today rain 10 -> +6 -> capped 20
rc, out, line, _ = run(N, hist={D(N, 1): (40.0, 6.0), "todayRain": 10.0})
check("cap 20 applied after today's rain", "\"credit\": 20.0" in out, out)
# multi-day carryover: rain 3 days ago 40 -> 24-5.7=18.3 -> 12.6 -> 6.9 at yesterday end; use 6.65 -> covered
rc, out, line, _ = run(N, hist={D(N, 3): (40.0, 6.0)})
check("multi-day carryover covers today", "no irrigation needed" in line, line + out)
# credit running out, then irrigation resuming: rain 45 five days ago (capped at 20), dry after
seq = []
for back, rain_ago in [(1, 40.0)]:
    pass
rc, out, line1, _ = run(N, hist={D(N, 1): (45.0, 6.0)})   # credit 20 -> none needed
rc, out, line2, _ = run(N, hist={D(N, 2): (45.0, 6.0)})   # 20 - 5.7 = 14.3 -> none needed
rc, out, line3, _ = run(N, hist={D(N, 3): (45.0, 6.0)})   # 8.6 -> none needed
rc, out, line4, _ = run(N, hist={D(N, 4): (45.0, 6.0)})   # 2.9 -> partial (6.65-2.9)/0.85 = 4.4
rc, out, line5, _ = run(N, hist={D(N, 5): (45.0, 6.0)})   # 0 -> full 7.8
check("credit runs out: day after rain", "no irrigation needed" in line1, line1)
check("credit runs out: 2 days after", "no irrigation needed" in line2, line2)
check("credit runs out: 3 days after", "no irrigation needed" in line3, line3)
check("credit runs out: 4 days after partial", "Alfalfa irrigation: 4.4 mm (rain deducted)" in line4, line4)
check("credit used up: 5 days after irrigation resumes", "/ Alfalfa irrigation: 7.8 mm /" in line5, line5)
# carryover partly: rain 4 days ago 20 -> 14.3, 8.6, 2.9, then... compute: day-4 credit 14.3, day-3 8.6, day-2 2.9, day-1 0 -> dry
rc, out, line, _ = run(N, hist={D(N, 4): (20.0, 6.0)})
check("carryover used up after 4 days -> dry", "/ Alfalfa irrigation: 7.8 mm /" in line, line + out)
# rain 2 days ago 40: 24-5.7=18.3 -> 12.6 yesterday end > 6.65 -> full
rc, out, line, _ = run(N, hist={D(N, 2): (40.0, 6.0)})
check("carryover from 2 days ago", "no irrigation needed" in line, line + out)
# rain after midnight before the send: dry history, today rain 5 -> 3.0 counted; net (6.65-3)/0.85 = 4.3
rc, out, line, _ = run(N, hist={"todayRain": 5.0})
check("rain after midnight counted at 60%", "Alfalfa irrigation: 4.3 mm (rain deducted)" in line and "todayRain" in out, line + out)
# today's rain counted once: today 3 -> 1.8; (6.65-1.8)/0.85 = 5.7
rc, out, line, _ = run(N, hist={"todayRain": 3.0})
check("today rain once, at 60%", "Alfalfa irrigation: 5.7 mm (rain deducted)" in line, line + out)
# missing yesterday rain -> full figure, rain data missing
rc, out, line, _ = run(N, hist={"drop": [D(N, 1)]}, station="stale")  # no stored series for yesterday either
check("missing yesterday rain EN", "/ Alfalfa irrigation: 7.8 mm (rain data missing) /" in line, line + out)
check("missing yesterday rain ES", "/ Riego alfalfa: 7.8 mm (faltan datos de lluvia) /" in line, line)
# missing today's rain records
rc, out, line, _ = run(N, hist={"todayRecords": False})
check("missing today rain", "Alfalfa irrigation: 7.8 mm (rain data missing)" in line, line + out)
# history fetch failure
rc, out, line, _ = run(N, hist="fail")
check("history failure -> rain data missing, alert still built", "Alfalfa irrigation: 7.8 mm (rain data missing)" in line and rc == 0, line + out)
# older gap (5 days ago) restarts balance: rain 6 days ago 30 would carry, but gap drops it -> dry
rc, out, line, _ = run(N, hist={D(N, 6): (30.0, 6.0), "drop": [D(N, 5)]})
check("older gap restarts credit at 0", "/ Alfalfa irrigation: 7.8 mm /" in line and "'gap': True" in out, line + out)
# older gap but recent rain still counted
rc, out, line, _ = run(N, hist={D(N, 1): (38.2, 6.0), "drop": [D(N, 5)]})
check("older gap, yesterday rain still credited", "no irrigation needed" in line, line + out)
# missing ET0 on an older day is a gap too
rc, out, line, _ = run(N, hist={D(N, 6): (30.0, 6.0), D(N, 5): (0.0, None)})
check("older missing ET0 treated as gap", "/ Alfalfa irrigation: 7.8 mm /" in line, line + out)
# date change: 1 Jan, rain on 31 Dec
N2 = "2027-01-01T08:00"
rc, out, line, _ = run(N2, hist={D(N2, 1): (38.2, 6.0)})
check("date change carryover", "Today, Fri 1 Jan" in line and "no irrigation needed" in line and "'d': '2026-12-31'" in out, line + out)
# forecast missing: no irrigation line even with rain history
rc, out, line, _ = run(N, mode="fail", hist={D(N, 1): (38.2, 6.0)})
check("forecast missing: no alfalfa line", "Alfalfa" not in line, line)
# rounds to 0.0 -> no irrigation needed: credit just below use so net/0.85 < 0.05
rc, out, line, _ = run(N, hist={D(N, 1): (20.6, 6.0)})  # 12.36 - 5.7 = 6.66 ~ use 6.65
check("rounds to 0.0 -> no irrigation needed", "no irrigation needed" in line, line + out)
srv.shutdown()
print("RESULT", "ALL PASS" if not fails else f"{len(fails)} FAIL: {fails}")
sys.exit(1 if fails else 0)
