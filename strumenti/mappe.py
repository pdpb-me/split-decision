"""Disegna le immagini di fondo delle mappe del sito. Si lancia a mano quando cambia il catalogo, non nel ricalcolo quotidiano.

Uso: python3 strumenti/mappe.py CARTELLA_DTM [gid ...]
     python3 strumenti/mappe.py --miniature        rifà solo zona.webp
CARTELLA_DTM: le griglie <gid>.npz a 10 m (LV95) usate per misurare le gite (swissALTI3D in Svizzera, TINITALY in Italia).
Scrive in planner/mappe/:
  rilievo.webp    tutta la zona, per la mappa con tutte le gite; sfuma verso i bordi
  fondo.webp      lo stesso rilievo, meno fitto e più largo: riempie lo schermo attorno a rilievo.webp
  zona.webp       la carta semplice delle miniature nell'elenco e nelle preferite: fondovalle verdi, laghi, confine; niente pendenze
  <gid>.webp      rilievo, curve di livello ogni 100 m e classi di pendenza nella fascia misurata attorno alla traccia
  mappe.json      limiti geografici di ogni immagine [sud, ovest, nord, est]
Il rilievo fuori dalla fascia viene dalle Terrain Tiles su AWS (terrarium). Le immagini sono in proiezione Web Mercator, come le vuole Leaflet.
Servono numpy, scipy e Pillow.
"""
import concurrent.futures, io, json, math, pathlib, sys, urllib.request

import numpy as np
from PIL import Image, ImageDraw
from scipy import ndimage

RADICE = pathlib.Path(__file__).resolve().parent.parent
USCITA = RADICE / "planner" / "mappe"
CACHE = pathlib.Path("/tmp/terrarium")
ZONA = (45.35, 6.85, 47.0, 10.5)   # sud, ovest, nord, est
FONDO = (43.2, 5.6, 49.0, 11.8)   # alto e stretto quanto serve a un telefono
MINIATURE = (45.1, 6.5, 47.15, 10.9)
ATLANTE = [(0, (190, 210, 170)), (400, (196, 214, 176)), (900, (212, 224, 194)), (1500, (230, 232, 214)), (2100, (243, 241, 233)), (2700, (251, 250, 248)), (3400, (255, 255, 255))]
Z_ZONA, Z_FONDO, Z_GITA = 10, 8, 14
MARGINE = 600                      # metri attorno alla traccia
CLASSI = [(30, (255, 221, 64)), (35, (247, 148, 40)), (40, (222, 60, 60)), (45, (140, 70, 160))]   # come le carte svizzere: 30, 35, 40, 45 gradi


def tessera(z, x, y):
    f = CACHE / f"{z}_{x}_{y}.png"
    if not f.exists():
        url = f"https://s3.amazonaws.com/elevation-tiles-prod/terrarium/{z}/{x}/{y}.png"
        f.write_bytes(urllib.request.urlopen(url, timeout=60).read())
    a = np.asarray(Image.open(f).convert("RGB")).astype(np.float32)
    return a[..., 0] * 256 + a[..., 1] + a[..., 2] / 256 - 32768


def pixel(lat, lon, z):
    n = 256 * 2 ** z
    return (lon + 180) / 360 * n, (1 - np.arcsinh(np.tan(np.radians(lat))) / math.pi) / 2 * n


def gradi(x, y, z):
    n = 256 * 2 ** z
    return np.degrees(np.arctan(np.sinh(math.pi * (1 - 2 * y / n)))), x / n * 360 - 180


