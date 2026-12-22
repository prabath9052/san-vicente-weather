#!/usr/bin/env python3
"""Offline tests for smn_alerts.py with saved CAP samples (scripts/testdata/smn). No network, no secrets, never sends."""
import os, sys, json, tempfile, subprocess, datetime as dt
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE)
import smn_alerts as S
D = os.path.join(HERE, "testdata", "smn"); TZ = S.TZ
def ok(c, m):
    if not c: raise AssertionError(m)
def cap(name, url=None):
    return S.parse_cap(open(os.path.join(D, name), "rb").read(), url or "https://ssl.smn.gob.ar/feeds/CAP/" + ("avisocortoplazo/" if name.startswith("short") else "xml_generados/") + name)
NOW = dt.datetime(2026, 11, 16, 16, 30, tzinfo=TZ)
# feed
F = S.parse_feed(open(os.path.join(D, "feed.xml"), "rb").read()); ok(len(F) == 5 and F[0]["link"].endswith("2026_11_16_2015_cap_es.xml"), F)
# department lists (accents, case, abbreviations with dots)
d = S.depts("LA RIOJA: GRAL BELGRANO - GRAL JUAN F.  QUIROGA - ROSARIO V.  PENALOZA. CORDOBA: MINAS. "); ok(d.get("CORDOBA") == ["MINAS"] and "LA RIOJA" in d, d)
ok("SAN ALBERTO" in S.depts("Córdoba: Pocho - san alberto - San Javier.")["CORDOBA"], "accent/case-insensitive")
# 1 matching San Alberto short-term warning (SIMULATED sample) -> by name; UTC quirk corrected when first seen
a = cap("short_SIMULATED_sanalberto_2026_11_16_2015_cap_es.xml"); ok(a["kind"] == "short" and a["level"] == "orange", a)
ok(S.match(a) == "name", S.match(a)); a = S.fix_utc(a, NOW); ok(a.get("utcFix") and a["onset"].startswith("2026-11-16T17:15") and a["expires"].startswith("2026-11-16T18:15"), a)
ok(S.active(a, NOW), "active at 16:30"); ok(not S.active(a, dt.datetime(2026, 11, 16, 18, 20, tzinfo=TZ)), "expired at 18:20")
# 2 non-matching: the real Minas short-term warning (its polygon does not contain the station either)
m = cap("short_minas_2026_11_16_1903_cap_es.xml"); ok(S.match(m) is None, "Minas must not match")
# name list wins over the polygon: Minas listed but polygon covering the station -> no match
m2 = dict(m, polys=[[(-31, -66), (-31, -65), (-32.5, -65), (-32.5, -66), (-31, -66)]]); ok(S.match(m2) is None, "department list decides")
# real yellow/orange alerts (polygons only): Cordillera zones contain the station, Llanura 71 does not
o = cap("alert_orange_storms_cordillera_8.xml"); y = cap("alert_yellow_storms_cordillera_20.xml"); l = cap("alert_yellow_storms_llanura_71.xml")
ok((o["level"], S.match(o)) == ("orange", "polygon"), o["level"]); ok((y["level"], S.match(y)) == ("yellow", "polygon"), y["level"]); ok(S.match(l) is None, "Llanura 71")
ok(S.fix_utc(dict(o), NOW)["onset"] == o["onset"], "regular alerts are not shifted")
# 3 expired one is ignored
ok(not S.active(o, dt.datetime(2026, 11, 17, 3, 0, tzinfo=TZ)) and S.active(y, dt.datetime(2026, 11, 17, 3, 0, tzinfo=TZ)), "expiry")
ok(not S.active(dict(o, msgType="Cancel"), NOW), "cancelled"); ok(not S.active(dict(o, status="Test"), NOW), "test messages")
# 4 dedupe / state machine
st, p = S.step({}, [o, y], NOW); ok([(k, x["level"]) for k, x in p] == [("start", "orange")], p)   # yellow block right after the orange one: covered
st, p = S.step(st, [o, y], NOW); ok(p == [], "no duplicate on the next check")
o2 = dict(o, id=o["id"] + ".upd"); st, p = S.step(st, [o2, y], NOW); ok(p == [], "re-issued update of the same alert: no push")
r = dict(o, id="red1", level="red"); st, p = S.step(st, [o2, y, r], NOW); ok([(k, x["level"]) for k, x in p] == [("upgrade", "red")], p)
st, p = S.step(st, [a], NOW); ok([(k, x["kind"]) for k, x in p] == [("start", "short")], "a short-term warning is pushed separately")
st, p = S.step(st, [], NOW); ok([k for k, _ in p] == ["end"], p); st, p = S.step(st, [], NOW); ok(p == [], "'ended' once")
st2, p = S.step({}, [], NOW); ok(p == [], "nothing, nothing")
# push wording EN/ES
for kind, x in (("start", o), ("upgrade", r), ("start", a), ("end", None)):
    for lang in ("en", "es"):
        t, b = S.message(kind, x, lang); ok(t and b and "spray" not in (t + b).lower() and "pulveri" not in (t + b).lower(), (t, b))
