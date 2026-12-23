#!/usr/bin/env python3
"""Offline test of forecast_skill.py + verify._needs_fm (no network). Usage: python3 scripts/test_forecast_skill.py"""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import forecast_skill as fs
import verify

M = fs.MODELS
def day(i, obs, fc):  # fc: {model: (tmax, tmin, rain)} or dict
    o = obs if isinstance(obs, dict) else {"tmax": obs[0], "tmin": obs[1], "rain": obs[2]}
    fm = {m: (v if isinstance(v, dict) else {"tmax": v[0], "tmin": v[1], "rain": v[2]}) for m, v in fc.items()}
    return {"d": f"2026-10-{i:02d}", "o": o, "fm": fm}

# GFS: 0.5 too cool on tmax; the others 2.5-3 too cool -> GFS gets the largest tmax weight; whole blend cool -> positive correction
D = [day(i, (30, 10, 0), {"gfs_seamless": (29.5, 11, 0), "ecmwf_ifs025": (27, 10.5, 2), "icon_seamless": (27.5, 12, 1),
                          "gem_seamless": (27, 11, 5), "best_match": (27.5, 10.5, 0)}) for i in range(1, 16)]
sk = fs.compute(D)
w = sk["weights"]["tmax"]
assert abs(sum(w.values()) - 1) < 0.01, w
assert max(w, key=w.get) == "gfs_seamless", w
assert min(w.values()) >= fs.FLOOR / len(M) - 1e-3, w                # floor holds
assert sk["bias"]["tmax"] < 0 and sk["corr"]["tmax"] > 0, sk          # cool bias -> warm correction
nb = fs.forecast(D[0]["fm"], sk, "tmax"); assert abs(nb - 30) < 0.01, nb  # corrected blend hits the station on this synthetic history
assert sk["corr"]["tmin"] < 0                                          # warm tmin bias -> cooling correction
r = fs.forecast(D[0]["fm"], sk, "rain"); assert r >= 0 and r < 1, r   # weighted median ignores the wet outlier
# cap
Dc = [day(i, (40, 10, 0), {m: (30, 10, 0) for m in M}) for i in range(1, 16)]
assert fs.compute(Dc)["corr"]["tmax"] == fs.CAP
# too little history -> equal weights, no correction
sk2 = fs.compute(D[:fs.MIN_DAYS - 1])
assert set(sk2["weights"]["tmax"].values()) == {round(1 / len(M), 3)} and sk2["corr"]["tmax"] == 0.0, sk2
# out-of-sample: 'before' excludes the test day and later days
assert fs.compute(D, before="2026-10-12")["n"] == 11
# weighted median with equal weights = plain median
assert fs.blend({m: {"rain": v} for m, v in zip(M, [0, 1, 2, 3, 10])}, {m: 1 for m in M}, "rain") == 2
assert fs.blend({m: {"rain": v} for m, v in zip(M[:4], [0, 1, 2, 3])}, {m: 1 for m in M}, "rain") == 1.5
# day_blend: only days before the previous day are used (no peeking at the test day or the day it was issued)
b = fs.day_blend(D, D[14], "live"); assert b["n"] == 13 and b["src"] == "live" and abs(b["tmax"] - 30) < 0.05, b
assert fs.day_blend(D, {"d": "2026-10-20"}, "live") is None

# --- Per-model wind (wmean, wmax) & RH bias correction ---
# Old history without wmean/wmax/rh -> safe fallback (zero corrections, equal weights, no crash)
for v in fs.MODEL_BIAS_VARS:
    assert sk["corr"][v] == 0.0 and sk["bias"][v] is None, (v, sk)
    assert set(sk["mcorr"][v].values()) == {0.0}, (v, sk["mcorr"][v])
    assert set(sk["weights"][v].values()) == {round(1 / len(M), 3)}, (v, sk["weights"][v])

# Synthetic wind & RH history: GFS dry by -12% RH & windy by +2 wmax; others humid by +2% RH & low by -4 wmax
Dw = []
for i in range(1, 16):
    # Add small alternating noise so debiased MAE is non-zero and GFS has larger residual noise than ECMWF
    n_e = 0.2 if i % 2 else -0.2
    n_g = 1.5 if i % 2 else -1.5
    Dw.append(day(i,
        {"tmax": 28, "tmin": 12, "rain": 0, "wmean": 8.0, "wmax": 16.0, "rh": 60},
        {
            "ecmwf_ifs025": {"tmax": 27, "tmin": 13, "rain": 0, "wmean": 6.0 + n_e, "wmax": 12.0 + n_e, "rh": 62 + n_e},
            "gfs_seamless": {"tmax": 28, "tmin": 12, "rain": 0, "wmean": 9.0 + n_g, "wmax": 18.0 + n_g, "rh": 48 + n_g},
            "icon_seamless": {"tmax": 27, "tmin": 13, "rain": 0, "wmean": 6.5 + n_e, "wmax": 12.5 + n_e, "rh": 61 + n_e},
            "gem_seamless": {"tmax": 27, "tmin": 13, "rain": 0, "wmean": 6.5 + n_e, "wmax": 12.5 + n_e, "rh": 63 + n_e},
            "best_match": {"tmax": 27, "tmin": 13, "rain": 0, "wmean": 6.0 + n_e, "wmax": 12.0 + n_e, "rh": 62 + n_e},
        }))
