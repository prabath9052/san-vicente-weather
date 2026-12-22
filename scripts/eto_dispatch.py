#!/usr/bin/env python3
"""On-time daily ET0 alert / daily summary: the continuous station.yml loop starts eto.yml once a day at 08:00 ART.
GitHub's cron starts eto.yml 4-9 h late (Dec 2026), so the station workflow (which runs all day, self-chaining) calls
this script every pass. From 08:00 ART (America/Argentina/Buenos_Aires, UTC-3) it starts the 'Daily ET0 alert'
workflow with workflow_dispatch on the default branch, using the run's own built-in GITHUB_TOKEN (station.yml already
has `permissions: actions: write`). eto.yml's own cron stays as the backup, and eto.yml keeps its own dedupe
(etoState.lastSentDate / summarySentDate), so a later cron run just prints 'already sent'.
The dispatch always sends inputs {"test": "false"}: eto.yml's workflow_dispatch input 'test' defaults to TRUE, so a
dispatch without inputs would be a TEST run (one test push / test mail, no state) and would not send the daily alert.
Guards:
  * only from 08:00 ART (eto_daily.py / daily_summary.py skip before 08:00 anyway);
  * a run of eto.yml counts as 'today's run' only if it was created at/after 06:40 ART today (08:00 minus the 80 min
    that eto.yml's 'Wait until 08:00' step can sleep). A delayed cron from the previous day that fires 00:00-06:39 ART
    skips ('before 08:00 local; skipping') and does not count; one that fires 06:40-07:59 sleeps until 08:00 and sends,
    so it counts and nothing more is started;
  * nothing is started if a run of eto.yml is queued / in progress / waiting, or if today's run already exists
    (any conclusion except cancelled / skipped - eto.yml has its later cron backups for a failed run);
  * fail closed: if listing the runs fails, nothing is started (retried on the next pass);
  * only from the default branch, never from station test runs (FORCE_THRESHOLD), and not when the repository
    variable ETO_DISPATCH is 'off' (kill switch);
  * at most one attempt per ART day per station run (the station loop sets ETO_DONE=1 after a final answer), and at most
    MAX_TRIES dispatch attempts per day if the dispatch call itself fails;
  * never fails the station workflow (always exit 0) and never prints the token.
Output: 'eto-dispatch: done ...' when today's ET0 run is settled (started, or already there) - the loop then stops asking
today; anything else is retried on the next pass.
Env: GITHUB_TOKEN, GITHUB_REPOSITORY, GITHUB_REF, DEFAULT_BRANCH, ETO_WORKFLOW (eto.yml), ETO_DISPATCH, FORCE_THRESHOLD,
     ETO_DONE, ETO_TRIES, SIM_NOW (ISO, tests), DRY_RUN=1 (decide only, never dispatch)."""
import json, os, sys, time, datetime as dt, urllib.request, urllib.error
TZ = dt.timezone(dt.timedelta(hours=-3))
SEND_H, SEND_M = 8, 0          # daily send time, ART
WAIT_MIN = 80                  # eto.yml waits for 08:00 only if it starts at most 80 min early (4800 s)
BUSY = {"queued", "in_progress", "pending", "waiting", "requested"}
IGNORED_CONCLUSIONS = {"cancelled", "skipped"}
MAX_TRIES = 3
OFF = ("off", "0", "false", "no")

