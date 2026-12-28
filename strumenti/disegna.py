"""Disegna la linea di una gita che non ha una traccia libera: dal terreno e dai sentieri di OpenStreetMap. Si lancia a mano.

Uso: python3 strumenti/disegna.py CARTELLA OSM GID LAT,LON LAT,LON [LAT,LON ...]
     i punti vanno dalla partenza alla meta; quelli in mezzo sono passaggi obbligati (un colle, un rifugio).
     Scrive la linea in dati/tratti.json (la gita deve essere già in dati/catalogo.json).

CARTELLA è la stessa cache del terreno di strumenti/linee.py. OSM è una cartella con segment.parquet, l'estratto di
OpenStreetMap di Overture Maps che scarica strumenti/scarica_dati_mappe.py (serve pyarrow).

La linea è il cammino di costo minimo sulla griglia del terreno a 10 m, in una fascia larga attorno ai punti dati.
Ogni passo costa la sua lunghezza per un peso:
  - cresce con la pendenza attorno (la stessa misura "sv" del voto) da 25° in su, e molto da 40°;
  - cala su strade, piste forestali e sentieri di OpenStreetMap, soprattutto nel bosco, dove d'inverno si sale da lì;
  - cresce nel bosco fuori da strade e sentieri;
  - cresce se il passo sale più ripido di 16° (una traccia di salita fa le inversioni) o se perde quota.
È una stima: dice dove passerebbe una traccia prudente, non dove passa la gente. Non vede salti di roccia sotto i 10 m,
torrenti, recinzioni, né la neve. Per questo nel catalogo queste gite hanno linea_fonte "stimata", e la pagina lo dice.
"""
import heapq, math, pathlib, sys

import numpy as np

import linee
from linee import G

MARGINE = 500.0      # la fascia attorno al segmento tra due punti: almeno questo, o un terzo della distanza
SALITA_MAX = math.tan(math.radians(16))
PESI = {"track": 0.45, "path": 0.5, "footway": 0.5, "bridleway": 0.5, "unclassified": 0.45, "service": 0.45, "residential": 0.45,
        "tertiary": 0.45, "secondary": 0.45, "primary": 0.45, "living_street": 0.45, "pedestrian": 0.5, "unknown": 0.5}


def segmenti(cartella_osm, S, O, N, E):
    """strade e sentieri del riquadro: liste di (lat, lon)."""
    import pyarrow.compute as pc, pyarrow.parquet as pq
    from shapely import wkb
    t = pq.read_table(pathlib.Path(cartella_osm) / "segment.parquet", columns=["bbox", "geometry", "subtype", "class"])
    b = t["bbox"].combine_chunks()
    m = pc.and_(pc.and_(pc.less(pc.struct_field(b, "xmin"), E), pc.greater(pc.struct_field(b, "xmax"), O)),
                pc.and_(pc.less(pc.struct_field(b, "ymin"), N), pc.greater(pc.struct_field(b, "ymax"), S)))
    t = t.filter(m)
    out = []
    for g, st, cl in zip(t["geometry"].to_pylist(), t["subtype"].to_pylist(), t["class"].to_pylist()):
        if st != "road" or cl not in PESI:
            continue
        geo = wkb.loads(g)
        for ln in (geo.geoms if geo.geom_type.startswith("Multi") else [geo]):
            out.append((PESI[cl], [(y, x) for x, y in ln.coords]))
    return out


