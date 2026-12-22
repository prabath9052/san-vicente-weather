#!/usr/bin/env python3
"""Tests for scripts/eto_dispatch.py (station loop starts the daily ET0 workflow at 08:00 ART) and for the eto_check
hook in .github/workflows/station.yml. Fake GitHub API only: never dispatches for real, no network, no secrets."""
import os, sys, json, io, shutil, subprocess, tempfile, contextlib, datetime as dt
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE); ROOT = os.path.dirname(HERE)
import eto_dispatch as E
def ok(c, m):
    if not c: raise AssertionError(m)
TZ = E.TZ
def at(h, m=0, d=22, mon=12): return dt.datetime(2026, mon, d, h, m, tzinfo=TZ)
def run(h, m=0, d=22, status="completed", concl="success", ev="schedule", i=1):
    return {"id": i, "status": status, "conclusion": concl if status == "completed" else None, "event": ev,
            "created_at": at(h, m, d).astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
B = {"GITHUB_REF": "refs/heads/main", "DEFAULT_BRANCH": "main"}

# 1 time windows (ART)
ok(E.decide(B, [], at(0, 30))[0] == "wait", "00:30: wait")
ok(E.decide(B, [], at(7, 59)) == ("wait", "before 08:00 ART"), "07:59: wait")
ok(E.decide(B, [], at(8, 0))[0] == "dispatch", "08:00 sharp: dispatch")
ok(E.decide(B, [], at(8, 3))[0] == "dispatch", "08:03: dispatch")
ok(E.decide(B, [], at(23, 50))[0] == "dispatch", "late in the day, nothing yet: dispatch (better late than never)")
# UTC input is converted to ART: 11:00 UTC = 08:00 ART
ok(E.decide(B, [], dt.datetime(2026, 12, 22, 10, 59, tzinfo=dt.timezone.utc))[0] == "wait", "07:59 ART from UTC")
ok(E.decide(B, [], dt.datetime(2026, 12, 22, 11, 0, tzinfo=dt.timezone.utc))[0] == "dispatch", "08:00 ART from UTC")

# 2 early-morning delayed crons from the previous day
ok(E.decide(B, [run(1, 36), run(4, 12)], at(8, 1))[0] == "dispatch", "delayed crons at 01:36 / 04:12 ART skipped before 08:00 -> don't count")
ok(E.decide(B, [run(6, 39)], at(8, 1))[0] == "dispatch", "06:39 ART: no wait-until-08:00, skipped -> don't count")
ok(E.decide(B, [run(6, 40, status="in_progress")], at(7, 0))[0] == "wait", "before 08:00 nothing happens anyway")
ok(E.decide(B, [run(6, 40, status="in_progress")], at(8, 1))[0] == "wait", "06:40 run sleeping until 08:00 -> wait")
ok(E.decide(B, [run(7, 30)], at(8, 5))[0] == "done", "07:30 run waited until 08:00 and sent -> today's run exists")
ok(E.decide(B, [run(8, 0)], at(8, 20))[0] == "done", "08:00 cron run exists")
ok(E.decide(B, [run(8, 2, ev="workflow_dispatch")], at(12, 0))[0] == "done", "already dispatched today (e.g. previous station run) -> no second dispatch")
# 3 yesterday's runs never count (incl. yesterday late evening), tomorrow handled by date change
ok(E.decide(B, [run(16, 37, d=21), run(23, 59, d=21)], at(8, 1))[0] == "dispatch", "yesterday's runs don't count")
ok(E.decide(dict(B), [run(8, 2, d=22)], at(8, 5, d=23))[0] == "dispatch", "next day: yesterday's dispatched run doesn't count")
# 4 dedupe / busy runs
for st in ("queued", "in_progress", "pending", "waiting", "requested"):
    ok(E.decide(B, [run(7, 50, status=st)], at(8, 1))[0] == "wait", "busy " + st)
ok(E.decide(B, [run(16, 0, d=21, status="queued")], at(8, 1))[0] == "wait", "any queued ET0 run blocks (even an old one)")
ok(E.decide(B, [run(8, 1, concl="failure")], at(9, 0))[0] == "done", "failed run today: leave retries to eto.yml cron backups")
ok(E.decide(B, [run(8, 1, concl="timed_out")], at(9, 0))[0] == "done", "timed out today")
ok(E.decide(B, [run(8, 1, concl="cancelled"), run(8, 2, concl="skipped")], at(9, 0))[0] == "dispatch", "cancelled/skipped runs don't count")
ok(E.decide(B, [run(8, 1, status="completed", concl=None)], at(9, 0))[0] == "done", "completed without conclusion counts")
ok(len(E.today_runs([{"id": 9, "status": "completed", "conclusion": "success", "created_at": "garbage"}], at(9))) == 0, "bad timestamp ignored")
# 5 guards: test run, kill switch, non-main branch, done flag, max tries
ok(E.decide(dict(B, FORCE_THRESHOLD="5"), [], at(9))[0] == "done", "station test run")
for v in ("off", "OFF", " off ", "0", "false", "no"): ok(E.decide(dict(B, ETO_DISPATCH=v), [], at(9))[0] == "done", "kill switch " + v)
ok(E.decide(dict(B, ETO_DISPATCH="on"), [], at(9))[0] == "dispatch", "switch on")
ok(E.decide(dict(B, GITHUB_REF="refs/heads/fix-eto-timing"), [], at(9))[0] == "done", "preview branch never dispatches")
ok(E.decide({"GITHUB_REF": "refs/heads/master", "DEFAULT_BRANCH": "master"}, [], at(9))[0] == "dispatch", "default branch name respected")
ok(E.decide(dict(B, ETO_DONE="1"), [], at(9))[0] == "done", "settled today")
ok(E.decide(dict(B, ETO_TRIES="2"), [], at(9))[0] == "dispatch", "2 failed attempts: try again")
ok(E.decide(dict(B, ETO_TRIES="3"), [], at(9))[0] == "done", "3 failed attempts: stop for today")

# 6 main() with a fake API
calls = []
MODE = {"list": [], "list_err": None, "post_err": None}
def fake(method, path, body=None):
    calls.append((method, path, body))
    if method == "GET":
        if MODE["list_err"]: raise MODE["list_err"]
        return {"workflow_runs": MODE["list"]}
    if MODE["post_err"]: raise MODE["post_err"]
    return {}
E.api = fake
def go(**env):
    calls.clear(); buf = io.StringIO()
    base = dict(B, GITHUB_REPOSITORY="o/r", GITHUB_TOKEN="SECRET-TOKEN-XYZ")
    saved = dict(os.environ)
    for k in ("FORCE_THRESHOLD", "ETO_DISPATCH", "ETO_DONE", "ETO_TRIES", "DRY_RUN", "SIM_NOW"): os.environ.pop(k, None)
    os.environ.update(base, **env)
    try:
        with contextlib.redirect_stdout(buf): rc = E.main()
    finally:
        os.environ.clear(); os.environ.update(saved)
    out = buf.getvalue(); ok("SECRET-TOKEN" not in out, "token printed"); return rc, out
import urllib.error
MODE.update(list=[], list_err=None, post_err=None)
rc, out = go(SIM_NOW=at(8, 1).isoformat())
posts = [c for c in calls if c[0] == "POST"]
ok(rc == 0 and len(posts) == 1, (out, calls))
ok(posts[0][1] == "/repos/o/r/actions/workflows/eto.yml/dispatches", posts)
ok(posts[0][2] == {"ref": "main", "inputs": {"test": "false"}}, "must dispatch with test=false (workflow_dispatch default test=true!)")
ok("eto-dispatch: done 2026-12-22" in out and "started eto.yml" in out, out)
g = [c for c in calls if c[0] == "GET"][0][1]
ok("created=%3E%3D2026-12-22T08:40:00Z" in g, ("lists from 05:40 ART = 08:40 UTC", g))
rc, out = go(SIM_NOW=at(7, 30).isoformat()); ok(not calls and "done" not in out, "07:30: no API calls")
MODE["list"] = [run(2, 0)]
rc, out = go(SIM_NOW=at(8, 1).isoformat()); ok(len([c for c in calls if c[0] == "POST"]) == 1, "early delayed cron ignored -> dispatch")
MODE["list"] = [run(7, 15)]
rc, out = go(SIM_NOW=at(8, 1).isoformat()); ok(not [c for c in calls if c[0] == "POST"] and "already exists" in out and "done" in out, out)
MODE["list"] = [run(8, 0, status="in_progress")]
rc, out = go(SIM_NOW=at(8, 4).isoformat()); ok(not [c for c in calls if c[0] == "POST"] and "done" not in out, "in progress -> wait, not settled")
MODE["list"] = []
MODE["list_err"] = urllib.error.HTTPError("u", 403, "forbidden", {}, None)
rc, out = go(SIM_NOW=at(8, 1).isoformat()); ok(rc == 0 and not [c for c in calls if c[0] == "POST"] and "fail closed" in out and "done" not in out, out)
MODE["list_err"] = OSError("network")
rc, out = go(SIM_NOW=at(8, 1).isoformat()); ok(not [c for c in calls if c[0] == "POST"] and "fail closed" in out, out)
MODE["list_err"] = None
MODE["post_err"] = urllib.error.HTTPError("u", 500, "err", {}, None)
rc, out = go(SIM_NOW=at(8, 1).isoformat()); ok(rc == 0 and "attempt 2026-12-22" in out and "done" not in out and "will retry" in out, out)
MODE["post_err"] = None
rc, out = go(SIM_NOW=at(8, 1).isoformat(), ETO_TRIES="3"); ok(not calls and "done" in out, "max tries")
rc, out = go(SIM_NOW=at(8, 1).isoformat(), DRY_RUN="1"); ok(not [c for c in calls if c[0] == "POST"] and "DRY_RUN" in out, out)
rc, out = go(SIM_NOW=at(8, 1).isoformat(), ETO_DISPATCH="off"); ok(not calls, "kill switch: no API calls")
rc, out = go(SIM_NOW=at(8, 1).isoformat(), GITHUB_REF="refs/heads/fix-eto-timing"); ok(not calls, "branch: no API calls")
rc, out = go(SIM_NOW=at(8, 1).isoformat(), FORCE_THRESHOLD="9"); ok(not calls, "test run: no API calls")

# 7 the station.yml loop hook, run with stub scripts (shortened times)
wf = open(os.path.join(ROOT, ".github/workflows/station.yml")).read()
ok("ETO_DISPATCH: ${{ vars.ETO_DISPATCH }}" in wf and "eto_check" in wf and "actions: write" in wf, "workflow wiring")
eto_wf = open(os.path.join(ROOT, ".github/workflows/eto.yml")).read()
ok("schedule:" in eto_wf and "default: true" in eto_wf, "eto.yml cron kept; documents the test default")
script = wf.split("        run: |\n", 1)[1].split("\n      # the run stopped early")[0]
script = "\n".join(l[10:] for l in script.splitlines())
script = script.replace("330*60", "6").replace("12*60", "3").replace("sleep 150", "sleep 1").replace("-ge 600 ]", "-ge 3 ]")
def loop(stub_body, extra_env=None):
    t = tempfile.mkdtemp(); os.makedirs(t + "/scripts"); os.makedirs(t + "/data"); log = t + "/calls.log"
    for n in ("fs_pull", "fetch_station", "wind_alert", "humidity_alert", "verify", "fs_sync", "station_health", "smn_alerts", "station_chain"):
        open(f"{t}/scripts/{n}.py", "w").write(f"open({log!r},'a').write('{n}\\n')\n" +
            ("import json,time;json.dump({'observed':str(int(time.time()//3))},open('data/station.json','w'))\n" if n == "fetch_station" else ""))
    open(t + "/scripts/eto_dispatch.py", "w").write(stub_body.replace("LOG", repr(log)))
    shutil.copy(os.path.join(HERE, "heartbeat.py"), t + "/scripts/heartbeat.py")
    json.dump({"observed": "0"}, open(t + "/data/station.json", "w"))
    genv = t + "/genv"; open(genv, "w").close()
    env = {k: v for k, v in os.environ.items() if k not in ("GITHUB_TOKEN", "FORCE_THRESHOLD", "MODE")}; env.update(GITHUB_ENV=genv)
    env.update(extra_env or {})
    r = subprocess.run(["bash", "-e", "-c", script], cwd=t, env=env, capture_output=True, text=True, timeout=60)
    L = open(log).read().splitlines(); shutil.rmtree(t)
    return r, L
now_art = dt.datetime.now(TZ); after8 = now_art.hour >= 8
# stub says 'done' -> called once only
r, L = loop("import os\nopen(LOG,'a').write('eto '+os.environ.get('ETO_TRIES','')+'\\n')\nprint('eto-dispatch: done ' + __import__('datetime').datetime.now(__import__('datetime').timezone(__import__('datetime').timedelta(hours=-3))).date().isoformat())\n")
ok(r.returncode == 0, (r.stdout, r.stderr))
n_eto = sum(1 for l in L if l.startswith("eto "))
ok(n_eto == (1 if after8 else 0), ("done -> once per day" if after8 else "before 08:00 -> never called", L, now_art))
ok(any(l.startswith("station_health") for l in L) and any(l.startswith("station_chain") for l in L), "polling + chain unaffected")
# stub crashes -> loop still finishes, retried every pass, chain still runs
r, L = loop("import sys\nopen(LOG,'a').write('eto crash\\n')\nsys.exit(3)\n")
ok(r.returncode == 0 and any(l.startswith("station_chain") for l in L), ("crash non-fatal", r.stderr))
ok(sum(1 for l in L if l == "eto crash") == (sum(1 for l in L if l.startswith("fetch_station")) if after8 else 0), ("crash retried each pass", L))
# stub reports a failed attempt -> ETO_TRIES increases
r, L = loop("import os\nopen(LOG,'a').write('eto tries='+os.environ.get('ETO_TRIES','')+'\\n')\nprint('eto-dispatch: attempt ' + __import__('datetime').datetime.now(__import__('datetime').timezone(__import__('datetime').timedelta(hours=-3))).date().isoformat())\n")
tries = [l for l in L if l.startswith("eto tries=")]
ok(r.returncode == 0 and (not after8 or tries[:3] == ["eto tries=0", "eto tries=1", "eto tries=2"]), tries)
# station test run: never calls eto_dispatch
r, L = loop("open(LOG,'a').write('eto called\\n')\n", {"FORCE_THRESHOLD": "1"})
ok(r.returncode == 0 and not any(l.startswith("eto") for l in L), ("test run", L))
print("eto_dispatch: all checks passed", "(loop checks ran in the after-08:00 ART branch)" if after8 else "(loop checks ran before 08:00 ART)")
