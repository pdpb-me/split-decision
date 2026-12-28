"""Porta in dati/tratti.json la traccia GPS di un'uscita Camptocamp, o la linea di un itinerario. Si lancia a mano.

Uso: python3 strumenti/camptocamp.py CARTELLA uscita ID GID
     python3 strumenti/camptocamp.py CARTELLA itinerario ID GID
La gita deve essere già in dati/catalogo.json. CARTELLA è la cache del terreno di strumenti/linee.py.

Della traccia vale la discesa, dal punto più alto al più basso; se la discesa manca o è più corta della salita di oltre
60 m di dislivello, vale la salita. I punti sono quelli della traccia, sfoltiti a 10 m e ripresi ogni 20 m: la linea non
viene spostata. Le quote sono quelle del modello del terreno.

Licenze. Gli itinerari di Camptocamp sono CC BY-SA 3.0. Le uscite sono CC BY-NC-ND 3.0: la traccia si può ripubblicare
senza modificarla e senza scopo commerciale, citando l'autore e il link. Per questo il catalogo tiene in "uscita" autore,
data, link e licenza di ogni traccia, la pagina li mostra nella scheda della gita, e queste linee non passano sotto la
licenza del resto di dati/.
"""
import json, math, sys, urllib.request

import linee

API = "https://api.camptocamp.org"
RAGGIO = 6378137.0


def leggi(tipo, numero):
    return json.load(urllib.request.urlopen(urllib.request.Request(f"{API}/{tipo}/{numero}?pl=it", headers={"User-Agent": "split-decision"}), timeout=60))


def traccia(doc):
    """i punti (lat, lon) della traccia, nell'ordine in cui sono scritti."""
    g = json.loads((doc.get("geometry") or {}).get("geom_detail") or "null")
    if not g:
        raise SystemExit("il documento non ha una traccia")
    pezzi = g["coordinates"] if g["type"] == "MultiLineString" else [g["coordinates"]]
    return [(math.degrees(2 * math.atan(math.exp(p[1] / RAGGIO)) - math.pi / 2), math.degrees(p[0] / RAGGIO)) for pezzo in pezzi for p in pezzo]


def linea(punti):
    """dalla traccia (lat, lon) alla linea della gita: punti LV95 ogni 20 m dal più alto al più basso, e le quote."""
    p = [linee.wgs_lv95(*q) for q in punti]
    rado = [p[0]]
    for q in p[1:]:
        if math.hypot(q[0] - rado[-1][0], q[1] - rado[-1][1]) >= 10:
            rado.append(q)
    rs = linee.ricampiona(rado); z = linee.profilo(rs)
    if sum(v is None for v in z) > 0.05 * len(z):
        raise SystemExit("mancano quote del terreno lungo la traccia")
    for i, v in enumerate(z):
        if v is None:
            z[i] = z[i - 1] if i else next(x for x in z if x is not None)
    alto = max(range(len(z)), key=lambda i: z[i])
    su, giu = list(range(alto, -1, -1)), list(range(alto, len(z)))
    cala = lambda idx: z[idx[0]] - min(z[i] for i in idx) if len(idx) > 1 else 0
    idx = giu if len(giu) > 10 and cala(giu) >= cala(su) - 60 else su
    idx = idx[:min(range(len(idx)), key=lambda j: z[idx[j]]) + 1]
    return [rs[i] for i in idx], [z[i] for i in idx]


def main():
    if len(sys.argv) != 5 or sys.argv[2] not in ("uscita", "itinerario"):
        raise SystemExit(__doc__)
    terreno, tipo, numero, gid = linee.Terreno(sys.argv[1]), sys.argv[2], sys.argv[3], sys.argv[4]
    f = linee.RADICE / "dati" / "catalogo.json"
    catalogo = json.loads(f.read_text(encoding="utf-8"))
    g = next(x for x in catalogo if x["gid"] == gid)
    doc = leggi("outings" if tipo == "uscita" else "routes", numero)
    pd, zd = linea(traccia(doc))
    nuovo = {"gid": gid, **linee.misura(pd, zd, *linee.griglia(terreno, pd))}
    tratti = [t for t in linee.leggi_tratti("tratti.json") if t["gid"] != gid] + [nuovo]
    ordine = {x["gid"]: i for i, x in enumerate(catalogo)}
    linee.scrivi_tratti("tratti.json", sorted(tratti, key=lambda t: ordine[t["gid"]]))
    if tipo == "uscita":
        g["linea_fonte"] = "traccia GPS"
        g["uscita"] = {"id": int(numero), "autore": doc["author"]["name"], "data": doc["date_start"], "licenza": doc["license"]["id"]}
        # una traccia vera non ha la linea meno ripida
        linee.scrivi_tratti("tratti_dolce.json", [t for t in linee.leggi_tratti("tratti_dolce.json") if t["gid"] != gid])
    else:
        g["linea_fonte"] = "itinerario Camptocamp"; g["c2c"] = f"https://www.camptocamp.org/routes/{numero}"; g.pop("uscita", None)
    f.write_text(json.dumps(catalogo, ensure_ascii=False, indent=1), encoding="utf-8")
    print(gid, "da", nuovo["z"][0], "a", nuovo["z"][-1], "m,", nuovo["n"], "punti")


if __name__ == "__main__":
    main()
