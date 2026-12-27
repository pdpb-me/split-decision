"""Ritaglia dai fogli TracciaBianca la mappa offline di ogni gita. Si lancia a mano, non nel ricalcolo quotidiano.

Uso: python3 strumenti/mappe_offline.py CARTELLA_FOGLI CARTELLA_USCITA [gid ...]
CARTELLA_FOGLI: i file .mbtiles scaricati da https://github.com/tel-la/TracciaBianca/releases (circa 700 MB l'uno).
Scrive in CARTELLA_USCITA, per ogni gita coperta per intero da un foglio:
  <gid>.mbtiles   mappa per le app (OruxMaps, Maps Viewer, Locus...), tessere JPEG
  <gid>.mappa     la stessa mappa per il sito, tessere WebP: 4 byte (lunghezza dell'indice, little endian), indice JSON, tessere
  <gid>.gpx       la traccia, dalla partenza alla cima
La traccia resta in un file a parte: Camptocamp è CC BY-SA, TracciaBianca CC BY-NC-SA, e non si possono fondere in un'opera sola.
Serve Pillow.
"""
import io, json, math, pathlib, sqlite3, struct, sys
from xml.sax.saxutils import escape

from PIL import Image

RADICE = pathlib.Path(__file__).resolve().parent.parent
MARGINE = 1500            # metri attorno alla traccia
JPEG, WEBP = 70, 65       # qualità: scritte e curve restano leggibili
LICENZA = "CC BY-NC-SA 4.0"
MODIFICA = "Ritaglio da TracciaBianca di Andrea Tellatin (https://github.com/tel-la/TracciaBianca), tessere ricompresse; " + LICENZA