ok(S.message("start", o, "en") == ("⚠️ SMN orange alert: Storms", "San Alberto (Córdoba) · Mon 16 Nov 15:00 – Tue 17 Nov 02:59 ART. Tap for details."), S.message("start", o, "en"))
ok(S.message("start", o, "es")[0] == "⚠️ Alerta naranja del SMN: Tormentas", S.message("start", o, "es"))
ok(S.message("start", a, "en")[0] == "⛈️ SMN short-term warning (orange): severe storms", S.message("start", a, "en"))
# 5 end-to-end dry run of main() with the saved feed: never sends, writes the app file, dedupes across runs, 'ended' once
t = tempfile.mkdtemp(); os.makedirs(t + "/data")
env = {k: v for k, v in os.environ.items() if k not in ("VAPID_PRIVATE_KEY", "FB_BOT_PASSWORD", "SMN_MT")}
env.update(DRY_RUN="1", FEED_FILE=os.path.join(D, "feed.xml"), CAP_DIR=D, CAP_MAP=os.path.join(D, "urlmap.json"))
run = lambda now: subprocess.run([sys.executable, os.path.join(HERE, "smn_alerts.py")], cwd=t, env=dict(env, SIM_NOW=now), capture_output=True, text=True)
x = run("2026-11-16T16:30:00-03:00"); ok(x.returncode == 0 and x.stdout.count("would push") == 2, x.stdout + x.stderr)
out = json.load(open(t + "/data/smn-alerts.json")); ok([(z["kind"], z["level"]) for z in out["alerts"]] == [("alert", "orange"), ("short", "orange"), ("alert", "yellow")], out["alerts"])
ok(all(z["en"] and z["en"]["how"] == "dict" and z["en"]["description"] and z["en"]["instruction"] for z in out["alerts"]), [z.get("en") for z in out["alerts"]])
ok(out["source"].endswith("(CC BY 2.5 AR)") and out["alerts"][2]["description"].startswith("El área") and out["alerts"][2]["en"]["description"].startswith("The area"), "Spanish kept + English added")
x = run("2026-11-16T16:45:00-03:00"); ok("pushes: 0" in x.stdout, x.stdout)
x = run("2026-11-17T10:00:00-03:00"); ok("would push end" in x.stdout and json.load(open(t + "/data/smn-alerts.json"))["alerts"] == [], x.stdout)
x = run("2026-11-17T10:15:00-03:00"); ok("pushes: 0" in x.stdout, x.stdout)

# 6 resilient downloads (fix-smn-retries): retries with backoff, status codes in logs, lower concurrency. No network, no sleeps.
import io, contextlib, urllib.error, threading, xml.etree.ElementTree as ET
S._sleep = lambda s: SLEEPS.append(s); SLEEPS = []
def http(code): return urllib.error.HTTPError("https://ssl.smn.gob.ar/x", code, "err", {}, None)
FEED_OK = open(os.path.join(D, "feed.xml"), "rb").read()
HTML = b"<!DOCTYPE html><html><body>503 Service Unavailable<br></body></html>"   # not well-formed XML -> ParseError
def seq(*items):
    it = list(items); calls = []
    def f(url, timeout=20):
        calls.append(url); x = it.pop(0) if len(it) > 1 else it[0]
        if isinstance(x, Exception): raise x
        return x
    f.calls = calls; return f
def run_load(fetch_fn):
    S.fetch = fetch_fn; S._budget["end"] = None; buf = io.StringIO()
    old = {k: os.environ.pop(k) for k in ("FEED_FILE", "CAP_DIR", "CAP_MAP") if k in os.environ}
    try:
        with contextlib.redirect_stdout(buf):
            try: r = S.load_sources({}, NOW); err = None
            except Exception as e: r = None; err = e
    finally: os.environ.update(old)
    return r, err, buf.getvalue()
real_fetch = S.fetch
ok(S.CAP_WORKERS == 3 and S.ATTEMPTS == 3, (S.CAP_WORKERS, S.ATTEMPTS))
# feed ParseError (HTML page) then OK
SLEEPS.clear(); f = seq(HTML, HTML, FEED_OK)
# CAP downloads after the feed: serve saved files
mp = json.load(open(os.path.join(D, "urlmap.json")))
def with_caps(feed_seq):
    base = seq(*feed_seq)
    def f(url, timeout=20):
        if url == S.FEED: return base(url)
        name = mp.get(url.rsplit("/", 1)[1], url.rsplit("/", 1)[1]); return open(os.path.join(D, name), "rb").read()
    f.base = base; return f
