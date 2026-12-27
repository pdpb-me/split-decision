"""Bollettini valanghe EAWS (SLF e AINEVA) e microregioni.

- Geometrie delle microregioni: dati/eaws/<regione>_micro-regions.geojson
  (da https://gitlab.com/eaws/eaws-regions, licenza CC0; si usano solo quelle senza end_date).
- Bollettini: https://static.avalanche.report/eaws_bulletins/<data>/<data>-<regione>.it.json (CAAML v6).
  Il bollettino del giorno dopo esce verso le 17; SLF lo aggiorna di solito alle 8.
Solo libreria standard.
"""
import datetime, json, pathlib, time, urllib.error, urllib.request

DATI = pathlib.Path(__file__).resolve().parent.parent / "dati"

REGIONI = ["CH", "IT-21", "IT-23", "IT-25"]
NOMI = {"CH": "SLF", "IT-21": "AINEVA Piemonte", "IT-23": "AINEVA Valle d'Aosta", "IT-25": "AINEVA Lombardia"}
LIV = {"low": 1, "moderate": 2, "considerable": 3, "high": 4, "very_high": 5, "no_snow": 0, "no_rating": 0}
ASP = {"N": 0, "NE": 1, "E": 2, "SE": 3, "S": 4, "SW": 5, "W": 6, "NW": 7}
PROB_IT = {"new_snow": "neve fresca", "wind_slab": "neve ventata", "persistent_weak_layers": "strati deboli persistenti",
           "wet_snow": "neve bagnata", "gliding_snow": "valanghe di slittamento", "no_distinct_avalanche_problem": "nessun problema distinto",
           "cornices": "cornici", "favourable_situation": "situazione favorevole"}
LIMITE_BOSCO = 2000  # quota usata quando il bollettino dice "limite del bosco" (treeline)
UA = {"User-Agent": "ski-tour-planner/1.0"}

_polys = None


def _load_polys():
    global _polys
    if _polys is None:
        _polys = []
        for r in REGIONI:
            d = json.loads((DATI / "eaws" / f"{r}_micro-regions.geojson").read_text(encoding="utf-8"))
            for f in d["features"]:
                if f["properties"].get("end_date"):
                    continue
                g = f["geometry"]
                polys = g["coordinates"] if g["type"] == "MultiPolygon" else [g["coordinates"]]
                for p in polys:
                    xs = [c[0] for c in p[0]]; ys = [c[1] for c in p[0]]
                    _polys.append((f["properties"]["id"], (min(xs), min(ys), max(xs), max(ys)), p))
    return _polys


def _in_ring(x, y, ring):
    inside = False
    j = len(ring) - 1
    for i in range(len(ring)):
        xi, yi = ring[i][0], ring[i][1]; xj, yj = ring[j][0], ring[j][1]
        if (yi > y) != (yj > y) and x < (xj - xi) * (y - yi) / (yj - yi) + xi:
            inside = not inside
        j = i
    return inside


def microregione(lat, lon):
    for rid, (x0, y0, x1, y1), p in _load_polys():
        if x0 <= lon <= x1 and y0 <= lat <= y1 and _in_ring(lon, lat, p[0]) and not any(_in_ring(lon, lat, h) for h in p[1:]):
            return rid
    return None


def regione_di(rid):
    return "CH" if rid.startswith("CH") else rid[:5]


def scarica(data, regione):
    """bollettino CAAML della regione per la data (AAAA-MM-GG); None se non ancora pubblicato o non raggiungibile."""
    url = f"https://static.avalanche.report/eaws_bulletins/{data}/{data}-{regione}.it.json"
    for attesa in (0, 5, 20):
        time.sleep(attesa)
        try:
            return json.load(urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=60))
        except urllib.error.HTTPError as e:
            if e.code in (403, 404):   # non ancora pubblicato: inutile riprovare
                return None
            err = e
        except Exception as e:
            err = e
    print(f"bollettino {regione} non raggiungibile:", err)
    return None


