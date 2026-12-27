"""Scarica i dati della zona per strumenti/mappe_offline.py: OpenStreetMap da Overture Maps su AWS (circa 1,6 GB) e i rifugi da Camptocamp.

Uso: python3 strumenti/scarica_dati_mappe.py CARTELLA [VERSIONE]
Le versioni sono in https://docs.overturemaps.org/release/latest/ e restano su AWS per circa due mesi.
Serve pyarrow. Se c'è HTTPS_PROXY lo usa.
"""
import json, math, os, pathlib, sys, time, urllib.request

import pyarrow.compute as pc, pyarrow.dataset as ds, pyarrow.fs as fs, pyarrow.parquet as pq

VERSIONE = "2026-12-16.0"
SUD, OVEST, NORD, EST = 45.35, 6.85, 47.05, 10.55
TIPI = {"land": "base", "water": "base", "infrastructure": "base", "segment": "transportation", "building": "buildings", "division": "divisions"}
COLONNE = ("bbox", "geometry", "subtype", "class", "names", "elevation", "sources")


def rifugi():
    """[nome, quota, lat, lon] di rifugi e bivacchi: OpenStreetMap, nell'estratto Overture, spesso non ne ha il nome."""
    R = 6378137
    metri = lambda lat, lon: (math.radians(lon) * R, math.log(math.tan(math.pi / 4 + math.radians(lat) / 2)) * R)
    box = ",".join(str(int(v)) for v in (*metri(SUD, OVEST), *metri(NORD, EST)))
    out = []
    for tipo in ("hut", "shelter"):
        inizio, totale = 0, 1
        while inizio < totale:
            d = json.load(urllib.request.urlopen(urllib.request.Request(
                f"https://api.camptocamp.org/waypoints?wtyp={tipo}&bbox={box}&limit=100&offset={inizio}", headers={"User-Agent": "split-decision"}), timeout=60))
            for x in d["documents"]:
                X, Y = json.loads(x["geometry"]["geom"])["coordinates"][:2]
                nomi = {l["lang"]: l["title"] for l in x["locales"]}
                nome = next((nomi[l] for l in ("it", "de", "fr") if l in nomi), next(iter(nomi.values())))
                out.append([nome, x["elevation"], round(math.degrees(2 * math.atan(math.exp(Y / R)) - math.pi / 2), 5), round(math.degrees(X / R), 5)])
            totale, inizio = d["total"], inizio + 100
            time.sleep(0.5)
    return out


def main():
    cartella, versione = pathlib.Path(sys.argv[1]), (sys.argv[2:] or [VERSIONE])[0]
    cartella.mkdir(parents=True, exist_ok=True)
    proxy = os.environ.get("HTTPS_PROXY")
    s3 = fs.S3FileSystem(anonymous=True, region="us-west-2", **({"proxy_options": proxy} if proxy else {}))
    box = ((pc.field("bbox", "xmin") < EST) & (pc.field("bbox", "xmax") > OVEST)
           & (pc.field("bbox", "ymin") < NORD) & (pc.field("bbox", "ymax") > SUD))
    for tipo, tema in TIPI.items():
        d = ds.dataset(f"overturemaps-us-west-2/release/{versione}/theme={tema}/type={tipo}/", filesystem=s3, format="parquet")
        t = d.to_table(columns=[c for c in COLONNE if c in d.schema.names], filter=box)
        pq.write_table(t, cartella / f"{tipo}.parquet")
        print(tipo, t.num_rows)
    capanne = rifugi()
    (cartella / "rifugi.json").write_text(json.dumps(capanne, ensure_ascii=False), encoding="utf-8")
    print("rifugi", len(capanne))


if __name__ == "__main__":
    main()
