"""Previsioni meteo per i giorni che si possono scegliere sul sito (Open-Meteo, modello best_match).

Le gite vicine (celle di 0,2°) condividono lo stesso punto, alla quota media delle loro cime. Per ogni giorno, tra le 8 e le 16:
  prima   neve in cm dalle 17 del giorno prima del bollettino alle 8 (0 per il giorno del bollettino): il bollettino non la conosce
  neve    neve in cm durante la gita
  vento   massimo a 700 hPa (circa 3000 m), km/h
  nuvole  copertura media, %
  zero    zero termico massimo, m
Solo libreria standard.
"""
import collections, datetime, json, time, urllib.error, urllib.request

import eaws

GIORNI = 6   # quello del bollettino e i cinque dopo
VARS = ["snowfall", "wind_speed_700hPa", "cloud_cover", "freezing_level_height"]


def cella(lat, lon):
    return f"{round(lat / 0.2) * 0.2:.1f},{round(lon / 0.2) * 0.2:.1f}"


def giorni(data):
    g0 = datetime.date.fromisoformat(data)
    return [(g0 + datetime.timedelta(days=i)).isoformat() for i in range(GIORNI)]


def url(punti, data):
    """punti: [(lat, lon, quota)]"""
    G = giorni(data)
    lista = lambda i, f: ",".join(format(p[i], f) for p in punti)
    return (f"https://api.open-meteo.com/v1/forecast?latitude={lista(0, '.3f')}&longitude={lista(1, '.3f')}&elevation={lista(2, '.0f')}"
            f"&hourly={','.join(VARS)}&start_date={G[0]}&end_date={G[-1]}&timezone=Europe%2FRome")


def punti(tratti):
    """{cella: (lat, lon, quota)} con la media delle cime che ci cadono."""
    C = collections.defaultdict(list)
    for t in tratti:
        C[cella(*t["pts"][0])].append((*t["pts"][0], t["z"][0]))
    return {k: tuple(sum(x[i] for x in v) / len(v) for i in range(3)) for k, v in sorted(C.items())}


def riassumi(orario):
    """da 24 ore per GIORNI a un dizionario per giorno."""
    out, S = [], orario["snowfall"]
    for d in range(GIORNI):
        ore = range(d * 24 + 8, d * 24 + 16)
        v = {k: [orario[k][i] for i in ore if i < len(orario[k]) and orario[k][i] is not None] for k in VARS}
        if any(not x for x in v.values()):
            out.append(None)
            continue
        # il bollettino vale fino alle 17 del suo giorno: conta la neve che cade dopo
        prima = sum(x or 0 for x in S[17:d * 24 + 8]) if d else 0
        out.append({"prima": round(prima), "neve": round(sum(v["snowfall"])), "vento": round(max(v["wind_speed_700hPa"])),
                    "nuvole": round(sum(v["cloud_cover"]) / len(v["cloud_cover"])), "zero": round(max(v["freezing_level_height"]), -2)})
    return out


def leggi(tratti, data):
    """{cella: [giorno, ...]}; vuoto se il servizio non risponde."""
    P = punti(tratti)
    for attesa in (0, 65):   # limite di chiamate al minuto: un secondo tentativo
        time.sleep(attesa)
        try:
            r = json.load(urllib.request.urlopen(urllib.request.Request(url(list(P.values()), data), headers=eaws.UA), timeout=60))
            return {k: riassumi(x["hourly"]) for k, x in zip(P, r if isinstance(r, list) else [r])}
        except urllib.error.HTTPError as e:
            err = f"{e} {e.read()[:200]}"
            if "Daily" in err:
                break
        except Exception as e:
            err = e
    print("previsioni meteo non disponibili:", err)
    return {}
