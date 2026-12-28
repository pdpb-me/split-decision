"""Disegna la mappa offline di ogni gita da dati aperti. Si lancia a mano, non nel ricalcolo quotidiano.

Uso: python3 strumenti/mappe_offline.py CARTELLA_TERRENO CARTELLA_OSM CARTELLA_USCITA [gid ...]
CARTELLA_TERRENO: il terreno a 5 m di ogni gita, da strumenti/scarica_terreno.py.
CARTELLA_OSM: i dati scaricati da strumenti/scarica_dati_mappe.py.
Scrive <gid>.mappa: 4 byte (lunghezza dell'indice, little endian), indice JSON con traccia e fonti, tessere WebP da zoom 12 a 16.
Aggiorna planner/offline/pesi.json: il sito mostra il link solo per le gite che ci sono.
Le pendenze hanno le stesse classi e gli stessi colori delle mappe del sito (strumenti/mappe.py).
Servono numpy, scipy, Pillow, contourpy, shapely, pyarrow, rasterio e fonttools con brotli.
"""
import concurrent.futures, functools, io, json, math, pathlib, re, struct, sys

import contourpy, numpy as np, pyarrow.compute as pc, pyarrow.parquet as pq, rasterio, shapely
from fontTools.ttLib import TTFont
from PIL import Image, ImageDraw, ImageFilter, ImageFont
from rasterio.windows import from_bounds
from scipy import ndimage

RADICE = pathlib.Path(__file__).resolve().parent.parent
MARGINE = 1500            # metri attorno alla traccia
ZOOM = range(12, 17)
QUALITA = 65
TERRENI = {"swissALTI3D": "swissALTI3D 2 m © swisstopo", "Piemonte": "DTM 5 m ripresa aerea ICE 2009-2011, Regione Piemonte (CC BY 4.0)",
           "Valle d'Aosta": "dati estratti dal Modello Digitale del Terreno (DTM) della Regione Autonoma Valle d'Aosta, 2 m (CC BY 4.0)"}
BASE = "swissALTIRegio 10 m © swisstopo, in Italia da TINITALY 1.1 (INGV, CC BY 4.0), in Francia da RGE ALTI (IGN)"
FONTI = "Nomi, strade e sentieri: © OpenStreetMap contributors (ODbL), estratto Overture Maps. Rifugi: Camptocamp (CC BY-SA)."
RIFUGI = re.compile(r"\b(rifugio|bivacco|capanna|cap\.|cabane|refuge|bivouac|biwak|camona|chamanna|ospizio|hospiz|hospice|sac|cas)\b|h(ü|ue)tte\b", re.I)
SS = 2                    # disegno al doppio, poi ridotto
CLASSI = [(30, (255, 221, 64)), (35, (247, 148, 40)), (40, (222, 60, 60)), (45, (140, 70, 160))]   # le stesse del sito
INCHIOSTRO, CURVA, ACQUA, RIFUGIO = (22, 22, 22), (112, 84, 58), (52, 116, 168), (176, 30, 40)


@functools.cache
def carattere(peso, corpo):
    f = TTFont(RADICE / "planner" / "font" / f"ibm-plex-sans-latin-{peso}-normal.woff2")
    f.flavor = None; b = io.BytesIO(); f.save(b); b.seek(0)
    return ImageFont.truetype(b, corpo)


def pixel(lat, lon, z):
    n = 256 * 2 ** z
    return (np.asarray(lon) + 180) / 360 * n, (1 - np.arcsinh(np.tan(np.radians(lat))) / math.pi) / 2 * n


def gradi(x, y, z):
    n = 256 * 2 ** z
    return np.degrees(np.arctan(np.sinh(math.pi * (1 - 2 * y / n)))), x / n * 360 - 180


def lv95(lat, lon):
    p, l = (lat * 3600 - 169028.66) / 1e4, (lon * 3600 - 26782.5) / 1e4
    return (2600072.37 + 211455.93 * l - 10938.51 * l * p - 0.36 * l * p ** 2 - 44.54 * l ** 3,
            1200147.07 + 308807.95 * p + 3745.25 * l ** 2 + 76.63 * p ** 2 - 194.56 * l ** 2 * p + 119.79 * p ** 3)


