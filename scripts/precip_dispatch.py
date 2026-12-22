#!/usr/bin/env python3
"""Rain map grid every ~3 h: the continuous station.yml loop starts precip.yml when the last update is >= 3 h old.
GitHub's cron starts precip.yml only every ~7-11 h (Dec 2026), so the station workflow (which runs all day,
self-chaining) calls this script every ~10 min. It starts the 'Update precipitation grid' workflow with
workflow_dispatch on the default branch, using the run's own built-in GITHUB_TOKEN (station.yml already has
`permissions: actions: write`). precip.yml has no workflow_dispatch inputs, so no inputs are sent. precip.yml's own
cron stays as the backup; its concurrency group 'precip' also serialises runs.
Guards:
  * nothing is started while any precip.yml run is queued / in progress / waiting / pending;
  * nothing is started until >= INTERVAL_MIN (180) minutes have passed since the latest precip.yml run was created.
    The latest run counts whatever its conclusion - success, or failure (so an outage is retried every ~3 h, never
    spammed). Only cancelled / skipped runs are ignored (they did not update anything);
  * empty history (no relevant run) -> start one;
  * fail closed: if listing the runs fails, nothing is started (tried again on the next check);
  * only from the default branch, never from station test runs (FORCE_THRESHOLD), and not when the repository
    variable PRECIP_DISPATCH is 'off' (kill switch);
  * at most MAX_TRIES (3) failed dispatch calls per station run (the loop passes PRECIP_TRIES);
  * never fails the station workflow (always exit 0) and never prints the token.
Env: GITHUB_TOKEN, GITHUB_REPOSITORY, GITHUB_REF, DEFAULT_BRANCH, PRECIP_WORKFLOW (precip.yml), PRECIP_DISPATCH,
     FORCE_THRESHOLD, PRECIP_TRIES, SIM_NOW (ISO, tests), DRY_RUN=1 (decide only, never dispatch)."""
import json, os, sys, datetime as dt, urllib.request, urllib.error
TZ = dt.timezone(dt.timedelta(hours=-3))
INTERVAL_MIN = 180
BUSY = {"queued", "in_progress", "pending", "waiting", "requested"}
IGNORED_CONCLUSIONS = {"cancelled", "skipped"}
MAX_TRIES = 3
OFF = ("off", "0", "false", "no")

def api(method, path, body=None):
    tok = os.environ.get("GITHUB_TOKEN", "")
    r = urllib.request.Request("https://api.github.com" + path, data=json.dumps(body).encode() if body is not None else None, method=method,
                               headers={"Authorization": "Bearer " + tok, "Accept": "application/vnd.github+json",
                                        "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "san-vicente-weather-precip"})
    with urllib.request.urlopen(r, timeout=30) as f:
        raw = f.read(); return json.loads(raw) if raw else {}

def parse_ts(s):
    try: return dt.datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except Exception: return None

def relevant(runs):
    """runs that updated (or tried to update) the grid, newest first; cancelled/skipped and unparsable ones dropped"""
    out = []
    for r in runs:
        c = parse_ts(r.get("created_at"))
        if c is None: continue
        if r.get("status") == "completed" and r.get("conclusion") in IGNORED_CONCLUSIONS: continue
        out.append((c, r))
    return [r for _, r in sorted(out, key=lambda x: x[0], reverse=True)]

def decide(env, runs, now):
    """-> (action, reason); action in 'dispatch' | 'wait'. Pure. runs = list of run dicts (None = not checked)."""
    if env.get("FORCE_THRESHOLD"): return "wait", "station test run: no rain map dispatch"
    if (env.get("PRECIP_DISPATCH") or "").strip().lower() in OFF: return "wait", "switched off (PRECIP_DISPATCH)"
    br = env.get("DEFAULT_BRANCH") or "main"
    if env.get("GITHUB_REF") != "refs/heads/" + br: return "wait", f"not the default branch ({env.get('GITHUB_REF')})"
    try: tries = int(env.get("PRECIP_TRIES") or 0)
    except ValueError: tries = 0
    if tries >= MAX_TRIES: return "wait", f"{tries} dispatch attempts failed in this station run: leaving it to the precip.yml cron backup"
    if runs is None: return "wait", "runs not checked"
    busy = [r for r in runs if r.get("status") in BUSY]
    if busy: return "wait", f"a rain map run is {busy[0].get('status')} (#{busy[0].get('id')})"
    rel = relevant(runs)
    if not rel: return "dispatch", "no earlier rain map run found"
    last = rel[0]; age = (now - parse_ts(last.get("created_at"))).total_seconds() / 60
    if age < INTERVAL_MIN:
        return "wait", f"last rain map run #{last.get('id')} ({last.get('conclusion') or last.get('status')}) was {age:.0f} min ago (< {INTERVAL_MIN})"
    return "dispatch", f"last rain map run #{last.get('id')} ({last.get('conclusion') or last.get('status')}) was {age:.0f} min ago"

def main():
    env = dict(os.environ)
    now = dt.datetime.fromisoformat(env["SIM_NOW"]) if env.get("SIM_NOW") else dt.datetime.now(dt.timezone.utc)
    if now.tzinfo is None: now = now.replace(tzinfo=TZ)
    act, why = decide(env, [], now)
    if act != "dispatch":
        if not why.startswith("station test run"): print("precip-dispatch:", why)
        return 0
    repo = env.get("GITHUB_REPOSITORY", ""); wf = env.get("PRECIP_WORKFLOW", "precip.yml")
    try: runs = api("GET", f"/repos/{repo}/actions/workflows/{wf}/runs?per_page=30").get("workflow_runs", [])
    except Exception as e:
        print("precip-dispatch: could not list rain map runs:", type(e).__name__, getattr(e, "code", ""), "- not starting it (fail closed)"); return 0
    act, why = decide(env, runs, now)
    if act != "dispatch": print("precip-dispatch:", why); return 0
    if env.get("DRY_RUN") == "1": print("precip-dispatch: DRY_RUN - would start", wf, "|", why); return 0
    print("precip-dispatch: attempt")
    try:
        api("POST", f"/repos/{repo}/actions/workflows/{wf}/dispatches", {"ref": env.get("DEFAULT_BRANCH") or "main"})
        print(f"precip-dispatch: started {wf} at {now.astimezone(TZ):%H:%M} ART |", why)
    except Exception as e:
        print("precip-dispatch: starting the rain map update failed:", type(e).__name__, getattr(e, "code", ""), "- will retry later")
    return 0

if __name__ == "__main__":
    try: sys.exit(main())
    except Exception as e: print("precip-dispatch: error", type(e).__name__); sys.exit(0)