f = with_caps([HTML, FEED_OK]); r, err, out = run_load(f)
ok(err is None and len(f.base.calls) == 2 and "feed ParseError, retry 1/2" in out and len(SLEEPS) == 1, (err, out, SLEEPS))
# feed ParseError fails cleanly after 3 attempts
SLEEPS.clear(); f = with_caps([HTML]); r, err, out = run_load(f)
ok(isinstance(err, ET.ParseError) and len(f.base.calls) == 3 and len(SLEEPS) == 2, (err, len(f.base.calls), SLEEPS))
# transient HTTP 503 / 429 on the feed succeed on retry
for code in (503, 429, 500):
    SLEEPS.clear(); f = with_caps([http(code), FEED_OK]); r, err, out = run_load(f)
    ok(err is None and len(f.base.calls) == 2 and f"HTTPError {code}" in out, (code, err, out))
# transient failure after max retries -> raised, status logged by main's caller via errtxt
SLEEPS.clear(); f = with_caps([http(503)]); r, err, out = run_load(f)
ok(isinstance(err, urllib.error.HTTPError) and err.code == 503 and len(f.base.calls) == 3 and S.errtxt(err) == "HTTPError 503", (err, len(f.base.calls)))
# network / timeout errors are retried
for ex in (urllib.error.URLError("down"), TimeoutError("t"), ConnectionResetError("r")):
    SLEEPS.clear(); f = with_caps([ex, FEED_OK]); r, err, out = run_load(f)
    ok(err is None and len(f.base.calls) == 2, (ex, err, out))
# non-retryable 404 / 400 / 403 fail immediately
for code in (404, 400, 403):
    SLEEPS.clear(); f = with_caps([http(code), FEED_OK]); r, err, out = run_load(f)
    ok(isinstance(err, urllib.error.HTTPError) and len(f.base.calls) == 1 and SLEEPS == [] and "retry" not in out, (code, len(f.base.calls), out))
ok(not S.transient(http(404)) and S.transient(http(503)) and S.transient(http(429)) and not S.transient(ValueError()), "transient()")
# retry budget exhausted -> no retry
S._budget["end"] = 0
SLEEPS.clear()
try: S.with_retry(lambda: (_ for _ in ()).throw(http(503)), "x"); raised = False
except urllib.error.HTTPError: raised = True
ok(raised and SLEEPS == [], "budget exhausted: no retry"); S._budget["end"] = None
# CAP download: 503 then OK -> parsed; 404 logged with status and not retried; HTML CAP retried once
cap_calls = {}
def caps_fetch(url, timeout=20):
    if url == S.FEED: return FEED_OK
    n = url.rsplit("/", 1)[1]; cap_calls[n] = cap_calls.get(n, 0) + 1
    if "2015" in n and cap_calls[n] == 1: raise http(503)
    name = mp.get(n, n); return open(os.path.join(D, name), "rb").read()
SLEEPS.clear(); r, err, out = run_load(caps_fetch)
ok(err is None and any("2015" in k and v == 2 for k, v in cap_calls.items()) and "HTTPError 503, retry 1/2" in out, (err, cap_calls, out))
alerts = r[0]; ok(len(alerts) >= 1, "alerts still found after a retried CAP")
def caps_404(url, timeout=20):
    if url == S.FEED: return FEED_OK
    n = url.rsplit("/", 1)[1]; cap_calls[n] = cap_calls.get(n, 0) + 1; raise http(404)
cap_calls.clear(); SLEEPS.clear(); r, err, out = run_load(caps_404)
ok(err is None and all(v == 1 for v in cap_calls.values()) and "CAP failed" in out and "HTTPError 404" in out and SLEEPS == [], (cap_calls, out))
def caps_html(url, timeout=20):
    if url == S.FEED: return FEED_OK
    n = url.rsplit("/", 1)[1]; cap_calls[n] = cap_calls.get(n, 0) + 1
    name = mp.get(n, n)
    if cap_calls[n] == 1: return HTML
    return open(os.path.join(D, name), "rb").read()
cap_calls.clear(); SLEEPS.clear(); r, err, out = run_load(caps_html)
ok(err is None and all(v == 2 for v in cap_calls.values()) and "CAP failed" not in out and len(r[0]) >= 1, (cap_calls, out))
# concurrency: never more than CAP_WORKERS downloads at once
live = {"n": 0, "max": 0}; lk = threading.Lock()
def caps_slow(url, timeout=20):
    if url == S.FEED: return FEED_OK
    with lk: live["n"] += 1; live["max"] = max(live["max"], live["n"])
    time.sleep(0.02)
    with lk: live["n"] -= 1
    n = url.rsplit("/", 1)[1]; return open(os.path.join(D, mp.get(n, n)), "rb").read()
import time
r, err, out = run_load(caps_slow)
ok(err is None and 1 <= live["max"] <= 3, ("max parallel", live))
S.fetch = real_fetch
print("smn_alerts: all checks passed")