class Terreno:
    def __init__(self, tif, r):
        E, N = lv95(np.array([r[0], r[0], r[2], r[2]]), np.array([r[1], r[3], r[1], r[3]]))
        with rasterio.open(tif) as f:
            w = from_bounds(E.min() - 200, N.min() - 200, E.max() + 200, N.max() + 200, f.transform).round_offsets().round_lengths()
            z = f.read(1, window=w).astype(float); t = f.window_transform(w)
            self.fine = float(f.tags()["fine"])
            usati = [TERRENI[n] for n, q in json.loads(f.tags()["fonti"]).items() if q["quota"] > 0]
            self.fonti = "Terreno, rielaborato su celle da 5 m: " + "; ".join(usati + ([BASE] if self.fine < 1 else [])) + ". "
            if z.size == 0 or (f.nodata is not None and (z == f.nodata).any()) or z.min() < -10:
                raise ValueError("terreno incompleto")
        self.G = t.a
        self.z = z[::-1]                                   # righe da sud a nord
        self.E0, self.N0 = t.c + self.G / 2, t.f - self.G * (z.shape[0] - .5)   # centro della cella in basso a sinistra
        k = lambda m: ndimage.convolve(self.z, np.array(m) / (8 * self.G))
        self.gx, self.gy = k([[1, 0, -1], [2, 0, -2], [1, 0, -1]]), k([[1, 2, 1], [0, 0, 0], [-1, -2, -1]])
        self.pend = np.degrees(np.arctan(np.hypot(self.gx, self.gy)))
        # le curve seguono un terreno appena lisciato, altrimenti la griglia le fa a gradini
        self.liscio = ndimage.gaussian_filter(self.z, 0.8)

    def su(self, griglia, lat, lon, ordine=1):
        E, N = lv95(lat, lon)
        return ndimage.map_coordinates(griglia, [(N - self.N0) / self.G, (E - self.E0) / self.G], order=ordine, mode="nearest")


