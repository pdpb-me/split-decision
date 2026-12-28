"""Prepara il terreno a 5 m attorno a ogni gita, per strumenti/mappe_offline.py. Si lancia a mano.

Uso: python3 strumenti/scarica_terreno.py CARTELLA [gid ...]
Scrive CARTELLA/<gid>.tif (LV95, 5 m) e tiene i file scaricati in CARTELLA/grezzi: rilanciandolo scarica solo quello che manca.
La base è swissALTIRegio a 10 m (Svizzera, Italia, Francia). Sopra, dove ci sono, i dati più fini:
swissALTI3D a 2 m, Piemonte a 5 m (laser 2009-2011), Valle d'Aosta a 2 m (laser 2005/2008).
Lombardia: il server regionale non rispondeva.
Servono numpy, scipy, rasterio e il comando unzip.
"""
import concurrent.futures, json, math, pathlib, re, shutil, subprocess, sys, threading, time, urllib.request

import numpy as np, rasterio
from rasterio.enums import Resampling
from rasterio.transform import from_origin
from rasterio.warp import reproject, transform_bounds
from rasterio.windows import from_bounds
from scipy import ndimage

import mappe_offline as mo

PASSO = 5
# Parametri scritti per esteso: con i soli codici EPSG la conversione da ED50 cambia formula a sud di 45,82° N, dove finisce
# l'area d'uso di LV95, e la Valle d'Aosta finisce 30 m fuori posto.
LV95 = "+proj=somerc +lat_0=46.9524055555556 +lon_0=7.43958333333333 +k_0=1 +x_0=2600000 +y_0=1200000 +ellps=bessel +towgs84=674.374,15.056,405.346,0,0,0,0 +units=m +no_defs"
CRS = {"EPSG:23032": "+proj=utm +zone=32 +ellps=intl +towgs84=-87,-98,-121,0,0,0,0 +units=m +no_defs",
       "EPSG:32632": "+proj=utm +zone=32 +ellps=WGS84 +towgs84=0,0,0,0,0,0,0 +units=m +no_defs"}
RACCORDO = 50   # metri per passare da una fonte all'altra senza gradino
# le quote piemontesi stanno circa 2 m sopra quelle svizzere, misurato dove le due fonti si sovrappongono: senza toglierli il confine sarebbe un pendio finto
SCARTO = {"Piemonte": 2.0}
REGIO = "/vsicurl/https://data.geo.admin.ch/ch.swisstopo.swissaltiregio/swissaltiregio/swissaltiregio_2056_5728.tif"
STAC = "https://data.geo.admin.ch/api/stac/v0.9/collections/ch.swisstopo.swissalti3d/items?limit=100&bbox="
PIEMONTE = ("https://geomap.reteunitaria.piemonte.it/ws/taims/rp-01/taimsdtmwcs/wcs_ice_2009_2011_dtm?service=WCS&version=1.0.0"
            "&request=GetCoverage&coverage=DTM&crs=EPSG:32632&resx=5&resy=5&format=GEOTIFF_16&bbox=")
VALLE_DAOSTA = "https://geoprodotti.regione.vda.it/download/DTM0508_002/DTM0508_002_UNICO.zip"
PIEMONTE_LIMITI = (290748, 4861375, 536649, 5165171)


def leggi(url, tentativi=4):
    for i in range(tentativi):
        try:
            with urllib.request.urlopen(url, timeout=60) as r:
                return r.read()
        except Exception:
            if i == tentativi - 1:
                raise
            time.sleep(2 ** i)


def salva(percorso, dati):
    # nome diverso per ogni processo parallelo: due gite vicine scaricano lo stesso foglio
    p = percorso.with_suffix(f".{threading.get_ident()}"); p.write_bytes(dati); p.rename(percorso)


def limiti(punti):
    """ovest, sud, est, nord in LV95, multipli di 10 m, con un po' di terreno in più per i bordi."""
    r = mo.riquadro(punti)
    E, N = mo.lv95(np.array([r[0], r[0], r[2], r[2]]), np.array([r[1], r[3], r[1], r[3]]))
    giu, su = lambda v: math.floor((v - 200) / 10) * 10, lambda v: math.ceil((v + 200) / 10) * 10
    return giu(E.min()), giu(N.min()), su(E.max()), su(N.max())