def api(method, path, body=None):
    tok = os.environ.get("GITHUB_TOKEN", "")
    r = urllib.request.Request("https://api.github.com" + path, data=json.dumps(body).encode() if body is not None else None, method=method,
                               headers={"Authorization": "Bearer " + tok, "Accept": "application/vnd.github+json",
                                        "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "san-vicente-weather-eto"})
    with urllib.request.urlopen(r, timeout=30) as f:
        raw = f.read(); return json.loads(raw) if raw else {}

def parse_ts(s):
    try: return dt.datetime.fromisoformat(str(s).replace("Z", "+00:00")).astimezone(TZ)
    except Exception: return None

def window_start(now):
    """06:40 ART today: runs created from here on belong to today's 08:00 send."""
    return now.astimezone(TZ).replace(hour=SEND_H, minute=SEND_M, second=0, microsecond=0) - dt.timedelta(minutes=WAIT_MIN)

def today_runs(runs, now):
    w = window_start(now); out = []
    for r in runs:
        c = parse_ts(r.get("created_at"))
        if c is None or c < w or c.date() != now.astimezone(TZ).date(): continue
        if r.get("status") == "completed" and r.get("conclusion") in IGNORED_CONCLUSIONS: continue
        out.append(r)
    return out

def decide(env, runs, now):
    """-> (action, reason); action in 'dispatch' | 'done' (settled for today) | 'wait' (ask again next pass).
    Pure. runs = list of {id, status, conclusion, created_at} (None = not fetched yet)."""
    now = now.astimezone(TZ)
    if env.get("ETO_DONE") == "1": return "done", "already settled today"
    if env.get("FORCE_THRESHOLD"): return "done", "station test run: no ET0 dispatch"
    if (env.get("ETO_DISPATCH") or "").strip().lower() in OFF: return "done", "switched off (ETO_DISPATCH)"
    br = env.get("DEFAULT_BRANCH") or "main"
    if env.get("GITHUB_REF") != "refs/heads/" + br: return "done", f"not the default branch ({env.get('GITHUB_REF')})"
    t8 = now.replace(hour=SEND_H, minute=SEND_M, second=0, microsecond=0)
    if now < t8: return "wait", "before 08:00 ART"
    try: tries = int(env.get("ETO_TRIES") or 0)
    except ValueError: tries = 0
    if tries >= MAX_TRIES: return "done", f"{tries} dispatch attempts failed today: leaving it to the eto.yml cron backup"
    if runs is None: return "wait", "runs not checked"
    busy = [r for r in runs if r.get("status") in BUSY]
    if busy: return "wait", f"an ET0 run is {busy[0].get('status')} (#{busy[0].get('id')}); checking again next pass"
    todays = today_runs(runs, now)
    if todays:
        r = todays[0]; return "done", f"today's ET0 run already exists (#{r.get('id')}, {r.get('event')}, {r.get('status')}/{r.get('conclusion')})"
    return "dispatch", "no ET0 run yet today (since 06:40 ART)"

def main():
    env = dict(os.environ)
    now = dt.datetime.fromisoformat(env["SIM_NOW"]).astimezone(TZ) if env.get("SIM_NOW") else dt.datetime.now(TZ)
    act, why = decide(env, [], now)
    if act != "dispatch":
        if not (why == "before 08:00 ART" or why == "already settled today"): print("eto-dispatch:", why)
        if act == "done": print("eto-dispatch: done", now.date().isoformat())
        return 0
    repo = env.get("GITHUB_REPOSITORY", ""); wf = env.get("ETO_WORKFLOW", "eto.yml")
    since = (window_start(now) - dt.timedelta(hours=1)).astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    try: runs = api("GET", f"/repos/{repo}/actions/workflows/{wf}/runs?created=%3E%3D{since}&per_page=50").get("workflow_runs", [])
    except Exception as e:
        print("eto-dispatch: could not list ET0 runs:", type(e).__name__, getattr(e, "code", ""), "- not starting it (fail closed)"); return 0
    act, why = decide(env, runs, now)
    if act != "dispatch":
        print("eto-dispatch:", why)
        if act == "done": print("eto-dispatch: done", now.date().isoformat())
        return 0
    if env.get("DRY_RUN") == "1": print("eto-dispatch: DRY_RUN - would start", wf, "|", why); return 0
    print("eto-dispatch: attempt", now.date().isoformat())
    try:
        api("POST", f"/repos/{repo}/actions/workflows/{wf}/dispatches",
            {"ref": env.get("DEFAULT_BRANCH") or "main", "inputs": {"test": "false"}})
        print(f"eto-dispatch: started {wf} for {now.date().isoformat()} at {now:%H:%M} ART")
        print("eto-dispatch: done", now.date().isoformat())
    except Exception as e:
        print("eto-dispatch: starting ET0 failed:", type(e).__name__, getattr(e, "code", ""), "- will retry next pass")
    return 0

if __name__ == "__main__":
    try: sys.exit(main())
    except Exception as e: print("eto-dispatch: error", type(e).__name__); sys.exit(0)