class Foglio:
    """un livello di zoom, intero, allineato alle tessere."""

    def __init__(self, r, z, T, O):
        self.z, self.T, self.O, self.r = z, T, O, r
        x0, y0 = pixel(r[2], r[1], z); x1, y1 = pixel(r[0], r[3], z)
        self.tx0, self.ty0, self.tx1, self.ty1 = int(x0 // 256), int(y0 // 256), int(x1 // 256), int(y1 // 256)
        self.x0, self.y0 = self.tx0 * 256, self.ty0 * 256
        self.w, self.h = (self.tx1 - self.tx0 + 1) * 256 * SS, (self.ty1 - self.ty0 + 1) * 256 * SS
        self.occupati = []
        self.R = (*map(float, self.xy(r[2], r[1])), *map(float, self.xy(r[0], r[3])))   # il riquadro della gita, in pixel

    def xy(self, lat, lon):
        x, y = pixel(lat, lon, self.z)
        return (x - self.x0) * SS, (y - self.y0) * SS

    def linee(self, g):
        for p in shapely.get_parts(g):
            if p.geom_type == "LineString":
                c = shapely.get_coordinates(p); x, y = self.xy(c[:, 1], c[:, 0])
                yield list(zip(x.tolist(), y.tolist()))

    def poligono(self, d, g, **k):
        for p in shapely.get_parts(g):
            if p.geom_type == "Polygon":
                c = shapely.get_coordinates(p.exterior); x, y = self.xy(c[:, 1], c[:, 0])
                d.polygon(list(zip(x.tolist(), y.tolist())), **k)
                for b in p.interiors:
                    c = shapely.get_coordinates(b); x, y = self.xy(c[:, 1], c[:, 0])
                    d.polygon(list(zip(x.tolist(), y.tolist())), fill=0)

    def maschera(self, geometrie, sfuma=0):
        m = Image.new("L", (self.w, self.h)); d = ImageDraw.Draw(m)
        for g in geometrie:
            self.poligono(d, g, fill=255)
        return np.asarray(m.filter(ImageFilter.GaussianBlur(sfuma)) if sfuma else m)

    # ---- fondo
    def fondo(self):
        T, sfuma = self.T, max(0, 14.5 - self.z)
        gx, gy = (ndimage.gaussian_filter(a, 0.6 + sfuma) for a in (T.gx, T.gy))
        maschere = self.maschera(self.O["bosco"], SS), self.maschera(self.O["ghiaccio"]), self.maschera(self.O["laghi"])
        # a strisce: allo zoom 16 il foglio intero in virgola mobile non sta in memoria con più gite insieme
        im = Image.new("RGB", (self.w, self.h))
        for y in range(0, self.h // SS, 256):
            im.paste(self.striscia(y, (gx, gy, T.pend), [m[y * SS:(y + 256) * SS] for m in maschere]), (0, y * SS))
        return im

    def striscia(self, y0, campi, maschere):
        # campi calcolati alla risoluzione finale e poi portati al doppio, con una riga in più sopra e sotto per non vedere le giunte
        ys, xs = np.mgrid[y0 - 1:y0 + 257, 0:self.w // SS]
        lat, lon = gradi(self.x0 + xs + .5, self.y0 + ys + .5, self.z)
        gx, gy, pend = (np.asarray(Image.fromarray(self.T.su(a, lat, lon).astype(np.float32)).resize((self.w, 258 * SS), Image.BILINEAR))[SS:-SS] for a in campi)
        bosco, ghiaccio, lago = (m[..., None].astype(np.float32) / 255 for m in maschere)
        L = (-.5, .5, math.sqrt(.5))
        luce = np.clip((-gx * L[0] - gy * L[1] + L[2]) / np.sqrt(gx * gx + gy * gy + 1), 0, 1) / L[2]
        ombra = np.clip(0.74 + 0.26 * luce, 0.72, 1.04)[..., None].astype(np.float32)
        colore = lambda *c: np.array(c, np.float32)
        rgb = np.full((*pend.shape, 3), (250, 249, 246), np.float32)
        rgb += (colore(205, 222, 190) - rgb) * bosco * 0.75
        rgb += (colore(222, 238, 247) - rgb) * ghiaccio
        for (s, c), fine in zip(CLASSI, [s for s, _ in CLASSI[1:]] + [91]):
            m = (pend >= s) & (pend < fine)
            rgb[m] = rgb[m] * 0.22 + colore(*c) * 0.78
        rgb *= ombra
        rgb += (colore(168, 206, 230) - rgb) * lago
        return Image.fromarray(rgb.clip(0, 255).astype(np.uint8))

    # ---- linee
    def curve(self, im):
        z = self.z
        passo = {12: 200, 13: 100, 14: 100, 15: 20, 16: 20}[z]
        T = self.T; ny, nx = T.liscio.shape
        gen = contourpy.contour_generator(z=T.liscio)
        strato = Image.new("RGBA", im.size, CURVA + (0,)); d = ImageDraw.Draw(strato)
        self.quote = []
        for q in range(int(T.z.min() // passo + 1) * passo, int(T.z.max()) + 1, passo):
            cento = q % (500 if z < 14 else 100) == 0
            for l in gen.lines(q):
                if len(l) < 8:
                    continue
                la, lo = self._geo(T.E0 + l[:, 0] * T.G, T.N0 + l[:, 1] * T.G)
                x, y = self.xy(la, lo); P = list(zip(x.tolist(), y.tolist()))
                d.line(P, fill=CURVA + ((210 if cento else 120),), width=max(1, round((1.3 if cento else 0.7) * SS)), joint="curve")
                if cento and z >= 14:
                    self.quote.append((q, np.array(P)))
        im.paste(strato, (0, 0), strato)

    @staticmethod
    def _geo(E, N):
        """da LV95 a gradi, formule approssimate di swisstopo."""
        y, x = (E - 2600000) / 1e6, (N - 1200000) / 1e6
        lo = 2.6779094 + 4.728982 * y + 0.791484 * y * x + 0.1306 * y * x ** 2 - 0.0436 * y ** 3
        la = 16.9023892 + 3.238272 * x - 0.270978 * y ** 2 - 0.002528 * x ** 2 - 0.0447 * y ** 2 * x - 0.0140 * x ** 3
        return la * 100 / 36, lo * 100 / 36

    def tratteggio(self, d, P, tratto, vuoto, **k):
        P = np.array(P); s = np.r_[0, np.cumsum(np.hypot(*np.diff(P, axis=0).T))]
        a = 0.0
        while a < s[-1]:
            t = np.r_[a, s[(s > a) & (s < a + tratto)], min(a + tratto, s[-1])]
            d.line(list(zip(np.interp(t, s, P[:, 0]).tolist(), np.interp(t, s, P[:, 1]).tolist())), **k)
            a += tratto + vuoto

    def vie(self, im):
        z, d = self.z, ImageDraw.Draw(im); g = {12: .5, 13: .7, 14: .85, 15: 1, 16: 1.25}[z] * SS
        for t in self.O["torrenti"]:
            for P in self.linee(t):
                d.line(P, fill=ACQUA, width=max(1, round(1.0 * g)), joint="curve")
        if z >= 14:
            for c, t in self.O["vie"]:
                if c in ("path", "footway", "steps", "track"):
                    for P in self.linee(t):
                        if c == "track":
                            d.line(P, fill=(255, 255, 255), width=round(3 * g)); self.tratteggio(d, P, 9 * g, 2.5 * g, fill=(70, 66, 60), width=max(1, round(1.4 * g)))
                        elif z >= 15:
                            self.tratteggio(d, P, 4 * g, 3 * g, fill=(70, 66, 60), width=max(1, round(1.1 * g)))
        strade = [(c, t) for c, t in self.O["vie"] if c in ("secondary", "tertiary", "primary", "unclassified", "residential", "service")]
        for bordo in (True, False):
            for c, t in strade:
                if c in ("residential", "service") and z < 15:
                    continue
                w = 4.2 if c in ("primary", "secondary", "tertiary") else 2.8
                for P in self.linee(t):
                    d.line(P, fill=(95, 90, 84) if bordo else (255, 255, 255), width=round((w + (1.6 if bordo else 0)) * g), joint="curve")
        if z >= 14:
            for t in self.O["funivie"]:
                for P in self.linee(t):
                    d.line(P, fill=(40, 40, 40), width=max(1, round(1.2 * g)))
        if z >= 15:
            for p in self.O["edifici"]:
                self.poligono(d, p, fill=(84, 78, 72))

    # ---- scritte
    def libero(self, b, m=3):
        m *= SS
        b = (b[0] - m, b[1] - m, b[2] + m, b[3] + m)
        if b[0] < self.R[0] or b[1] < self.R[1] or b[2] > self.R[2] or b[3] > self.R[3] or any(b[0] < o[2] and o[0] < b[2] and b[1] < o[3] and o[1] < b[3] for o in self.occupati):
            return False
        self.occupati.append(b)
        return True

    def scritta(self, d, lat, lon, testo, corpo, colore, peso=400, segno=None):
        x, y = map(float, self.xy(lat, lon)); f = carattere(peso, round(corpo * SS))
        if not (self.R[0] < x < self.R[2] and self.R[1] < y < self.R[3]):
            return
        l, a, r, b = d.multiline_textbbox((0, 0), testo, font=f, spacing=0); w, h = r - l, b - a; s = 6 * SS if segno else 0
        for px, py in [(x + s, y - h / 2), (x - s - w, y - h / 2), (x - w / 2, y - s - h), (x - w / 2, y + s)] if segno else [(x - w / 2, y - h / 2)]:
            if self.libero((px, py, px + w, py + h)):
                if segno:
                    self.segno(d, x, y, segno, colore)
                d.multiline_text((px - l, py - a), testo, font=f, fill=colore, stroke_width=round(1.6 * SS), stroke_fill=(255, 255, 255), spacing=0)
                return
        if segno:
            self.segno(d, x, y, segno, colore)

    def segno(self, d, x, y, tipo, colore):
        s = 4 * SS
        if tipo == "cima":
            d.polygon([(x, y - s), (x + s, y + s * .8), (x - s, y + s * .8)], fill=colore, outline=(255, 255, 255))
        elif tipo == "colle":
            for k, c in ((3.2, (255, 255, 255)), (1.5, colore)):
                d.line([(x - s, y - s * .6), (x - s * .3, y), (x - s * .3, y + 0), (x - s, y + s * .6)], fill=c, width=round(k * SS)); d.line([(x + s, y - s * .6), (x + s * .3, y), (x + s, y + s * .6)], fill=c, width=round(k * SS))
        elif tipo == "rifugio":
            s *= 1.35
            d.polygon([(x - s, y), (x, y - s), (x + s, y), (x + s * .7, y), (x + s * .7, y + s), (x - s * .7, y + s), (x - s * .7, y)], fill=colore, outline=(255, 255, 255))

    def scritte(self, im):
        z, d = self.z, ImageDraw.Draw(im); k = {12: .8, 13: .85, 14: .92, 15: 1, 16: 1.12}[z]
        O = self.O
        for n, q, la, lo in O["rifugi"]:
            if z >= 13: self.scritta(d, la, lo, f"{n} {q}" if q else n, 13 * k, RIFUGIO, 600, "rifugio")
        for n, q, la, lo in sorted(O["cime"], key=lambda c: -(c[1] or 0)):
            self.scritta(d, la, lo, f"{n} {q}" if q else n, 12.5 * k, INCHIOSTRO, 600, "cima")
        for n, tipo, la, lo in sorted(O["paesi"], key=lambda p: p[1] != "village"):
            if tipo == "village" or z >= 14: self.scritta(d, la, lo, n, (14 if tipo == "village" else 11.5) * k, INCHIOSTRO, 600 if tipo == "village" else 400)
        if z >= 14:
            for n, q, la, lo in O["colli"]:
                self.scritta(d, la, lo, f"{n} {q}" if q else n, 11.5 * k, (60, 56, 50), 400, "colle")
            for n, la, lo in O["acque"]:
                self.scritta(d, la, lo, n, 11 * k, ACQUA)
            self.quote_curve(im, 10 * k)

    def quote_curve(self, im, corpo):
        f = carattere(600, round(corpo * SS)); passo = 260 * SS
        for q, P in self.quote:
            s = np.r_[0, np.cumsum(np.hypot(*np.diff(P, axis=0).T))]
            w = f.getlength(str(q)); a = passo * .35
            while a + w < s[-1]:
                x0, y0, x1, y1 = np.interp(a, s, P[:, 0]), np.interp(a, s, P[:, 1]), np.interp(a + w, s, P[:, 0]), np.interp(a + w, s, P[:, 1])
                corda = math.hypot(x1 - x0, y1 - y0); a += passo
                if corda < w * .93:
                    a -= passo * .8; continue
                ang = -math.degrees(math.atan2(y1 - y0, x1 - x0)); ang = ang - 180 if ang > 90 else ang + 180 if ang < -90 else ang
                t = Image.new("RGBA", (round(w + 8 * SS), round(corpo * 1.9 * SS)), CURVA + (0,))
                ImageDraw.Draw(t).text((t.width / 2, t.height / 2), str(q), font=f, fill=(84, 60, 38, 255), anchor="mm", stroke_width=round(1.4 * SS), stroke_fill=(255, 255, 255, 215))
                t = t.rotate(ang, expand=True, resample=Image.BICUBIC); cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
                if self.libero((cx - t.width / 2, cy - t.height / 2, cx + t.width / 2, cy + t.height / 2), 0):
                    im.paste(t, (round(cx - t.width / 2), round(cy - t.height / 2)), t)

    def disegna(self):
        im = self.fondo(); self.curve(im); self.vie(im); self.scritte(im)
        # fuori dal riquadro non c'è terreno misurato: grigio pieno, non una mappa incompleta
        R = tuple(int(v) for v in self.R)
        fuori = Image.new("RGB", im.size, (240, 239, 236)); fuori.paste(im.crop(R), R[:2]); im = fuori
        return im.resize((self.w // SS, self.h // SS), Image.LANCZOS)


def leggi_osm(cartella, r):
    """gli oggetti di OpenStreetMap attorno al riquadro, divisi per come si disegnano."""
    S, W, N, E = r[0] - .005, r[1] - .005, r[2] + .005, r[3] + .005
    box = shapely.box(W, S, E, N)

    def righe(tipo):
        filtro = (pc.field("bbox", "xmin") < E) & (pc.field("bbox", "xmax") > W) & (pc.field("bbox", "ymin") < N) & (pc.field("bbox", "ymax") > S)
        for x in pq.read_table(cartella / f"{tipo}.parquet", filters=filtro).to_pylist():
            if any(s["dataset"] == "OpenStreetMap" for s in x["sources"]):
                g = shapely.intersection(shapely.make_valid(shapely.from_wkb(x["geometry"])), box)
                if not g.is_empty:
                    p = g.representative_point()
                    yield x["class"], (x["names"] or {}).get("primary"), x.get("elevation"), g, x["subtype"], (p.y, p.x)

    O = {k: [] for k in ("bosco", "ghiaccio", "laghi", "torrenti", "vie", "funivie", "edifici", "rifugi", "cime", "colli", "paesi", "acque")}
    for c, n, q, g, _, p in righe("land"):
        if c in ("forest", "wood"): O["bosco"].append(g)
        elif c == "glacier":
            O["ghiaccio"].append(g)
            if n: O["acque"].append((n, *p))
        elif c == "peak" and n: O["cime"].append((n, q, *p))
        elif c == "saddle" and n: O["colli"].append((n, q, *p))
    visti = set()
    for c, n, _, g, _, p in righe("water"):
        O["laghi" if g.area > 0 else "torrenti"].append(g)
        if n and n not in visti:
            visti.add(n); O["acque"].append((n, *p))
    laghi = shapely.union_all(O["laghi"])
    O["torrenti"] = [shapely.difference(t, laghi) for t in O["torrenti"]]
    O["vie"] = [(c, g) for c, _, _, g, s, _ in righe("segment") if s == "road"]
    O["funivie"] = [g for _, _, _, g, s, _ in righe("infrastructure") if s == "aerialway" and "Line" in g.geom_type]
    for c, n, _, g, _, p in righe("building"):
        O["edifici"].append(g)
        if n and RIFUGI.search(n): O["rifugi"].append((n, None, *p))
    noti = [c for c in json.loads((cartella / "rifugi.json").read_text(encoding="utf-8")) if S < c[2] < N and W < c[3] < E]
    vicino = lambda a, b: math.hypot((a[2] - b[2]) * 111, (a[3] - b[3]) * 77) < 0.25   # km
    O["rifugi"] = noti + [a for a in O["rifugi"] if not any(vicino(a, b) for b in noti)]
    O["paesi"] = [(n, c, *p) for c, n, _, _, _, p in righe("division") if n and c in ("city", "town", "village", "hamlet")]
    return O


def togli_quote_sbagliate(O, T, r):
    """in OpenStreetMap e Camptocamp qualche quota è sbagliata: se dista più di 40 m dal terreno entro 50 m, resta solo il nome."""
    tolte = []
    for tipo in ("cime", "colli", "rifugi"):
        for k, (n, q, la, lo) in enumerate(O[tipo]):
            if q and r[0] < la < r[2] and r[1] < lo < r[3]:
                E, N = lv95(la, lo); i, j, m = int((N - T.N0) / T.G), int((E - T.E0) / T.G), round(50 / T.G)
                z = T.z[max(0, i - m):i + m + 1, max(0, j - m):j + m + 1]
                if q > z.max() + 40 or q < z.min() - 40:
                    O[tipo][k] = (n, None, la, lo); tolte.append(f"{n} {q} (terreno {z.max():.0f})")
    return tolte


def riquadro(punti):
    """sud, ovest, nord, est, con il margine."""
    lat, lon = [p[0] for p in punti], [p[1] for p in punti]
    dlat, dlon = MARGINE / 110570, MARGINE / (111320 * math.cos(math.radians(sum(lat) / len(lat))))
    return tuple(round(v, 6) for v in (min(lat) - dlat, min(lon) - dlon, max(lat) + dlat, max(lon) + dlon))


def gita(tif, osm, uscita, t, g):
    r = riquadro(t["pts"])
    T, O, indice, dati = Terreno(tif, r), leggi_osm(osm, r), {}, bytearray()
    tolte = togli_quote_sbagliate(O, T, r)
    for z in ZOOM:
        F = Foglio(r, z, T, O); im = F.disegna()
        for x in range(F.tx0, F.tx1 + 1):
            for y in range(F.ty0, F.ty1 + 1):
                a, b = (x - F.tx0) * 256, (y - F.ty0) * 256
                s = io.BytesIO(); im.crop((a, b, a + 256, b + 256)).save(s, "WEBP", quality=QUALITA, method=4)
                indice[f"{z}/{x}/{y}"] = [len(dati), s.tell()]; dati += s.getvalue()
    linea = {"rete swisstopo": "rete swisstopo", "ricostruita": "ricostruita, può scostarsi dall'itinerario abituale"}.get(g["linea_fonte"], "Camptocamp (CC BY-SA)")
    if g.get("uscita"):   # traccia di un'uscita Camptocamp: resta dell'autore
        linea = f"traccia GPS di {g['uscita']['autore']} su Camptocamp ({g['uscita']['licenza']})"
    elif g.get("traccia_di"):
        linea = f"traccia GPS dall'itinerario su {g['traccia_di']['fonte']}, tutti i diritti dei loro autori"
    elif g["linea_fonte"] == "traccia GPS":
        linea = "traccia GPS di chi cura il sito"
    testa = json.dumps({"gid": t["gid"], "nome": g["nome"], "variante": g["variante"], "limiti": r, "zoom": [ZOOM[0], ZOOM[-1]],
                        "traccia": t["pts"][::-1], "fine": T.fine, "fonti": T.fonti + FONTI + f" Traccia: {linea}.", "tessere": indice},
                       ensure_ascii=False, separators=(",", ":")).encode()
    (uscita / f"{t['gid']}.mappa").write_bytes(struct.pack("<I", len(testa)) + testa + dati)
    return t["gid"], (4 + len(testa) + len(dati)) / 1e6, "quote tolte: " + ", ".join(tolte) if tolte else ""


def gite(scelte):
    leggi = lambda n: json.loads((RADICE / "dati" / n).read_text(encoding="utf-8"))
    catalogo, escluse = {g["gid"]: g for g in leggi("catalogo.json")}, leggi("escluse.json")
    tratti = leggi("tratti.json")
    if (RADICE / "dati" / "gulliver").is_dir():   # gite con traccia Gulliver, in una cartella a parte
        catalogo |= {g["gid"]: g for g in leggi("gulliver/catalogo.json")}; tratti += leggi("gulliver/tratti.json")
    # una gita senza "pts" ha una traccia che non si può pubblicare: niente mappa, perché il riquadro e la linea la mostrerebbero
    return [(t, catalogo[t["gid"]]) for t in tratti
            if "pts" in t and t["gid"] in catalogo and (t["gid"] in scelte if scelte else t["gid"] not in escluse)]


def main():
    terreno, osm, uscita, scelte = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2]), pathlib.Path(sys.argv[3]), set(sys.argv[4:])
    uscita.mkdir(parents=True, exist_ok=True)
    with concurrent.futures.ProcessPoolExecutor(3, max_tasks_per_child=1) as ex:   # fino a 4 GB di memoria per gita
        attese = {ex.submit(gita, terreno / f"{t['gid']}.tif", osm, uscita, t, g): t["gid"] for t, g in gite(scelte)}
        falliti = 0
        for a in concurrent.futures.as_completed(attese):
            try:
                print("%s %.1f MB %s" % a.result(), flush=True)
            except Exception as e:
                falliti += 1; print("NON RIUSCITA", attese[a], repr(e), flush=True)
    pesi = {f.stem: f.stat().st_size for f in sorted(uscita.glob("*.mappa"))}
    (RADICE / "planner" / "offline" / "pesi.json").write_text(json.dumps(pesi, indent=0) + "\n", encoding="utf-8")
    sys.exit(falliti > 0)


if __name__ == "__main__":
    main()
