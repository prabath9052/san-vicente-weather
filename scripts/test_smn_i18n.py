#!/usr/bin/env python3
"""Tests for smn_i18n.py (English versions of SMN alert texts). Offline: machine translation is never called."""
import os, sys, re, glob
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE); os.environ.pop("SMN_MT", None)
import smn_i18n as T, smn_alerts as S
def ok(c, m):
    if not c: raise AssertionError(m)
SPANISH = re.compile(r"\b(el|la|las|los|por|con|del|que|será|podrán|lluvias?|tormentas?|ráfagas|granizo|viento|salir|evitá)\b", re.I)
# 1 every saved CAP sample is fully translated by the rules, numbering kept, no Spanish words left
for f in sorted(glob.glob(os.path.join(HERE, "testdata", "smn", "*.xml"))):
    if f.endswith("feed.xml"): continue
    a = S.parse_cap(open(f, "rb").read(), "x/" + os.path.basename(f)); e = T.english(a, {}, S.ev_en)
    ok(e["how"] == "dict", (f, e))
    for k in ("headline", "description", "instruction"):
        ok(e[k] and not SPANISH.search(e[k]), (f, k, e[k]))
    if re.search(r"\d\s*-\s", a["instruction"]):
        ok(e["instruction"].count("\n") + 1 == len(re.findall(r"(?:^|\s)\d{1,2}\s*-\s", a["instruction"])), ("numbering", e["instruction"]))
# 2 the yellow storm alert reads as expected
a = S.parse_cap(open(os.path.join(HERE, "testdata/smn/alert_yellow_storms_cordillera_20.xml"), "rb").read(), "x/y")
e = T.english(a, {}, S.ev_en)
ok(e["description"] == "The area will be affected by rain and isolated storms, some locally strong. These may be accompanied by heavy rainfall in short periods, occasional hail, frequent lightning and gusts. Accumulated rainfall of 15–40 mm is expected, locally more.", e["description"])
ok(e["instruction"].startswith("1. Avoid going out.\n2. Do not put the rubbish out"), e["instruction"]); ok(e["headline"] == "Storms", e)
# 3 short-term headline / ALL-CAPS phrase list
ok(T.translate("AVISO AMARILLO POR TORMENTAS FUERTES CON LLUVIAS INTENSAS, RAFAGAS Y OCASIONAL CAIDA DE GRANIZO", "description")[0] == "Yellow warning: strong storms with heavy rain, gusts and occasional hail", "short headline")
# 4 other SMN templates (wind, rain, Zonda, fog) and the longest phrase wins
ok(T.translate("El área será afectada por vientos del sector sur con velocidades entre 40 y 55 km/h y ráfagas que pueden superar los 75 km/h.", "description")[0] == "The area will be affected by south winds of 40–55 km/h and gusts that may exceed 75 km/h.", "wind")
ok(T.translate("El área será afectada por lluvias persistentes, por momentos de variada intensidad. Se esperan valores de precipitación acumulada entre 60 y 90 mm, que pueden ser superados en forma puntual.", "description")[0].endswith("Accumulated rainfall of 60–90 mm is expected, locally more."), "rain")
ok("hail of various sizes" in T.translate("Las mismas podrán estar acompañadas por granizo de diversos tamaños.", "description")[0], "longest match")
ok(T.translate("El área será afectada por viento Zonda con velocidades entre 35 y 50 km/h. Se prevé un marcado ascenso de la temperatura y descenso de la humedad.", "description")[0].startswith("The area will be affected by Zonda wind of 35–50 km/h."), "zonda")
# 5 never guess: an unknown sentence or a leftover word -> no English (app shows Spanish); a known + unknown mix -> None too
ok(T.translate("Se registrarán heladas fuertes en zonas bajas.", "description") == (None, None), "unknown sentence")
ok(T.translate("El área será afectada por tormentas y heladas.", "description") == (None, None), "leftover word")
ok(T.translate("Evitá salir. Hacé algo raro.", "instruction") == (None, None), "unknown advice")
a2 = dict(a, description="Se registrarán heladas fuertes en zonas bajas."); e2 = T.english(a2, {}, S.ev_en)
ok(e2["description"] is None and e2["instruction"] and e2["how"] == "partial", e2)
# 6 machine-translation fallback: only from the cache / when SMN_MT=1 (here: cached result), flagged as 'mixed'
c = {T.n("Se registrarán heladas fuertes en zonas bajas."): "Hard frosts in low-lying areas."}
ok(T.translate("El área será afectada por tormentas. Se registrarán heladas fuertes en zonas bajas.", "description", c) == ("The area will be affected by storms. Hard frosts in low-lying areas.", "mixed"), "mt cache")
ok(T.mt("Otra frase.", {}) is None, "mt off without SMN_MT=1")
ok(T.translate("", "description") == (None, None) and T.english({"headline": None, "description": "", "instruction": None})["how"] is None, "empty")
print("smn_i18n: all checks passed")

