#!/usr/bin/env python3
"""Offline test of the per-model wind/RH backfill in verify.py (no network, no Firestore).
Usage: python3 scripts/test_verify_backfill.py"""
import os, sys, json, copy, tempfile, io, contextlib, datetime as dt
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import verify
M = verify.MODELS
TZ = verify.TZ
T0 = dt.datetime(2026, 12, 23, 21, 30, tzinfo=TZ)

def stored_day(d, wind=False):
    fm = {}
    for j, m in enumerate(M):
        fm[m] = {"tmax": 28.0 + j * 0.1, "tmin": 16.0 - j * 0.1, "rain": float(j)}
        if wind: fm[m].update(wmean=6.0, wmax=12.0, rh=62)
    return {"d": d, "f": {"w2m": True}, "o": {"tmax": 30, "tmin": 15, "rain": 0, "wmean": 8, "wmax": 16, "rh": 60},
            "fm": fm, "fb": {"n": 30, "src": "live", "tmax": 30.1, "tmin": 15.2, "rain": 0}}

def download(days, wmean=6.5, wmax=12.5, rh=61, tmax=99.0, models=M, extra_model=False):
    out = {}
    for d in days:
        fm = {m: {"tmax": tmax, "tmin": -5.0, "rain": 50.0, "wmean": wmean, "wmax": wmax, "rh": rh} for m in models}
        if extra_model: fm["ukmo_seamless"] = {"tmax": 1, "tmin": 1, "rain": 1, "wmean": 1, "wmax": 1, "rh": 1}
        out[d] = {"fm": fm}
    return out

def run(V, fetch, now):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        ch = verify.backfill_fm(V, fetch=fetch, now=now)
    return ch, buf.getvalue()

days = [(dt.date(2026, 12, 1) + dt.timedelta(days=i)).isoformat() for i in range(5)]

# 1. stored tmax/tmin/rain, fb and models are preserved; only wmean/wmax/rh are added; unknown downloaded models are not added
V = {"days": [stored_day(d) for d in days]}
before = copy.deepcopy(V)
ch, log = run(V, lambda a, b: download(days, extra_model=True), T0)
assert ch
for x, b in zip(V["days"], before["days"]):
    assert set(x["fm"]) == set(b["fm"]), "models changed"
    for m in M:
        assert (x["fm"][m]["tmax"], x["fm"][m]["tmin"], x["fm"][m]["rain"]) == (b["fm"][m]["tmax"], b["fm"][m]["tmin"], b["fm"][m]["rain"])
        assert (x["fm"][m]["wmean"], x["fm"][m]["wmax"], x["fm"][m]["rh"]) == (6.5, 12.5, 61)
    assert x["fb"] == b["fb"] and x["o"] == b["o"]
    assert "fmb" not in x
assert "verify: per-model values backfilled for 5 days" in log and "still missing" not in log, log

# 2. days without any stored per-model values still take the download (old one-off backfill behaviour)
V = {"days": [{"d": days[0], "f": {"w2m": True}, "o": {"tmax": 30}}]}
ch, log = run(V, lambda a, b: download(days), T0)
assert ch and V["days"][0]["fm"][M[0]]["tmax"] == 99.0 and not verify._needs_fm(V["days"][0])

# 3. partial values: valid ones saved, missing ones retried later (next day), not on the same day
V = {"days": [stored_day(d) for d in days]}
part = download(days)
for d in days:
    part[d]["fm"]["gfs_seamless"]["rh"] = None          # one model missing RH
    part[d]["fm"]["icon_seamless"].update(wmean=None, wmax=None)  # one model missing wind
ch, log = run(V, lambda a, b: part, T0)
assert ch and "verify: per-model values backfilled for 0 days" in log
assert "verify: per-model wind/RH still missing for 5 days" in log, log
x = V["days"][0]
assert x["fm"]["gfs_seamless"]["wmean"] == 6.5 and x["fm"]["gfs_seamless"].get("rh") is None
assert x["fm"]["ecmwf_ifs025"]["rh"] == 61 and x["fmb"]["n"] == 1
assert verify._needs_fm(x)
calls = []
ch, log = run(V, lambda a, b: calls.append(1) or download(days), T0 + dt.timedelta(minutes=10))
assert not calls and not ch, "no retry within 20 h"
ch, log = run(V, lambda a, b: calls.append(1) or download(days, rh=70, wmean=7.0, wmax=13.0), T0 + dt.timedelta(hours=21))
assert calls and ch
x = V["days"][0]
assert not verify._needs_fm(x) and "fmb" not in x
assert x["fm"]["gfs_seamless"]["rh"] == 70 and x["fm"]["icon_seamless"]["wmean"] == 7.0
assert x["fm"]["ecmwf_ifs025"]["rh"] == 61, "already stored good value must not be replaced"
assert x["fm"]["ecmwf_ifs025"]["tmax"] == 28.0