def base(gid, B, grezzi):
    f = grezzi / "regio" / f"{gid}.tif"
    if not f.exists():
        with rasterio.open(REGIO) as s:
            w = from_bounds(B[0] - 50, B[1] - 50, B[2] + 50, B[3] + 50, s.transform).round_offsets().round_lengths()
            z = s.read(1, window=w).astype(np.float32)
            if (s.nodata is not None and (z == s.nodata).any()) or z.min() < -10:
                raise ValueError("base incompleta")
            parte = f.with_suffix(".parte")
            with rasterio.open(parte, "w", driver="GTiff", width=z.shape[1], height=z.shape[0], count=1, dtype="float32", crs="EPSG:2056",
                               transform=s.window_transform(w), compress="deflate") as d:
                d.write(z, 1)
            parte.rename(f)
    return f


def svizzera(B, grezzi):
    """i fogli da 1 km a 2 m che toccano il riquadro, l'edizione più recente di ciascuno."""
    url, fogli = STAC + ",".join(f"{v:.6f}" for v in transform_bounds("EPSG:2056", "EPSG:4326", *B)), {}
    while url:
        d = json.loads(leggi(url))
        for x in d["features"]:
            anno, foglio = re.fullmatch(r"swissalti3d_(\d+)_(\d+-\d+)", x["id"]).groups()
            e, n = (int(v) * 1000 for v in foglio.split("-"))
            if e < B[2] and e + 1000 > B[0] and n < B[3] and n + 1000 > B[1] and anno > fogli.get(foglio, ("",))[0]:
                fogli[foglio] = anno, next(a["href"] for a in x["assets"].values() if a["href"].endswith("_2_2056_5728.tif"))
        url = next((l["href"] for l in d["links"] if l["rel"] == "next"), None)
    trovati = []
    for anno, href in fogli.values():
        f = grezzi / "svizzera" / href.rsplit("/", 1)[1]
        if not f.exists():
            salva(f, leggi(href))
        trovati.append(f)
    return trovati


def piemonte(gid, B, grezzi):
    b = transform_bounds("EPSG:2056", "EPSG:32632", *B)
    b = [math.floor(b[0] / 5) * 5 - 20, math.floor(b[1] / 5) * 5 - 20, math.ceil(b[2] / 5) * 5 + 20, math.ceil(b[3] / 5) * 5 + 20]
    L = PIEMONTE_LIMITI
    b = [max(b[0], L[0]), max(b[1], L[1]), min(b[2], L[2]), min(b[3], L[3])]
    if b[0] >= b[2] or b[1] >= b[3]:
        return []
    # il servizio dà al massimo 2048 punti per lato: un riquadro più alto o più largo si chiede a pezzi
    lato, file = 2000 * 5, []
    for i, x in enumerate(range(b[0], b[2], lato)):
        for j, y in enumerate(range(b[1], b[3], lato)):
            f = grezzi / "piemonte" / (f"{gid}.tif" if i == j == 0 else f"{gid}_{i}_{j}.tif")
            if not f.exists():
                dati = leggi(PIEMONTE + ",".join(map(str, (x, y, min(x + lato, b[2]), min(y + lato, b[3])))))
                if dati[:2] not in (b"II", b"MM"):
                    raise ValueError("Piemonte: risposta non valida " + repr(dati[:200]))
                salva(f, dati)
            file.append(f)
    return file


def valle_daosta(B, grezzi):
    f = grezzi / "vda" / "dtm0508.tif"
    b = transform_bounds("EPSG:2056", "EPSG:23032", *B)
    with rasterio.open(f) as s:
        L = s.bounds
    return [f] if b[0] < L[2] and b[2] > L[0] and b[1] < L[3] and b[3] > L[1] else []


def prepara_valle_daosta(grezzi):
    """scarica una volta sola tutta la regione (2,6 GB) e la converte in GeoTIFF: una decina di minuti."""
    f, zip_ = grezzi / "vda" / "dtm0508.tif", grezzi / "vda" / "unico.zip"
    if f.exists():
        return
    if not zip_.exists():
        # il server rifiuta gli scaricamenti a pezzi
        with urllib.request.urlopen(VALLE_DAOSTA, timeout=60) as r, open(zip_.with_suffix(".parte"), "wb") as d:
            shutil.copyfileobj(r, d, 1 << 20)
        zip_.with_suffix(".parte").rename(zip_)
    # deflate64: zipfile non lo legge, unzip sì
    with subprocess.Popen(["unzip", "-p", str(zip_), "DTM0508_002_UNICO.ASC"], stdout=subprocess.PIPE, bufsize=1 << 22) as p:
        testa = dict(p.stdout.readline().decode().lower().replace(",", ".").split() for _ in range(6))
        nc, nr, c = int(testa["ncols"]), int(testa["nrows"]), float(testa["cellsize"])
        parte = f.with_suffix(".parte")
        with rasterio.open(parte, "w", driver="GTiff", width=nc, height=nr, count=1, dtype="float32", crs="EPSG:23032", nodata=float(testa["nodata_value"]),
                           transform=from_origin(float(testa["xllcorner"]), float(testa["yllcorner"]) + nr * c, c, c),
                           tiled=True, compress="deflate", predictor=3, zlevel=1, bigtiff="yes") as d:
            for r in range(0, nr, 256):
                righe = [np.fromstring(p.stdout.readline().replace(b",", b"."), dtype=np.float32, sep=" ") for _ in range(min(256, nr - r))]
                d.write(np.stack(righe), 1, window=((r, r + len(righe)), (0, nc)))
    parte.rename(f)