# 7 real Dec 2026 live SMN alert sentences (San Alberto yellow storm alert + nationwide feed templates)
sa_desc = ("El área será afectada por tormentas aisladas de variada intensidad, algunas localmente fuertes o puntualmente severas. "
           "Las mismas estarán acompañadas por abundantes precipitaciones en cortos períodos, actividad eléctrica frecuente, granizo y ráfagas de hasta 90 km/h. "
           "Se prevén valores de precipitación acumulada entre 20 y 40 mm, que pueden excederse de forma local.")
en_sa, how_sa = T.translate(sa_desc, "description")
ok(how_sa == "dict" and en_sa == (
    "The area will be affected by isolated storms of varying intensity, some locally strong or severe. "
    "These will be accompanied by heavy rainfall in short periods, frequent lightning, hail and gusts of up to 90 km/h. "
    "Accumulated rainfall of 20–40 mm is expected, locally more."
), (how_sa, en_sa))
ok(not SPANISH.search(en_sa), en_sa)

# Other live Dec 2026 storm, rain, wind, Zonda, and heat-wave sentences
ok(T.translate("El área será afectada por tormentas de variada intensidad, algunas fuertes. Estas podrían estar acompañadas por abundantes precipitaciones en cortos períodos, granizo, ráfagas intensas de hasta 90 km/h y actividad eléctrica frecuente.", "description") == (
    "The area will be affected by storms of varying intensity, some strong. These may be accompanied by heavy rainfall in short periods, hail, strong gusts of up to 90 km/h and frequent lightning.", "dict"), "varying storms")
ok(T.translate("El área será afectada por tormentas fuertes a severas.", "description") == ("The area will be affected by strong to severe storms.", "dict"), "strong to severe")
ok(T.translate("Sobre la zona cordillerana de la Patagonia, se prevén lluvias persistentes y de variada intensidad, con registros estimados entre 15 y 40 mm, pudiendo ser superados localmente.", "description") == (
    "In the Andean area of Patagonia, persistent rain of varying intensity is expected, with estimated totals of 15–40 mm, locally more.", "dict"), "patagonia rain")
ok(T.translate("El área será afectada por vientos del sector oeste con velocidades entre 35 y 60 km/h, con ráfagas que pueden superar los 90 km/h, especialmente en los niveles más altos de la cordillera.", "description") == (
    "The area will be affected by west winds of 35–60 km/h, with gusts that may exceed 90 km/h, especially at the highest elevations of the Andes.", "dict"), "cordillera wind")
ok(T.translate("El área será afectada por viento Zonda con velocidades entre 30 y 45 km/h, con ráfagas que pueden alcanzar los 70 km/h. Este fenómeno puede provocar reducción de la visibilidad, un repentino aumento de temperaturas y condiciones secas.", "description") == (
    "The area will be affected by Zonda wind of 30–45 km/h, with gusts that may reach 70 km/h. This phenomenon may cause reduced visibility, a sudden rise in temperature and dry conditions.", "dict"), "zonda full")
# Severity preservation: "superiores a" -> "over", not "of"
ok(T.translate("El área será afectada por ráfagas superiores a 90 km/h.", "description") == ("The area will be affected by gusts over 90 km/h.", "dict"), "gusts over")
# Heat-wave event names & headlines
ok(S.ev_en("TEMPERATURAS EXTREMAS CALOR - ALERTA AMARILLA") == "Extreme heat", S.ev_en("TEMPERATURAS EXTREMAS CALOR - ALERTA AMARILLA"))
ok(S.ev_en("TEMPERATURAS EXTREMAS CALOR - ALERTA ROJA") == "Extreme heat", "heat red")
ok(S.ev_en("TEMPERATURAS EXTREMAS FRIO - ALERTA NARANJA") == "Extreme cold", "cold orange")
ok(T.translate("ALERTA AMARILLA POR TEMPERATURAS EXTREMAS CALOR", "description") == ("Yellow alert: extreme heat", "dict"), "heat headline")
ok(T.translate("ALERTA ROJA POR TEMPERATURAS EXTREMAS CALOR", "description") == ("Red alert: extreme heat", "dict"), "red heat headline")
# New standard SMN instructions (wind, rain, Zonda)
ins_zonda = "1- Evitá salir al momento del fenómeno. 2- Cerrá puertas y ventanas para evitar la entrada de polvo y aire caliente. 3- Retirá o asegura objetos que puedan ser arrastrados por el viento, como macetas, sillas o toldos. 4- Conducí con precaución. 5- Hidratate y protegé tus ojos y nariz del polvo con anteojos y barbijo. 6- No enciendas fuego."
en_iz, how_iz = T.translate(ins_zonda, "instruction")
ok(how_iz == "dict" and not SPANISH.search(en_iz) and en_iz.count("\n") == 5, (how_iz, en_iz))
ins_rain = "1- No saques la basura. 2- Limpiá desagües y sumideros. 3- Alejate de zonas inundables. 4- Cortá el suministro eléctrico si ingresa agua. 5- Tené precaución al conducir."
en_ir, how_ir = T.translate(ins_rain, "instruction")
ok(how_ir == "dict" and not SPANISH.search(en_ir) and en_ir.count("\n") == 4, (how_ir, en_ir))
print("smn_i18n (extended Dec 2026 checks): all passed")
