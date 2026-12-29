"""Salva in dati/uscite.json le tracce intere (salita e discesa) delle uscite Camptocamp usate dal catalogo, per i GPX da scaricare.

Uso: python3 strumenti/tracce_uscite.py
Si lancia a mano quando una gita del catalogo prende o cambia il campo "uscita". Solo libreria standard.

In tratti.json di queste gite c'è solo la parte che serve al voto, quasi sempre la discesa: su un orologio porterebbe a salire
per la linea di discesa. Qui i punti sono tutti quelli dell'autore, non spostati né sfoltiti (la licenza CC BY-NC-ND 3.0 non
permette modifiche), con la quota registrata; si lasciano fuori gli orari. Una traccia con un buco di oltre BUCO_M metri si
salta: l'orologio lo unirebbe con una riga dritta. Per quella gita il GPX resta la linea di tratti.json.
"""
import json, math, pathlib, urllib.request

DATI = pathlib.Path(__file__).resolve().parent.parent / "dati"
RAGGIO, BUCO_M = 6378137.0, 600


def leggi(numero):
    r = urllib.request.Request(f"https://api.camptocamp.org/outings/{numero}?pl=it", headers={"User-Agent": "split-decision"})
    doc = json.load(urllib.request.urlopen(r, timeout=60))
    g = json.loads(doc["geometry"]["geom_detail"])
    pezzi = g["coordinates"] if g["type"] == "MultiLineString" else [g["coordinates"]]
    return [[round(math.degrees(2 * math.atan(math.exp(p[1] / RAGGIO)) - math.pi / 2), 6), round(math.degrees(p[0] / RAGGIO), 6), round(p[2])]
            for pezzo in pezzi for p in pezzo]


def metri(a, b):
    return math.hypot(a[0] - b[0], (a[1] - b[1]) * math.cos(math.radians(a[0]))) * 111195


def main():
    escluse, out = json.loads((DATI / "escluse.json").read_text(encoding="utf-8")), {}
    for g in json.loads((DATI / "catalogo.json").read_text(encoding="utf-8")):
        if not g.get("uscita") or g["gid"] in escluse:
            continue
        p = leggi(g["uscita"]["id"])
        buco = max(metri(a, b) for a, b in zip(p, p[1:]))
        if buco > BUCO_M:
            print(f"saltata, buco di {buco:.0f} m: {g['gid']}")
            continue
        out[g["gid"]] = {"id": g["uscita"]["id"], "pts": p}
    righe = ",\n".join(f"{json.dumps(k)}: {json.dumps(v, separators=(',', ':'))}" for k, v in out.items())
    (DATI / "uscite.json").write_text("{\n" + righe + "\n}\n", encoding="utf-8")
    print(len(out), "tracce")


if __name__ == "__main__":
    main()