def quote(sud, ovest, nord, est, z):
    """quote delle terrain tiles e limiti geografici esatti del ritaglio."""
    x0, y0 = pixel(nord, ovest, z); x1, y1 = pixel(sud, est, z)
    x0, y0, x1, y1 = int(x0), int(y0), math.ceil(x1), math.ceil(y1)
    X, Y = range(x0 // 256, (x1 - 1) // 256 + 1), range(y0 // 256, (y1 - 1) // 256 + 1)
    T = [(x, y) for y in Y for x in X]
    a = np.zeros((len(Y) * 256, len(X) * 256), np.float32)
    with concurrent.futures.ThreadPoolExecutor(12) as ex:
        for (x, y), t in zip(T, ex.map(lambda p: tessera(z, *p), T)):
            j, i = (y - Y[0]) * 256, (x - X[0]) * 256
            a[j:j + 256, i:i + 256] = t
    oy, ox = y0 - Y[0] * 256, x0 - X[0] * 256
    n, o = gradi(x0, y0, z); s, e = gradi(x1, y1, z)
    return a[oy:oy + y1 - y0, ox:ox + x1 - x0], (x0, y0), [round(float(v), 6) for v in (s, o, n, e)]


def rilievo(a, passo, esagera):
    """ombre con luce da nord-ovest, su fondo quasi bianco."""
    gy, gx = np.gradient(a * esagera, passo)
    L = (-math.sin(math.pi / 4) ** 2, math.sin(math.pi / 4) ** 2, math.sin(math.pi / 4))
    luce = np.clip((-gx * L[0] + gy * L[1] + L[2]) / np.sqrt(gx * gx + gy * gy + 1), 0, 1)
    ombra = 0.62 + 0.38 * np.clip(luce / 0.75, 0, 1.15)
    alto = np.clip(a / 3500, 0, 1)[..., None]
    return (np.array([232, 231, 226]) * (1 - alto) + 255 * alto) * ombra[..., None]


def salva(rgb, nome, qualita):
    Image.fromarray(rgb.clip(0, 255).astype(np.uint8)).save(USCITA / nome, quality=qualita, method=6)


def confine(im, x0, y0, z):
    """confine tra Svizzera e Italia: bordo delle microregioni svizzere che tocca quelle italiane."""
    def maschera(prefissi):
        m = Image.new("1", im.size); d = ImageDraw.Draw(m)
        for f in (RADICE / "dati" / "eaws").glob("*.geojson"):
            if not f.name.startswith(prefissi):
                continue
            for x in json.loads(f.read_text(encoding="utf-8"))["features"]:
                g = x["geometry"]
                if x["properties"].get("end_date"):
                    continue
                for p in g["coordinates"] if g["type"] == "MultiPolygon" else [g["coordinates"]]:
                    q = np.array(p[0], float); px, py = pixel(q[:, 1], q[:, 0], z)
                    d.polygon(list(zip((px - x0).tolist(), (py - y0).tolist())), fill=1)
        return np.asarray(m)
    ch, it = maschera("CH"), maschera("IT")
    return ndimage.binary_dilation(ch, iterations=3) & ndimage.binary_dilation(it, iterations=3) & ~ndimage.binary_erosion(ch, iterations=1)


def panoramica(zona, z, nome, esagera, lago, sfuma):
    a, (x0, y0), limiti = quote(*zona, z)
    rgb = rilievo(a, 40075017 * math.cos(math.radians(46.2)) / (256 * 2 ** z), esagera)
    # laghi: macchie perfettamente piatte e grandi
    piatto = ndimage.maximum_filter(a, 3) - ndimage.minimum_filter(a, 3) < 0.05
    macchie, n = ndimage.label(piatto)
    grandi = np.nonzero(ndimage.sum(piatto, macchie, range(1, n + 1)) > lago)[0] + 1
    laghi = ndimage.binary_dilation(np.isin(macchie, grandi), iterations=1)
    rgb[laghi] = (205, 219, 226)
    rgb[ndimage.binary_opening(a < -3, iterations=2)] = (205, 219, 226)   # mare
    linea = confine(Image.new("1", a.shape[::-1]), x0, y0, z)
    rgb[linea] = rgb[linea] * 0.45 + np.array([120, 116, 110]) * 0.55
    if sfuma:   # trasparenza verso i bordi, per non far vedere lo stacco con il fondo
        ny, nx = a.shape
        bordo = np.minimum(np.minimum.outer(np.arange(ny), np.arange(nx)), np.minimum.outer(np.arange(ny)[::-1], np.arange(nx)[::-1]))
        rgb = np.dstack([rgb, 255 * np.clip(bordo / sfuma, 0, 1)])
    salva(rgb, nome, 62)
    return limiti


def miniature():
    """carta da leggere a 96 pixel: rilievo ammorbidito, colori per quota come in un atlante, laghi e confine più marcati."""
    a, (x0, y0), limiti = quote(*MINIATURE, Z_ZONA)
    piatto = ndimage.maximum_filter(a, 3) - ndimage.minimum_filter(a, 3) < 0.05
    macchie, n = ndimage.label(piatto)
    laghi = ndimage.binary_dilation(np.isin(macchie, np.nonzero(ndimage.sum(piatto, macchie, range(1, n + 1)) > 60)[0] + 1))
    a = ndimage.gaussian_filter(a, 3.2)
    gy, gx = np.gradient(a * 1.7, 40075017 * math.cos(math.radians(46.2)) / (256 * 2 ** Z_ZONA))
    luce = np.clip((gx * 0.5 + gy * 0.5 + 0.707) / np.sqrt(gx * gx + gy * gy + 1), 0, 1)
    rgb = np.stack([np.interp(a, [q for q, _ in ATLANTE], [c[k] for _, c in ATLANTE]) for k in range(3)], -1)
    rgb *= (0.76 + 0.24 * np.clip(luce / 0.72, 0, 1.15))[..., None]
    rgb[laghi] = (150, 192, 220)
    linea = ndimage.binary_dilation(confine(Image.new("1", a.shape[::-1]), x0, y0, Z_ZONA))
    rgb[linea] = rgb[linea] * 0.5 + np.array([110, 104, 98]) * 0.5
    im = Image.fromarray(rgb.clip(0, 255).astype(np.uint8))
    im.resize((im.width // 2, im.height // 2), Image.LANCZOS).save(USCITA / "zona.webp", quality=60, method=6)
    return limiti


def lv95(lat, lon):
    """formule approssimate di swisstopo, errore attorno al metro in Svizzera."""
    p, l = (lat * 3600 - 169028.66) / 1e4, (lon * 3600 - 26782.5) / 1e4
    e = 2600072.37 + 211455.93 * l - 10938.51 * l * p - 0.36 * l * p ** 2 - 44.54 * l ** 3
    n = 1200147.07 + 308807.95 * p + 3745.25 * l ** 2 + 76.63 * p ** 2 - 194.56 * l ** 2 * p + 119.79 * p ** 3
    return e, n


def gita(t, dtm):
    P = np.array(t["pts"])
    dlat = MARGINE / 110570; dlon = MARGINE / (111320 * math.cos(math.radians(P[:, 0].mean())))
    a, (x0, y0), limiti = quote(P[:, 0].min() - dlat, P[:, 1].min() - dlon, P[:, 0].max() + dlat, P[:, 1].max() + dlon, Z_GITA)
    passo = 40075017 * math.cos(math.radians(P[:, 0].mean())) / (256 * 2 ** Z_GITA)
    a = ndimage.zoom(ndimage.gaussian_filter(a, 1.2), 2, order=1, grid_mode=True, mode="nearest"); passo /= 2   # doppia risoluzione, per linee nitide
    ny, nx = a.shape
    lat, lon = gradi(x0 + (np.arange(nx)[None, :] + 0.5) / 2, y0 + (np.arange(ny)[:, None] + 0.5) / 2, Z_GITA)
    E, N = lv95(np.broadcast_to(lat, a.shape), np.broadcast_to(lon, a.shape))
    c = np.load(dtm / f"{t['gid']}.npz"); z, G = c["z"].astype(float), float(c["G"])
    i, j = (E - float(c["E0"])) / G, (N - float(c["N0"])) / G
    # pendenza (Horn) sulla griglia misurata, poi portata sull'immagine
    h = lambda k: ndimage.convolve(z, np.array(k) / (8 * G), mode="constant", cval=np.nan)
    pend = np.degrees(np.arctan(np.hypot(h([[-1, 0, 1], [-2, 0, 2], [-1, 0, 1]]), h([[-1, -2, -1], [0, 0, 0], [1, 2, 1]]))))
    pend = ndimage.map_coordinates(np.where(np.isnan(pend), -1, pend), [j, i], order=0, cval=-1)
    rgb = rilievo(a, passo, 1.2)
    ombra = np.clip(rgb.mean(axis=2, keepdims=True) / 235, 0.7, 1.05)
    for (soglia, colore), fine in zip(CLASSI, [s for s, _ in CLASSI[1:]] + [91]):
        m = (pend >= soglia) & (pend < fine)
        rgb[m] = np.array(colore) * ombra[m] * 0.8 + rgb[m] * 0.2
    liv = np.floor(a / 100)
    curve = (liv != np.roll(liv, 1, 0)) | (liv != np.roll(liv, 1, 1)); curve[0] = curve[:, 0] = False
    rgb[curve] = rgb[curve] * 0.6 + np.array([125, 95, 65]) * 0.4
    salva(rgb, f"{t['gid']}.webp", 58)
    return limiti


def main():
    if sys.argv[1] == "--miniature":
        CACHE.mkdir(exist_ok=True); indice = USCITA / "mappe.json"
        indice.write_text(json.dumps(json.loads(indice.read_text()) | {"zona": miniature()}, separators=(",", ":")), encoding="utf-8"); return
    dtm, scelte = pathlib.Path(sys.argv[1]), set(sys.argv[2:])
    CACHE.mkdir(exist_ok=True); USCITA.mkdir(exist_ok=True)
    indice = USCITA / "mappe.json"
    M = json.loads(indice.read_text()) if indice.exists() and scelte else {}
    if not scelte:
        M["rilievo"] = panoramica(ZONA, Z_ZONA, "rilievo.webp", 1.6, 150, 70)
        M["fondo"] = panoramica(FONDO, Z_FONDO, "fondo.webp", 3.2, 12, 0)
        M["zona"] = miniature()
    tratti = json.loads((RADICE / "dati" / "tratti.json").read_text(encoding="utf-8"))
    if (RADICE / "dati" / "gulliver").is_dir():   # gite con traccia Gulliver, in una cartella a parte
        tratti += json.loads((RADICE / "dati" / "gulliver" / "tratti.json").read_text(encoding="utf-8"))
    for t in tratti:
        if "pts" not in t:   # traccia non pubblicata: l'immagine con la fascia misurata la rivelerebbe
            continue
        if not scelte or t["gid"] in scelte:
            M[t["gid"]] = gita(t, dtm)
    indice.write_text(json.dumps(M, separators=(",", ":")), encoding="utf-8")


if __name__ == "__main__":
    main()