def tessera(lat, lon, z):
    n = 2 ** z
    return int((lon + 180) / 360 * n), int((1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * n)


def riquadro(punti):
    """sud, ovest, nord, est, con il margine."""
    lat, lon = [p[0] for p in punti], [p[1] for p in punti]
    dlat = MARGINE / 110570
    dlon = MARGINE / (111320 * math.cos(math.radians(sum(lat) / len(lat))))
    return min(lat) - dlat, min(lon) - dlon, max(lat) + dlat, max(lon) + dlon


class Foglio:
    def __init__(self, percorso):
        self.nome = percorso.name
        self.db = sqlite3.connect(f"file:{percorso}?mode=ro", uri=True)
        self.meta = dict(self.db.execute("select name, value from metadata"))
        self.ovest, self.sud, self.est, self.nord = map(float, self.meta["bounds"].split(","))
        self.zoom = range(int(self.meta["minzoom"]), int(self.meta["maxzoom"]) + 1)

    def copre(self, r):
        return self.sud <= r[0] and self.ovest <= r[1] and self.nord >= r[2] and self.est >= r[3]

    def immagine(self, z, x, y):
        riga = self.db.execute("select tile_data from tiles where zoom_level=? and tile_column=? and tile_row=?",
                               (z, x, 2 ** z - 1 - y)).fetchone()
        if not riga:
            return None
        im = Image.open(io.BytesIO(riga[0])).convert("RGBA")
        fondo = Image.new("RGB", im.size, "white")
        fondo.paste(im, mask=im.getchannel("A"))
        return fondo


def codifica(im, formato, qualita):
    b = io.BytesIO()
    im.save(b, formato, quality=qualita)
    return b.getvalue()


def ritaglia(foglio, r):
    """{(z, x, y): (jpeg, webp)} per tutte le tessere che toccano il riquadro."""
    T = {}
    for z in foglio.zoom:
        x0, y0 = tessera(r[2], r[1], z)
        x1, y1 = tessera(r[0], r[3], z)
        for x in range(x0, x1 + 1):
            for y in range(y0, y1 + 1):
                im = foglio.immagine(z, x, y)
                if im is None:
                    raise ValueError(f"manca la tessera {z}/{x}/{y} in {foglio.nome}")
                T[z, x, y] = codifica(im, "JPEG", JPEG), codifica(im, "WEBP", WEBP)
    return T


def scrivi_mbtiles(percorso, nome, foglio, r, T):
    percorso.unlink(missing_ok=True)
    db = sqlite3.connect(percorso)
    db.execute("create table metadata (name text, value text)")
    db.execute("create table tiles (zoom_level integer, tile_column integer, tile_row integer, tile_data blob)")
    db.execute("create unique index tile_index on tiles (zoom_level, tile_column, tile_row)")
    db.executemany("insert into metadata values (?, ?)", {
        "name": nome, "format": "jpg", "type": "baselayer", "version": "1.3",
        "minzoom": str(foglio.zoom[0]), "maxzoom": str(foglio.zoom[-1]),
        "bounds": f"{r[1]:.6f},{r[0]:.6f},{r[3]:.6f},{r[2]:.6f}",
        "center": f"{(r[1] + r[3]) / 2:.6f},{(r[0] + r[2]) / 2:.6f},14",
        "description": MODIFICA, "attribution": foglio.meta.get("attribution", "")}.items())
    db.executemany("insert into tiles values (?, ?, ?, ?)",
                   [(z, x, 2 ** z - 1 - y, j) for (z, x, y), (j, _) in T.items()])
    db.commit()
    db.execute("vacuum")
    db.close()


def scrivi_mappa(percorso, nome, foglio, r, T):
    indice, dati = {}, bytearray()
    for (z, x, y), (_, w) in T.items():
        indice[f"{z}/{x}/{y}"] = [len(dati), len(w)]
        dati += w
    testa = json.dumps({"nome": nome, "limiti": [round(v, 6) for v in r], "zoom": [foglio.zoom[0], foglio.zoom[-1]],
                        "fonte": foglio.nome, "licenza": MODIFICA, "dati": foglio.meta.get("attribution", ""),
                        "tessere": indice}, ensure_ascii=False, separators=(",", ":")).encode()
    percorso.write_bytes(struct.pack("<I", len(testa)) + testa + dati)


def scrivi_gpx(percorso, g, t):
    fonte = g.get("c2c") or ""
    righe = [f'<trkpt lat="{la}" lon="{lo}"><ele>{q}</ele></trkpt>' for (la, lo), q in zip(t["pts"][::-1], t["z"][::-1])]
    percorso.write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n<gpx version="1.1" creator="split-decision" xmlns="http://www.topografix.com/GPX/1/1">\n'
        f'<metadata><name>{escape(g["nome"])}</name><desc>{escape("Fonte della linea: " + g["linea_fonte"] + ". " + fonte)}</desc></metadata>\n'
        f'<trk><name>{escape(g["nome"])}</name><trkseg>\n' + "\n".join(righe) + "\n</trkseg></trk>\n</gpx>\n", encoding="utf-8")


def main():
    fogli = [Foglio(p) for p in sorted(pathlib.Path(sys.argv[1]).glob("*.mbtiles"))]
    uscita, scelte = pathlib.Path(sys.argv[2]), set(sys.argv[3:])
    uscita.mkdir(parents=True, exist_ok=True)
    catalogo = json.loads((RADICE / "dati" / "catalogo.json").read_text(encoding="utf-8"))
    gite = {g["gid"]: g for g in (catalogo if isinstance(catalogo, list) else catalogo["gite"])}
    for t in json.loads((RADICE / "dati" / "tratti.json").read_text(encoding="utf-8")):
        gid = t["gid"]
        if gid not in gite or (scelte and gid not in scelte):
            continue
        r = riquadro(t["pts"])
        foglio = next((f for f in fogli if f.copre(r)), None)
        if not foglio:
            print("nessun foglio la copre per intero:", gid)
            continue
        T, nome = ritaglia(foglio, r), gite[gid]["nome"]
        scrivi_mbtiles(uscita / f"{gid}.mbtiles", nome, foglio, r, T)
        scrivi_mappa(uscita / f"{gid}.mappa", nome, foglio, r, T)
        scrivi_gpx(uscita / f"{gid}.gpx", gite[gid], t)
        print(gid, len(T), "tessere", *(f"{(uscita / (gid + e)).stat().st_size / 1e6:.1f} MB {e}" for e in (".mbtiles", ".mappa")))


if __name__ == "__main__":
    main()
