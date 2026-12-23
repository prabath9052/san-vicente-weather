#!/usr/bin/env python3
"""Tests for the forecast-only daily ET0 alert (eto_daily.py, DRY_RUN, no push, no Firestore).
Covers: normal, fetch failure, timeout, missing/null value, secondary daily source, date boundary,
both languages, dedupe (first day after update, late backups), old yesterday value never used."""
import json, os, shutil, subprocess, sys, tempfile, threading, time, datetime as dt
from http.server import BaseHTTPRequestHandler, HTTPServer
HERE = os.path.dirname(os.path.abspath(__file__)); REPO = os.path.dirname(HERE)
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
def run(now, state=None, mode="ok", station=True, extra=None):
    d = tempfile.mkdtemp(); os.makedirs(os.path.join(d, "data"))
    for f in ["station.json", "station-series.json"]:
        if station and os.path.exists(os.path.join(REPO, "data", f)): shutil.copy(os.path.join(REPO, "data", f), os.path.join(d, "data", f))
    stf = os.path.join(d, "data", "eto-state.json")
    if state is not None: json.dump(state, open(stf, "w"))
    MODE.update(m=mode, day=now[:10], calls=0)
    env = dict(os.environ, DRY_RUN="1", STATE_FILE=stf, ETO_NOW=now, ETO_FORECAST_URL=URL, ETO_FORECAST_RETRY_WAIT="0.1", ETO_FORECAST_TIMEOUT="1")
    env.pop("TEST", None); env.update(extra or {})
    t0 = time.time(); p = subprocess.run([sys.executable, os.path.join(HERE, "eto_daily.py")], cwd=d, env=env, capture_output=True, text=True, timeout=120)
    out = p.stdout + p.stderr
    line = next((l for l in out.splitlines() if l.startswith("message:")), "")
    return p.returncode, out, line, time.time() - t0
# normal
rc, out, line, _ = run("2026-12-24T08:00")
check("normal EN", "🌱 Forecast ET0 today | Thu 24 Dec: ET0 7.0 mm (forecast)" in line, line)
check("normal ES", "🌱 Pronóstico de ET0 de hoy | jue 24 dic: ET0 7.0 mm (pronóstico)" in line, line)
check("no yesterday / rain in text", "yesterday" not in line.lower() and "ayer" not in line.lower() and "rain" not in line and "lluvia" not in line, line)
# late backup same day still labels today
rc, out, line, _ = run("2026-12-24T10:05")
check("late run labels today", "Thu 24 Dec: ET0 7.0 mm (forecast)" in line, line)
# fetch failure -> honest notice, still produced, bounded time
rc, out, line, el = run("2026-12-24T08:00", mode="fail")
check("fetch failure notice EN/ES", "Thu 24 Dec: ET0 forecast not available" in line and "jue 24 dic: pronóstico de ET0 no disponible" in line, line + out)
check("fetch failure exit 0", rc == 0, out)
check("fetch failure retried 3x", MODE["calls"] == 3, MODE["calls"])
# timeout
rc, out, line, el = run("2026-12-24T08:00", mode="slow")
check("timeout -> notice", "ET0 forecast not available" in line, line)
check("timeout bounded (<15 s)", el < 15, el)
# all null
rc, out, line, _ = run("2026-12-24T08:00", mode="null")
check("null values -> notice", "ET0 forecast not available" in line and "6." not in line, line)
# hourly missing -> secondary daily
rc, out, line, _ = run("2026-12-24T08:00", mode="hourly_null")
check("secondary daily source", "ET0 7.1 mm (forecast)" in line and "open-meteo daily" in out, line + out)
# no station data at all: forecast alert still produced
rc, out, line, _ = run("2026-12-24T08:00", station=False)
check("no station.json still alerts", "ET0 7.0 mm (forecast)" in line, out)
# date boundary: 31 Dec -> 1 Jan, and month/year change
rc, out, line, _ = run("2027-01-01T08:00")
check("new year boundary", "Fri 1 Jan: ET0 7.0 mm (forecast)" in line and "vie 1 ene" in line, line)
rc, out, line, _ = run("2026-12-31T23:30")
check("late 31 Dec labels 31 Dec", "Thu 31 Dec" in line, line)
# before 08:00 skip
rc, out, line, _ = run("2026-12-24T07:30")
check("before 08:00 skips", "before 08:00" in out and not line, out)
# dedupe: old meaning lastSentDate = yesterday -> first day after update, late backup skips
rc, out, line, _ = run("2026-12-24T08:20", state={"lastSentDate": "2026-12-23"})
check("late backup skips (state = yesterday)", "already sent" in out and not line, out)
# previous day's send (lastSentDate = day before yesterday) -> sends
rc, out, line, _ = run("2026-12-24T08:00", state={"lastSentDate": "2026-12-22"})
check("new day sends", "Thu 24 Dec" in line, out)
# state stored as today (defensive) -> skip
rc, out, line, _ = run("2026-12-24T09:00", state={"lastSentDate": "2026-12-24"})
check("state = today skips", "already sent" in out, out)
srv.shutdown()
print("RESULT", "ALL PASS" if not fails else f"{len(fails)} FAIL: {fails}")
sys.exit(1 if fails else 0)
