"""Altezza neve misurata dalle stazioni SLF (rete automatica IMIS e campi di misura degli osservatori).

Fonte: https://measurement-api.slf.ch/public/api/ (imis/stations, imis/station/<codice>/measurements,
study-plot/stations, study-plot/station/<codice>/measurements). Solo Svizzera e zone di confine.
Per ogni stazione: codice, nome, lat, lon, quota, hs (cm, ultima misura), hn24 (cm di neve fresca in 24 h, solo campi
di misura), ora (UTC), rete. Le misure più vecchie di ETA_MAX ore si scartano.
Solo libreria standard.
"""
import datetime, json, time, urllib.error, urllib.request
from concurrent.futures import ThreadPoolExecutor

API = "https://measurement-api.slf.ch/public/api/"
BOX = (45.7, 6.8, 47.1, 10.6)   # lat min, lon min, lat max, lon max: dal Vallese all'Engadina
UA = {"User-Agent": "ski-tour-planner/1.0"}
ETA_MAX = 48


def get(path):
    for attesa in (0, 5):
        time.sleep(attesa)
        try:
            return json.load(urllib.request.urlopen(urllib.request.Request(API + path, headers=UA), timeout=20))
        except urllib.error.HTTPError as e:
            if e.code < 500:      # stazione senza misure: inutile riprovare
                return None
            err = e
        except Exception as e:
            err = e
    print("  errore", path, err)
    return None


def leggi():
    out = []
    limite = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=ETA_MAX)
    for rete, pre in (("IMIS", "imis"), ("campo di misura", "study-plot")):
        st = get(pre + "/stations") or []
        st = [s for s in st if BOX[0] <= s["lat"] <= BOX[2] and BOX[1] <= s["lon"] <= BOX[3] and s.get("type", "SNOW_FLAT") == "SNOW_FLAT"]
        print(rete, len(st), "stazioni")
        with ThreadPoolExecutor(5) as ex:
            misure = list(ex.map(lambda s: get(f"{pre}/station/{s['code']}/measurements"), st))
        for s, m in zip(st, misure):
            m = [x for x in m or [] if x.get("HS") is not None]
            if not m:
                continue
            u = max(m, key=lambda x: x["measure_date"])
            if datetime.datetime.fromisoformat(u["measure_date"].replace("Z", "+00:00")) < limite:
                continue
            out.append({"codice": s["code"], "nome": s["label"], "lat": round(s["lat"], 5), "lon": round(s["lon"], 5), "quota": round(s["elevation"]),
                        "hs": round(u["HS"]), "hn24": u.get("HN_1D"), "ora": u["measure_date"], "rete": rete})
    print(len(out), "stazioni con altezza neve")
    return out
