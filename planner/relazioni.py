"""Relazioni recenti di scialpinismo da Camptocamp: quota neve, quantità, condizioni e segni di valanghe.

Le uscite sono contenuti individuali (CC BY-NC-ND): si leggono solo i campi strutturati, non il testo, e la pagina
rimanda sempre alla relazione originale. Niente viene salvato nel repository.
Solo libreria standard.
"""
import datetime, json, math, time, urllib.request
from concurrent.futures import ThreadPoolExecutor

UA = {"User-Agent": "ski-tour-planner/1.0"}
BOX = (44.8, 6.6, 47.0, 10.6)  # lat/lon min, lat/lon max


def merc(lat, lon):
    return lon * math.pi / 180 * 6378137, math.log(math.tan(math.pi / 4 + lat * math.pi / 360)) * 6378137


def unmerc(x, y):
    return (2 * math.atan(math.exp(y / 6378137.0)) - math.pi / 2) * 180 / math.pi, x / 6378137.0 * 180 / math.pi


def get(path):
    for i in range(4):
        try:
            return json.load(urllib.request.urlopen(urllib.request.Request("https://api.camptocamp.org" + path, headers=UA), timeout=60))
        except Exception as e:
            if i == 3:
                raise
            time.sleep(2 * (i + 1))


def esposizioni(rid):
    try:
        return get(f"/routes/{rid}?pl=it").get("orientations") or []
    except Exception:
        return []


def leggi(giorni):
    oggi = datetime.date.today()
    da = oggi - datetime.timedelta(days=giorni)
    x0, y0 = merc(BOX[0], BOX[1]); x1, y1 = merc(BOX[2], BOX[3])
    docs, off = [], 0
    while True:
        d = get(f"/outings?act=skitouring&bbox={x0:.0f},{y0:.0f},{x1:.0f},{y1:.0f}&date={da},{oggi}&limit=100&offset={off}&pl=it")
        docs += d["documents"]
        off += 100
        if off >= d.get("total", 0) or not d["documents"]:
            break
    with ThreadPoolExecutor(4) as ex:
        uscite = list(ex.map(lambda o: get(f"/outings/{o['document_id']}?pl=it"), docs))
        ids = sorted({r["document_id"] for f in uscite for r in f["associations"].get("routes", [])})
        rotte = dict(zip(ids, ex.map(esposizioni, ids)))
    out = []
    for o, f in zip(docs, uscite):
        loc = f["locales"][0]
        g = json.loads((f.get("geometry") or {}).get("geom") or "null")
        lat, lon = unmerc(*g["coordinates"][:2]) if g else (None, None)
        esp, rids = set(), []
        for r in f["associations"].get("routes", []):
            rid = r["document_id"]; rids.append(rid)
            esp |= set(rotte[rid])
        out.append({
            "fonte": "Camptocamp", "id": o["document_id"], "url": f"https://www.camptocamp.org/outings/{o['document_id']}",
            "data": f["date_start"], "titolo": loc.get("title"), "lat": round(lat, 5) if lat else None, "lon": round(lon, 5) if lon else None,
            "zone": [a["locales"][0]["title"] for a in f.get("areas", [])],
            "quota_min": f.get("elevation_min"), "quota_max": f.get("elevation_max"), "dislivello": f.get("height_diff_up"),
            "esposizioni": sorted(esp), "rotte": rids,
            "neve_quantita": f.get("snow_quantity"), "neve_qualita": f.get("snow_quality"), "condizioni": f.get("condition_rating"),
            "quota_neve_salita": f.get("elevation_up_snow"), "quota_neve_discesa": f.get("elevation_down_snow"),
            "valanghe": f.get("avalanche_signs") or [],
        })
    out.sort(key=lambda r: r["data"], reverse=True)
    print(len(out), "relazioni Camptocamp dal", da)
    return out