skw = fs.compute(Dw)
# Per-model corrections oppose each model's own bias
assert skw["mcorr"]["rh"]["gfs_seamless"] > 10.0 and skw["mcorr"]["rh"]["ecmwf_ifs025"] < -1.0, skw["mcorr"]["rh"]
assert skw["mcorr"]["wmax"]["gfs_seamless"] < -1.0 and skw["mcorr"]["wmax"]["ecmwf_ifs025"] > 3.0, skw["mcorr"]["wmax"]
# Debiased weights favor lower-residual ECMWF over noisier GFS
assert skw["weights"]["wmax"]["ecmwf_ifs025"] > skw["weights"]["wmax"]["gfs_seamless"], skw["weights"]["wmax"]
assert skw["weights"]["rh"]["ecmwf_ifs025"] > skw["weights"]["rh"]["gfs_seamless"], skw["weights"]["rh"]
# Corrected forecasts hit the station values closely
assert abs(fs.forecast(Dw[0]["fm"], skw, "wmax") - 16.0) < 0.5
assert abs(fs.forecast(Dw[0]["fm"], skw, "wmean") - 8.0) < 0.5
assert abs(fs.forecast(Dw[0]["fm"], skw, "rh") - 60.0) < 0.5
# day_blend includes wmean/wmax/rh
bw = fs.day_blend(Dw, Dw[14], "live")
assert all(k in bw and bw[k] is not None for k in ("wmean", "wmax", "rh")), bw

# Physical bounds clamping: wind >= 0, RH in [0, 100]
extreme_fm = {m: {"wmean": 0.5, "wmax": 0.5, "rh": 98.0} for m in M}
sk_neg = {"weights": {v: {m: 0.2 for m in M} for v in fs.MODEL_BIAS_VARS},
          "mcorr": {"wmean": {m: -5.0 for m in M}, "wmax": {m: -9.0 for m in M}, "rh": {m: 15.0 for m in M}},
          "corr": {}}
assert fs.forecast(extreme_fm, sk_neg, "wmean") == 0.0
assert fs.forecast(extreme_fm, sk_neg, "wmax") == 0.0
assert fs.forecast(extreme_fm, sk_neg, "rh") == 100.0
sk_low_rh = {"weights": {"rh": {m: 0.2 for m in M}}, "mcorr": {"rh": {m: -20.0 for m in M}}, "corr": {}}
assert fs.forecast({m: {"rh": 5.0} for m in M}, sk_low_rh, "rh") == 0.0

# Caps enforced for wind & RH
Dcap = [day(i, {"tmax": 25, "tmin": 10, "rain": 0, "wmean": 30, "wmax": 50, "rh": 95},
            {m: {"tmax": 25, "tmin": 10, "rain": 0, "wmean": 5, "wmax": 5, "rh": 30} for m in M}) for i in range(1, 16)]
skcap = fs.compute(Dcap)
for v, cap in fs.MODEL_BIAS_CAPS.items():
    assert all(skcap["mcorr"][v][m] == cap for m in M), (v, skcap["mcorr"][v])

# Below MIN_DAYS fallback -> zero correction
sk_short = fs.compute(Dw[:fs.MIN_DAYS - 1])
for v in fs.MODEL_BIAS_VARS:
    assert all(sk_short["mcorr"][v][m] == 0.0 for m in M), (v, sk_short["mcorr"][v])

# Missing station / model data gap resilience
Dgap = Dw[:12] + [day(13, {"tmax": 28, "tmin": 12, "rain": 0, "wmean": None, "wmax": None, "rh": None},
                      {m: {"tmax": 27, "tmin": 13, "rain": 0} for m in M})]
skgap = fs.compute(Dgap)
assert skgap["mcorr"]["wmax"]["ecmwf_ifs025"] > 3.0

# verify._needs_fm backfill detector
assert verify._needs_fm({"d": "2026-10-01"}) is True
assert verify._needs_fm({"d": "2026-10-01", "fm": {"ecmwf_ifs025": {"tmax": 20, "tmin": 10, "rain": 0}}}) is True
assert verify._needs_fm({"d": "2026-10-01", "fm": {"ecmwf_ifs025": {"tmax": 20, "tmin": 10, "rain": 0, "wmean": 5, "wmax": 12, "rh": 60}}}) is False

print("forecast_skill: all checks passed")