def vale(raw, data):
    """vero se il bollettino copre le 12 (UTC) della data chiesta."""
    v = raw.get("validTime") or {}
    if not v.get("startTime") or not v.get("endTime"):
        return False
    t = datetime.datetime.fromisoformat(data + "T12:00:00+00:00")
    iso = lambda x: datetime.datetime.fromisoformat(x.replace("Z", "+00:00"))
    return iso(v["startTime"]) <= t <= iso(v["endTime"])


def _quota(v):
    if v is None:
        return None
    return LIMITE_BOSCO if str(v).lower() == "treeline" else int(float(v))


class Bollettino:
    """bollettino di una microregione: grado alla quota e problemi con esposizioni e quote."""

    def __init__(self, rid, raw, data):
        self.rid, self.data, self.raw = rid, data, raw
        self.nome = next((g.get("name") for g in raw["regions"] if g["regionID"] == rid), rid)
        self.fonte = NOMI[regione_di(rid)]
        self.pubblicato = raw.get("publicationTime")
        self.treeline = False
        self.gradi = []
        for d in raw.get("dangerRatings", []):
            e = d.get("elevation") or {}
            self.treeline |= "treeline" in (str(e.get("lowerBound")), str(e.get("upperBound")))
            self.gradi.append({"g": LIV.get(d["mainValue"], 0), "lo": _quota(e.get("lowerBound")), "hi": _quota(e.get("upperBound")),
                               "quando": d.get("validTimePeriod", "all_day"),
                               "sub": ((d.get("customData") or {}).get("CH") or {}).get("subdivision")})
        self.problemi = []
        for p in raw.get("avalancheProblems", []):
            e = p.get("elevation") or {}
            self.treeline |= "treeline" in (str(e.get("lowerBound")), str(e.get("upperBound")))
            self.problemi.append({"tipo": p["problemType"], "asp": sorted({ASP[a] for a in p.get("aspects", []) if a in ASP}),
                                  "lo": _quota(e.get("lowerBound")), "hi": _quota(e.get("upperBound")),
                                  "quando": p.get("validTimePeriod", "all_day"),
                                  "g": LIV.get(p.get("dangerRatingValue"), None),
                                  "freq": p.get("frequency"), "stab": p.get("snowpackStability"), "taglia": p.get("avalancheSize")})
        self.max = max([g["g"] for g in self.gradi] or [0])
        self.svizzero = rid.startswith("CH")
        self.testo = " ".join(((raw.get(k) or {}).get("comment") or "") for k in ("avalancheActivity", "snowpackStructure"))
        self.tendenza = "; ".join((t.get("highlights") or t.get("tendencyType") or "") for t in raw.get("tendency", []) if isinstance(t, dict))

    def grado(self, z):
        """grado di pericolo alla quota z (il più alto tra mattino e pomeriggio).
        SLF dà un solo grado, valido nella zona indicata: sotto la quota della zona vale un grado in meno."""
        if self.svizzero:
            g = self.max
            los = [p["lo"] for p in self.problemi if p["lo"] is not None and (p["g"] is None or p["g"] == g)]
            if g >= 2 and los and all(p["lo"] is not None for p in self.problemi if p["g"] in (None, g)) and z < min(los):
                return g - 1
            return g
        best = 0
        for d in self.gradi:
            if (d["lo"] is None or z >= d["lo"]) and (d["hi"] is None or z < d["hi"]):
                best = max(best, d["g"])
        return best or self.max

    def critici(self, z, sett):
        """problemi la cui zona (quota ed esposizione) contiene il punto."""
        out = []
        for p in self.problemi:
            if p["tipo"] in ("no_distinct_avalanche_problem", "favourable_situation"):
                continue
            if (p["lo"] is None or z >= p["lo"]) and (p["hi"] is None or z <= p["hi"]) and (not p["asp"] or sett in p["asp"]):
                out.append(p["tipo"])
        return out


def bollettini(data):
    """{microregione: Bollettino} per tutte le regioni disponibili alla data; e lista delle regioni mancanti."""
    out, manca = {}, []
    for r in REGIONI:
        d = scarica(data, r)
        validi = [b for b in (d or {}).get("bulletins", []) if vale(b, data)]
        if not validi:
            manca.append(r)
            continue
        for b in validi:
            for g in b["regions"]:
                out[g["regionID"]] = Bollettino(g["regionID"], b, data)
    return out, manca
