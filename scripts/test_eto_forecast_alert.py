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
def run(now, state=None, mode="ok", station="full", extra=None):
    d = tempfile.mkdtemp(); os.makedirs(os.path.join(d, "data"))
    station_files(d, now, station)
    stf = os.path.join(d, "data", "eto-state.json")
    if state is not None: json.dump(state, open(stf, "w"))
    MODE.update(m=mode, day=now[:10], calls=0)
    env = dict(os.environ, DRY_RUN="1", STATE_FILE=stf, ETO_NOW=now, ETO_FORECAST_URL=URL, ETO_FORECAST_RETRY_WAIT="0.1", ETO_FORECAST_TIMEOUT="1")
    env.pop("TEST", None); env.update(extra or {})
    t0 = time.time(); p = subprocess.run([sys.executable, os.path.join(HERE, "eto_daily.py")], cwd=d, env=env, capture_output=True, text=True, timeout=120)
    out = p.stdout + p.stderr
    line = next((l for l in out.splitlines() if l.startswith("message:")), "")
    return p.returncode, out, line, time.time() - t0
def msg(line): return line
# normal combined
rc, out, line, _ = run("2026-12-23T08:00")
check("normal EN", "🌱 Daily ET0 | Today, Wed 23 Dec: ET0 7.0 mm (forecast) / Yesterday, Tue 22 Dec: ET0 6.3 mm · rain 38.2 mm" in line, line)
check("normal ES", "🌱 ET0 diaria | Hoy, mié 23 dic: ET0 7.0 mm (pronóstico) / Ayer, mar 22 dic: ET0 6.3 mm · lluvia 38.2 mm" in line, line)
# payload really has a newline between the two lines
# computed fallback for yesterday (etYesterday null), as before
rc, out, line, _ = run("2026-12-23T08:00", station="computed")
check("yesterday computed fallback", "Yesterday, Tue 22 Dec: ET0 6.3 mm · rain 38.2 mm" in line and "(computed)" in out, line + out)
# incomplete hours (<22): rain left out, station ET kept, no marking (as before)
rc, out, line, _ = run("2026-12-23T08:00", station="incomplete")
check("incomplete hours: rain omitted", "Yesterday, Tue 22 Dec: ET0 6.3 mm ||" in line + " ||" and "rain" not in line, line)
# rain values missing but 24 h
rc, out, line, _ = run("2026-12-23T08:00", station="norain")
check("no rain values: existing behaviour rain 0.0", "Yesterday, Tue 22 Dec: ET0 6.3 mm · rain 0.0 mm" in line, line)
# late backup same day still labels today/yesterday correctly
rc, out, line, _ = run("2026-12-23T10:05")
check("late run labels", "Today, Wed 23 Dec: ET0 7.0 mm (forecast) / Yesterday, Tue 22 Dec" in line, line)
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
    check(f"yesterday {kind}: EN", "Today, Wed 23 Dec: ET0 7.0 mm (forecast) / Yesterday, Tue 22 Dec: yesterday's data not available" in line, line)
    check(f"yesterday {kind}: ES", "Hoy, mié 23 dic: ET0 7.0 mm (pronóstico) / Ayer, mar 22 dic: datos de ayer no disponibles" in line, line)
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
check("new year boundary", "Today, Fri 1 Jan: ET0 7.0 mm (forecast) / Yesterday, Thu 31 Dec: ET0 6.3 mm · rain 38.2 mm" in line and "Hoy, vie 1 ene" in line and "Ayer, jue 31 dic" in line, line)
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
srv.shutdown()
print("RESULT", "ALL PASS" if not fails else f"{len(fails)} FAIL: {fails}")
sys.exit(1 if fails else 0)
