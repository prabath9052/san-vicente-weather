#!/usr/bin/env python3
"""Tests for scripts/precip_dispatch.py (station loop starts the rain map update when the last one is >= 3 h old) and
the precip_check hook in .github/workflows/station.yml. Fake GitHub API only: never dispatches for real, no secrets."""
import os, sys, io, json, shutil, subprocess, tempfile, contextlib, datetime as dt, urllib.error
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE); ROOT = os.path.dirname(HERE)
import precip_dispatch as P
def ok(c, m):
    if not c: raise AssertionError(m)
NOW = dt.datetime(2026, 12, 22, 15, 0, tzinfo=dt.timezone.utc)
def run(min_ago, status="completed", concl="success", ev="schedule", i=1):
    return {"id": i, "status": status, "conclusion": concl if status == "completed" else None, "event": ev,
            "created_at": (NOW - dt.timedelta(minutes=min_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")}
B = {"GITHUB_REF": "refs/heads/main", "DEFAULT_BRANCH": "main"}

# 1 interval boundary
ok(P.decide(B, [run(179)], NOW)[0] == "wait", "179 min: wait")
ok(P.decide(B, [run(180)], NOW)[0] == "dispatch", "180 min: dispatch")
ok(P.decide(B, [run(181)], NOW)[0] == "dispatch", "181 min: dispatch")
ok(P.decide(B, [run(30)], NOW)[0] == "wait", "30 min: wait")
ok(P.decide(B, [run(660)], NOW)[0] == "dispatch", "11 h gap: dispatch")
ok(P.decide(B, [run(200, ev="workflow_dispatch")], NOW)[0] == "dispatch", "latest dispatched run counts too")
# the newest relevant run decides, not an older one
ok(P.decide(B, [run(400, i=1), run(20, i=2)], NOW)[0] == "wait", "newest run 20 min ago")
# 2 active / queued runs block regardless of age
for st in ("queued", "in_progress", "pending", "waiting", "requested"):
    ok(P.decide(B, [run(500, i=1), run(1, status=st, i=2)], NOW)[0] == "wait", "busy " + st)
# 3 cancelled / skipped ignored; failed counts (cooldown = normal 3 h interval, no retry spam)
ok(P.decide(B, [run(10, concl="cancelled"), run(200, i=2)], NOW)[0] == "dispatch", "cancelled newest ignored -> older 200 min counts")
ok(P.decide(B, [run(10, concl="skipped"), run(100, i=2)], NOW)[0] == "wait", "skipped ignored -> older 100 min counts")
ok(P.decide(B, [run(10, concl="cancelled")], NOW)[0] == "dispatch", "only cancelled runs = empty history")
ok(P.decide(B, [run(30, concl="failure")], NOW)[0] == "wait", "failed 30 min ago: no immediate retry")
ok(P.decide(B, [run(180, concl="failure")], NOW)[0] == "dispatch", "failed 180 min ago: retry once per interval")
ok(P.decide(B, [run(60, concl="timed_out")], NOW)[0] == "wait", "timed out counts as a run")
ok(P.decide(B, [{"id": 3, "status": "completed", "conclusion": "success", "created_at": "garbage"}, run(190, i=4)], NOW)[0] == "dispatch", "bad timestamp ignored")
# 4 empty history
ok(P.decide(B, [], NOW)[0] == "dispatch", "empty history")
ok(P.decide(B, None, NOW)[0] == "wait", "runs not checked")
# 5 guards
ok(P.decide(dict(B, FORCE_THRESHOLD="5"), [], NOW)[0] == "wait", "station test run")
for v in ("off", "OFF", " off ", "0", "false", "no"): ok(P.decide(dict(B, PRECIP_DISPATCH=v), [], NOW)[0] == "wait", "kill switch " + v)
ok(P.decide(dict(B, PRECIP_DISPATCH="on"), [], NOW)[0] == "dispatch", "switch on")
ok(P.decide(dict(B, GITHUB_REF="refs/heads/fix-precip-timing"), [], NOW)[0] == "wait", "preview branch never dispatches")
ok(P.decide({"GITHUB_REF": "refs/heads/master", "DEFAULT_BRANCH": "master"}, [], NOW)[0] == "dispatch", "default branch name respected")
ok(P.decide(dict(B, PRECIP_TRIES="2"), [], NOW)[0] == "dispatch", "2 failed attempts: try again")
ok(P.decide(dict(B, PRECIP_TRIES="3"), [], NOW)[0] == "wait", "3 failed attempts: stop for this station run")

# 6 main() with a fake API
calls = []; MODE = {"list": [], "list_err": None, "post_err": None}
def fake(method, path, body=None):
    calls.append((method, path, body))
    if method == "GET":
        if MODE["list_err"]: raise MODE["list_err"]
        return {"workflow_runs": MODE["list"]}
    if MODE["post_err"]: raise MODE["post_err"]
    return {}
P.api = fake
def go(**env):
    calls.clear(); buf = io.StringIO()
    saved = dict(os.environ)
    for k in ("FORCE_THRESHOLD", "PRECIP_DISPATCH", "PRECIP_TRIES", "DRY_RUN", "SIM_NOW"): os.environ.pop(k, None)
    os.environ.update(B, GITHUB_REPOSITORY="o/r", GITHUB_TOKEN="SECRET-TOKEN-XYZ", SIM_NOW=NOW.isoformat(), **env)
    try:
        with contextlib.redirect_stdout(buf): rc = P.main()
    finally:
        os.environ.clear(); os.environ.update(saved)
    out = buf.getvalue(); ok("SECRET-TOKEN" not in out, "token printed"); return rc, out
MODE.update(list=[run(240)], list_err=None, post_err=None)
rc, out = go()
posts = [c for c in calls if c[0] == "POST"]
ok(rc == 0 and len(posts) == 1 and posts[0][1] == "/repos/o/r/actions/workflows/precip.yml/dispatches", (out, calls))
ok(posts[0][2] == {"ref": "main"}, "dispatch on main, no inputs")
ok("precip-dispatch: attempt" in out and "precip-dispatch: started" in out, out)
ok([c for c in calls if c[0] == "GET"][0][1].startswith("/repos/o/r/actions/workflows/precip.yml/runs"), calls)
MODE["list"] = [run(60)]
rc, out = go(); ok(not [c for c in calls if c[0] == "POST"] and "< 180" in out, out)
MODE["list"] = [run(300, status="in_progress")]
rc, out = go(); ok(not [c for c in calls if c[0] == "POST"] and "in_progress" in out, out)
MODE["list"] = []
rc, out = go(); ok(len([c for c in calls if c[0] == "POST"]) == 1, "empty history dispatches")
MODE["list_err"] = urllib.error.HTTPError("u", 403, "forbidden", {}, None)
rc, out = go(); ok(rc == 0 and not [c for c in calls if c[0] == "POST"] and "fail closed" in out, out)
MODE["list_err"] = OSError("network")
rc, out = go(); ok(not [c for c in calls if c[0] == "POST"] and "fail closed" in out, out)
MODE["list_err"] = None
MODE["post_err"] = urllib.error.HTTPError("u", 500, "err", {}, None)
rc, out = go(); ok(rc == 0 and "attempt" in out and "started" not in out and "retry" in out, out)
MODE["post_err"] = None
rc, out = go(PRECIP_TRIES="3"); ok(not calls, "attempt cap: no API calls")
rc, out = go(DRY_RUN="1"); ok(not [c for c in calls if c[0] == "POST"] and "DRY_RUN" in out, out)
rc, out = go(PRECIP_DISPATCH="off"); ok(not calls, "kill switch: no API calls")
rc, out = go(GITHUB_REF="refs/heads/fix-precip-timing"); ok(not calls, "branch: no API calls")
rc, out = go(FORCE_THRESHOLD="9"); ok(not calls and out == "", "test run: no API calls, silent")

# 7 the station.yml loop hook with stub scripts (shortened times; the 10-min check interval shortened to 2 s)
wf = open(os.path.join(ROOT, ".github/workflows/station.yml")).read()
ok("PRECIP_DISPATCH: ${{ vars.PRECIP_DISPATCH }}" in wf and "precip_check" in wf and "actions: write" in wf, "workflow wiring")
ok("schedule:" in open(os.path.join(ROOT, ".github/workflows/precip.yml")).read(), "precip.yml cron kept")
script = wf.split("        run: |\n", 1)[1].split("\n      # the run stopped early")[0]
script = "\n".join(l[10:] for l in script.splitlines())
script = script.replace("330*60", "7").replace("12*60", "3").replace("sleep 150", "sleep 1").replace("-ge 600 ]", "-ge 2 ]").replace("-lt 600 ]", "-lt 2 ]")
def loop(stub, extra=None):
    t = tempfile.mkdtemp(); os.makedirs(t + "/scripts"); os.makedirs(t + "/data"); log = t + "/calls.log"
    for n in ("fs_pull", "fetch_station", "wind_alert", "humidity_alert", "verify", "fs_sync", "station_health", "smn_alerts", "station_chain", "eto_dispatch"):
        open(f"{t}/scripts/{n}.py", "w").write(f"open({log!r},'a').write('{n}\\n')\n" +
            ("import json,time;json.dump({'observed':str(int(time.time()//3))},open('data/station.json','w'))\n" if n == "fetch_station" else ""))
    open(t + "/scripts/precip_dispatch.py", "w").write(stub.replace("LOG", repr(log)))
    shutil.copy(os.path.join(HERE, "heartbeat.py"), t + "/scripts/heartbeat.py")
    json.dump({"observed": "0"}, open(t + "/data/station.json", "w"))
    genv = t + "/genv"; open(genv, "w").close()
    env = {k: v for k, v in os.environ.items() if k not in ("GITHUB_TOKEN", "FORCE_THRESHOLD", "MODE")}; env.update(GITHUB_ENV=genv); env.update(extra or {})
    r = subprocess.run(["bash", "-e", "-c", script], cwd=t, env=env, capture_output=True, text=True, timeout=60)
    L = open(log).read().splitlines(); shutil.rmtree(t); return r, L
r, L = loop("import os\nopen(LOG,'a').write('precip tries='+os.environ.get('PRECIP_TRIES','')+'\\n')\n")
passes = sum(1 for l in L if l.startswith("fetch_station")); pc = [l for l in L if l.startswith("precip")]
ok(r.returncode == 0 and 1 <= len(pc) < passes, ("checked every ~2 s, not every pass", passes, pc, r.stderr))
ok(any(l.startswith("station_chain") for l in L) and any(l.startswith("station_health") for l in L), "polling + chain unaffected")
r, L = loop("import sys\nopen(LOG,'a').write('precip crash\\n')\nsys.exit(3)\n")
ok(r.returncode == 0 and any(l.startswith("station_chain") for l in L) and any(l == "precip crash" for l in L), ("crash non-fatal", r.stderr))
r, L = loop("import os\nopen(LOG,'a').write('precip tries='+os.environ.get('PRECIP_TRIES','')+'\\n')\nprint('precip-dispatch: attempt')\n")
tries = [l for l in L if l.startswith("precip")]
ok(r.returncode == 0 and tries[:2] == ["precip tries=0", "precip tries=1"], tries)
r, L = loop("import os\nopen(LOG,'a').write('precip tries='+os.environ.get('PRECIP_TRIES','')+'\\n')\nprint('precip-dispatch: attempt')\nprint('precip-dispatch: started precip.yml')\n")
tries = [l for l in L if l.startswith("precip")]
ok(r.returncode == 0 and set(tries) == {"precip tries=0"}, ("success resets the attempt counter", tries))
r, L = loop("open(LOG,'a').write('precip called\\n')\n", {"FORCE_THRESHOLD": "1"})
ok(r.returncode == 0 and not any(l.startswith("precip") for l in L), ("station test run", L))
print("precip_dispatch: all checks passed")