# 4. empty download (no wind/RH at all): nothing filled, day stays incomplete and is retried
V = {"days": [stored_day(d) for d in days]}
ch, log = run(V, lambda a, b: download(days, wmean=None, wmax=None, rh=None), T0)
assert ch and all(verify._needs_fm(x) and x["fmb"]["n"] == 1 for x in V["days"])
assert "still missing for 5 days" in log

# 5. later empty download does not erase values already stored
V = {"days": [stored_day(d) for d in days]}
run(V, lambda a, b: part, T0)
snap = copy.deepcopy(V)
run(V, lambda a, b: download(days, wmean=None, wmax=None, rh=None), T0 + dt.timedelta(hours=21))
for x, b in zip(V["days"], snap["days"]):
    for m in M:
        for k in ("wmean", "wmax", "rh", "tmax", "tmin", "rain"):
            assert x["fm"][m].get(k) == b["fm"][m].get(k), (m, k)
    assert x["fmb"]["n"] == 2

# 6. retry limit: permanently missing model -> at most BF_MAX_TRIES attempts, then no more downloads or changes
V = {"days": [stored_day(d) for d in days]}
def never(a, b):
    calls.append(1)
    dl = download(days)
    for d in days: dl[d]["fm"].pop("gem_seamless")
    return dl
calls = []
for i in range(30):
    run(V, never, T0 + dt.timedelta(hours=12 * i))   # two polls-days per day
assert len(calls) == verify.BF_MAX_TRIES, len(calls)
assert all(x["fmb"]["n"] == verify.BF_MAX_TRIES for x in V["days"])
calls = []
ch, log = run(V, never, T0 + dt.timedelta(days=60))
assert not calls and not ch and "retry limit reached" in log and "still missing for 5 days" in log, log
assert V["days"][0]["fm"]["ecmwf_ifs025"]["wmax"] == 12.5

# 7. failed download: caught, logged, nothing changed, no attempt counted, retried next pass
V = {"days": [stored_day(d) for d in days]}
snap = copy.deepcopy(V)
def boom(a, b): raise OSError("simulated Open-Meteo failure")
ch, log = run(V, boom, T0)
assert not ch and V == snap and "verify: per-model backfill failed: simulated Open-Meteo failure" in log, log
calls = []
ch, log = run(V, lambda a, b: calls.append(1) or download(days), T0 + dt.timedelta(minutes=10))
assert calls and ch and not any(verify._needs_fm(x) for x in V["days"])

# 8. main(): backfill runs and is saved even when there is no new day; failure leaves file and skill untouched
tmp = tempfile.mkdtemp(); cwd = os.getcwd()
try:
    os.chdir(tmp); os.makedirs("data")
    base = {"days": [stored_day(d) for d in days], "skill": {"n": 30, "corr": {"tmax": 2.0, "tmin": -0.8}}}
    json.dump(base, open("data/verification.json", "w"))
    verify.fc_days = lambda a, b: download(days)
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf): verify.main()
    W = json.load(open("data/verification.json"))
    assert W["days"][0]["fm"][M[0]]["wmax"] == 12.5 and W["days"][0]["fm"][M[0]]["tmax"] == 28.0
    assert "mcorr" in W["skill"] and "tmax" in W["skill"]["corr"] and "verify: nothing new" in buf.getvalue()
    json.dump(base, open("data/verification.json", "w"))
    verify.fc_days = boom
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf): r = verify.main()
    assert r is False and json.load(open("data/verification.json")) == base
finally:
    os.chdir(cwd)

# 9. _needs_fm: key present but None is still missing
assert verify._needs_fm({"fm": {m: {"tmax": 1, "wmean": 5, "wmax": 12, "rh": None} for m in M}}) is True
assert verify._needs_fm({"fm": {m: {"tmax": 1, "wmean": 5, "wmax": 12, "rh": 60} for m in M}}) is False
print("verify backfill: all checks passed")