def su_griglia(file, B, nodata=None):
    """porta i file sulla griglia della gita; NaN dove non c'è dato."""
    h, w = (B[3] - B[1]) // PASSO, (B[2] - B[0]) // PASSO
    T, z = from_origin(B[0], B[3], PASSO, PASSO), np.full((h, w), np.nan, np.float32)
    for f in file:
        with rasterio.open(f) as s:
            passo, nd, epsg = s.transform.a, s.nodata if nodata is None else nodata, f"EPSG:{s.crs.to_epsg()}"
            da, a = (epsg, epsg) if epsg == "EPSG:2056" else (CRS[epsg], LV95)
            q = np.full((h, w), np.nan, np.float32)
            reproject(rasterio.band(s, 1), q, src_crs=da, src_nodata=nd, dst_transform=T, dst_crs=a, dst_nodata=np.nan,
                      resampling=Resampling.cubic if passo > PASSO else Resampling.average if passo < PASSO else Resampling.bilinear)
        z = np.where(np.isnan(z), q, z)
    return z


def gita(gid, punti, uscita):
    grezzi, B = uscita / "grezzi", limiti(punti)
    z = su_griglia([base(gid, B, grezzi)], B)
    if np.isnan(z).any():
        raise ValueError("base incompleta")
    quote, fine = {}, np.zeros(z.shape, bool)
    for nome, file in (("Valle d'Aosta", valle_daosta(B, grezzi)), ("Piemonte", piemonte(gid, B, grezzi)), ("swissALTI3D", svizzera(B, grezzi))):
        if not file:
            continue
        q = su_griglia(file, B) - SCARTO.get(nome, 0); ok = np.isfinite(q) & (q > 0)
        if not ok.any():
            continue
        diff = (q - z)[ok]
        # uno scarto grande contro la base è un errore del dato fine (nuvole, buchi), non terreno
        ok &= np.abs(np.where(ok, q - z, 0)) < 60
        peso = np.clip(ndimage.distance_transform_edt(np.pad(ok, 1, mode="edge"))[1:-1, 1:-1] * PASSO / RACCORDO, 0, 1) if not ok.all() else 1.0
        z = np.where(ok, z + (np.where(ok, q, 0) - z) * peso, z).astype(np.float32)
        fine |= ok
        quote[nome] = {"quota": round(float(ok.mean()), 3), "scarto_mediano": round(float(np.median(diff)), 2), "scarto_95": round(float(np.percentile(np.abs(diff), 95)), 1)}
    with rasterio.open(uscita / f"{gid}.tif", "w", driver="GTiff", width=z.shape[1], height=z.shape[0], count=1, dtype="float32", crs="EPSG:2056",
                       transform=from_origin(B[0], B[3], PASSO, PASSO), compress="deflate", predictor=3) as d:
        d.write(z, 1); d.update_tags(fonti=json.dumps(quote, ensure_ascii=False), fine=f"{fine.mean():.3f}")
    return gid, quote


def main():
    uscita, scelte = pathlib.Path(sys.argv[1]), set(sys.argv[2:])
    for d in ("regio", "svizzera", "piemonte", "vda"):
        (uscita / "grezzi" / d).mkdir(parents=True, exist_ok=True)
    prepara_valle_daosta(uscita / "grezzi")
    falliti = 0
    with concurrent.futures.ThreadPoolExecutor(6) as ex:
        attese = {ex.submit(gita, t["gid"], t["pts"], uscita): t["gid"] for t, _ in mo.gite(scelte)}
        for a in concurrent.futures.as_completed(attese):
            try:
                print(*a.result(), flush=True)
            except Exception as e:
                falliti += 1; print("NON RIUSCITA", attese[a], repr(e), flush=True)
    sys.exit(falliti > 0)


if __name__ == "__main__":
    main()