def griglia_larga(terreno, punti):
    """terreno e bosco in una fascia larga attorno alla spezzata dei punti (LV95)."""
    E = [p[0] for p in punti]; N = [p[1] for p in punti]
    lung = sum(math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(punti, punti[1:]))
    marg = max(MARGINE, lung / 3)
    E0 = math.floor((min(E) - marg) / G) * G; N0 = math.floor((min(N) - marg) / G) * G
    forma = (int((max(N) + marg - N0) // G) + 2, int((max(E) + marg - E0) // G) + 2)
    # fascia: celle entro marg dalla spezzata
    serve = np.zeros(forma, bool)
    yy, xx = np.mgrid[0:forma[0], 0:forma[1]]; X = E0 + xx * G; Y = N0 + yy * G
    for a, b in zip(punti, punti[1:]):
        vx, vy = b[0] - a[0], b[1] - a[1]; L2 = vx * vx + vy * vy or 1.0
        t = np.clip(((X - a[0]) * vx + (Y - a[1]) * vy) / L2, 0, 1)
        serve |= np.hypot(X - a[0] - t * vx, Y - a[1] - t * vy) <= marg
    return terreno.quote(E0, N0, serve), E0, N0, terreno.bosco(E0, N0, serve)


def pesi_via(forma, E0, N0, segm):
    """per cella il peso della strada o del sentiero che ci passa (1 dove non ce ne sono)."""
    via = np.ones(forma)
    for peso, ln in segm:
        xy = [linee.wgs_lv95(la, lo) for la, lo in ln]
        for (x0, y0), (x1, y1) in zip(xy, xy[1:]):
            n = max(1, int(math.hypot(x1 - x0, y1 - y0) // (G / 2)))
            for k in range(n + 1):
                i = int(round((x0 + (x1 - x0) * k / n - E0) / G)); j = int(round((y0 + (y1 - y0) * k / n - N0) / G))
                if 0 <= j < forma[0] and 0 <= i < forma[1]:
                    via[j, i] = min(via[j, i], peso)
    return via


def cammino(z, peso, A, B):
    """cammino di costo minimo dalla cella A (alta) alla cella B (bassa): elenco di celle, o None."""
    ny, nx = z.shape; costo = {A: 0.0}; prima = {}; coda = [(0.0, A)]
    intorno = [(-1, -1), (-1, 0), (-1, 1), (0, -1), (0, 1), (1, -1), (1, 0), (1, 1)]
    while coda:
        c0, u = heapq.heappop(coda)
        if u == B:
            break
        if c0 > costo.get(u, 1e18):
            continue
        zu = z[u]
        for dj, di in intorno:
            v = (u[0] + dj, u[1] + di)
            if not (0 <= v[0] < ny and 0 <= v[1] < nx) or np.isnan(z[v]):
                continue
            d = G * (1.4142 if dj and di else 1.0); cala = (zu - z[v]) / d   # > 0: da u a v si scende, cioè in salita si sale
            f = 1.0
            if cala > SALITA_MAX:
                f += 8 * ((cala - SALITA_MAX) / SALITA_MAX) ** 2
            c = c0 + d * peso[v] * f + (15 * (z[v] - zu) if cala < -0.02 else 0.0)
            if c < costo.get(v, 1e18):
                costo[v] = c; prima[v] = u; heapq.heappush(coda, (c, v))
    if B not in prima and A != B:
        return None
    celle = [B]
    while celle[-1] != A:
        celle.append(prima[celle[-1]])
    return celle[::-1]


def disegna(terreno, cartella_osm, punti_wgs):
    """punti_wgs: dalla partenza alla meta. Ritorna (punti LV95 ogni 20 m dalla meta alla partenza, quote) o None."""
    P = [linee.wgs_lv95(*p) for p in punti_wgs][::-1]   # dalla meta alla partenza, come le linee di tratti.json
    z, E0, N0, bosco = griglia_larga(terreno, P)
    la = [p[0] for p in punti_wgs]; lo = [p[1] for p in punti_wgs]
    segm = segmenti(cartella_osm, min(la) - 0.02, min(lo) - 0.03, max(la) + 0.02, max(lo) + 0.03)
    via = pesi_via(z.shape, E0, N0, segm)
    s, _ = linee.horn(z); SV = linee.sv_griglia(z, s)
    ripido = np.where(np.isnan(SV), 1e4, 1 + np.where(SV < 25, 0, ((SV - 25) / 5.0) ** 2 * 2) + np.where(SV >= 40, 60, 0))
    # nel bosco strade e sentieri contano di più, e fuori da quelli si passa male
    peso = ripido * np.where(via < 1, np.where(bosco, via * 0.7, via), np.where(bosco, 2.5, 1.0))
    cella = lambda p: (int(round((p[1] - N0) / G)), int(round((p[0] - E0) / G)))
    celle = []
    for a, b in zip(P, P[1:]):
        pezzo = cammino(z, peso, cella(a), cella(b))
        if not pezzo:
            return None
        celle += pezzo if not celle else pezzo[1:]
    xy = [(E0 + i * G, N0 + j * G) for j, i in celle]
    liscia = []
    for k in range(len(xy)):
        m = min(k, len(xy) - 1 - k, 2); pezzo = xy[k - m:k + m + 1]
        liscia.append((sum(p[0] for p in pezzo) / len(pezzo), sum(p[1] for p in pezzo) / len(pezzo)))
    rs = linee.ricampiona(liscia); zd = [linee.bilineare(z, E0, N0, e, n) for e, n in rs]
    return None if any(v != v for v in zd) else (rs, zd)


def main():
    if len(sys.argv) < 6:
        raise SystemExit(__doc__)
    terreno, osm, gid = linee.Terreno(sys.argv[1]), sys.argv[2], sys.argv[3]
    punti = [tuple(float(v) for v in a.split(",")) for a in sys.argv[4:]]
    r = disegna(terreno, osm, punti)
    if not r:
        raise SystemExit("nessun cammino tra i punti dati")
    tratti = linee.leggi_tratti("tratti.json")
    nuovo = {"gid": gid, **linee.misura(*r, *linee.griglia(terreno, r[0]))}
    k = next((i for i, t in enumerate(tratti) if t["gid"] == gid), None)
    if k is None:
        tratti.append(nuovo)
    else:
        tratti[k] = nuovo
    linee.scrivi_tratti("tratti.json", tratti)
    print(gid, "da", nuovo["z"][0], "a", nuovo["z"][-1], "m,", nuovo["n"], "punti")


if __name__ == "__main__":
    main()
