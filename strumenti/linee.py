"""Misura il terreno lungo una linea e cerca la linea meno ripida accanto a un itinerario. Si lancia a mano.

Uso: python3 strumenti/linee.py CARTELLA dolci [gid ...]     scrive dati/tratti_dolce.json (tutte le gite, o solo quelle indicate)
     python3 strumenti/linee.py CARTELLA gpx FILE.gpx GID    la salita del GPX diventa la linea della gita in dati/tratti.json
     python3 strumenti/linee.py CARTELLA verifica [gid ...]  rimisura le linee di dati/tratti.json e conta le differenze
     python3 strumenti/linee.py CARTELLA cresta              riscrive solo il campo "cresta" delle linee già misurate
     python3 strumenti/linee.py CARTELLA importa FILE.zip    riempie la cartella da una vecchia cache per gita (<gid>.npz, <gid>_bosco.npz)

CARTELLA tiene il terreno già scaricato, in riquadri di 1 km: rilanciando si scarica solo quello che manca.
Il terreno è una griglia a 10 m in coordinate svizzere LV95, presa dal servizio dei profili di swisstopo (modello COMB:
swissALTI3D in Svizzera, swissALTIRegio fuori). Il bosco è la classe "alberi" di ESA WorldCover 2021.

Per ogni punto della linea, uno ogni 20 m dalla cima al fondo, i campi sono quelli di dati/tratti.json:
  z     quota
  s     pendenza sulla linea
  sv    terza cella più ripida entro 20 m, non più bassa di 5 m: almeno 300 m² a quella pendenza, senza i fianchi sotto una cresta
  a     esposizione di quelle celle (0 = N, 1 = NE, ... 7 = NO)
  b     percento di bosco entro 20 m
  up    pendii di almeno 30° che scaricano sulla linea, per esposizione: celle da 30°, da 35°, da 40°, quota minima e massima,
        pendenza massima, celle nel bosco. Un pendio conta se la linea di massima pendenza arriva entro 30 m dalla linea in
        meno di 350 m, con un angolo di almeno 22°
  lato  pendii accanto, entro 70 m, per esposizione: terza cella più ripida (se di almeno 35°) e quota mediana delle celle da 30°
  cresta  una cifra per punto: 1 se la linea sta sul filo, cioè il terreno scende da tutte e due le parti (fino a 60 m di lato
        mai più di 2 m sopra la linea, e almeno 5 m sotto tra 30 e 50 m)
  reg   microregione del bollettino

La linea meno ripida ("dolce") è il cammino di costo minimo dalla cima al fondo dentro un corridoio di 100 m attorno
all'itinerario: ogni passo costa la sua lunghezza per un peso che cresce con sv da 25° in su. È il caso migliore, non una
traccia: non vede bosco, torrenti e salti di roccia. planner/voto.py la usa solo per decidere se una gita rossa dipende dalla linea.

Di un GPX si leggono solo le coordinate: orari, nomi e ogni altro dato restano fuori. Vale la parte dalla partenza al punto
più alto, sfoltita a 10 m per togliere il rumore del GPS e ricampionata ogni 20 m.

Servono numpy e, per il bosco, rasterio (senza rasterio le celle nuove contano come senza bosco).
"""
import heapq, io, json, math, pathlib, re, statistics, sys, time, urllib.parse, urllib.request, zipfile

import numpy as np

RADICE = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RADICE / "planner"))
import eaws

G = 10.0          # lato di una cella
PASSO = 20.0      # un punto della linea ogni 20 m
FASCIA = 220.0    # si misura fin qui dalla linea
VICINO = 20.0     # "sulla traccia"
SOTTO = 5.0       # le celle più basse di così rispetto al punto non contano: fianchi sotto una cresta
ARRIVO = 30.0     # un pendio scarica sulla linea se la sua linea di massima pendenza arriva entro questa distanza
CAMMINO_MAX = 350.0
ANGOLO_MIN = 22.0
LATO = 70.0       # pendii accanto
LATO_MIN = 35.0
CORRIDOIO = 100.0  # la linea meno ripida resta entro questa distanza dall'itinerario
RIQUADRO = 100    # celle per lato di un file della cartella (1 km)
VUOTA = -9999.0   # cella chiesta al servizio e rimasta senza quota
PROFILO = "https://api3.geo.admin.ch/rest/services/profile.json"
WORLDCOVER = "/vsicurl/https://esa-worldcover.s3.eu-central-1.amazonaws.com/v200/2021/map/ESA_WorldCover_10m_2021_v200_{}_Map.tif"
UA = {"User-Agent": "split-decision", "Content-Type": "application/x-www-form-urlencoded"}
# "pts" manca nelle gite la cui traccia non si può pubblicare: al suo posto "capi", cima e partenza come luoghi
CAMPI = ["gid", "n", "pts", "capi", "z", "s", "sv", "a", "b", "up", "reg", "lato", "cresta"]


# --- coordinate: formule approssimate di swisstopo, le stesse con cui sono scritti i punti di tratti.json ---

def wgs_lv95(lat, lon):
    phi = (lat * 3600 - 169028.66) / 10000; lam = (lon * 3600 - 26782.5) / 10000
    e = 2600072.37 + 211455.93 * lam - 10938.51 * lam * phi - 0.36 * lam * phi ** 2 - 44.54 * lam ** 3
    n = 1200147.07 + 308807.95 * phi + 3745.25 * lam ** 2 + 76.63 * phi ** 2 - 194.56 * lam ** 2 * phi + 119.79 * phi ** 3
    return e, n


def lv95_wgs(e, n):
    y = (e - 2600000) / 1e6; x = (n - 1200000) / 1e6
    lon = 2.6779094 + 4.728982 * y + 0.791484 * y * x + 0.1306 * y * x * x - 0.0436 * y ** 3
    lat = 16.9023892 + 3.238272 * x - 0.270978 * y * y - 0.002528 * x * x - 0.0447 * y * y * x - 0.0140 * x ** 3
    return lat * 100 / 36, lon * 100 / 36


def wgs_lv95_inversa(lat, lon):
    """il punto LV95 che lv95_wgs() riporta a (lat, lon): le due formule non sono una l'inversa esatta dell'altra
    (fino a 3 m in Valle d'Aosta), e i punti di tratti.json sono scritti con lv95_wgs()."""
    t = wgs_lv95(lat, lon); p = t
    for _ in range(4):
        q = wgs_lv95(*lv95_wgs(*p)); p = (p[0] + t[0] - q[0], p[1] + t[1] - q[1])
    return p


# --- terreno e bosco, tenuti in riquadri di 1 km ---

def profilo(punti):
    """quote swisstopo per una lista di punti LV95; None dove il servizio non ne ha."""
    out = []
    for k in range(0, len(punti), 4000):
        pezzo = punti[k:k + 4000]
        if len(pezzo) == 1:
            pezzo = pezzo + [(pezzo[0][0] + 1, pezzo[0][1])]
        geom = json.dumps({"type": "LineString", "coordinates": [[round(x, 1), round(y, 1)] for x, y in pezzo]}, separators=(",", ":"))
        corpo = urllib.parse.urlencode({"geom": geom, "sr": 2056, "nb_points": len(pezzo), "distinct_points": "true"}).encode()
        for i in range(5):
            try:
                d = json.load(urllib.request.urlopen(urllib.request.Request(PROFILO, data=corpo, headers=UA), timeout=120))
                break
            except Exception as e:
                if i == 4:
                    raise
                time.sleep(20 if "429" in str(e) else 3 * (i + 1))
        j = 0
        for x, y in pezzo:
            if not d:
                out.append(None)
                continue
            while j + 1 < len(d) and math.hypot(d[j + 1]["easting"] - x, d[j + 1]["northing"] - y) < math.hypot(d[j]["easting"] - x, d[j]["northing"] - y):
                j += 1
            out.append(d[j]["alts"].get("COMB") if math.hypot(d[j]["easting"] - x, d[j]["northing"] - y) < 3 else None)
        time.sleep(0.3)
    return out[:len(punti)]


class Terreno:
    def __init__(self, cartella):
        self.dir = pathlib.Path(cartella); self.dir.mkdir(parents=True, exist_ok=True)
        self.aperti = {}

    def riquadro(self, tipo, ti, tj):
        k = (tipo, ti, tj)
        if k not in self.aperti:
            f = self.dir / f"{tipo}_{ti}_{tj}.npy"
            self.aperti[k] = [np.load(f) if f.exists() else (np.full((RIQUADRO, RIQUADRO), np.nan, dtype=np.float32) if tipo == "q"
                                                           else np.full((RIQUADRO, RIQUADRO), 255, dtype=np.uint8)), False]
        return self.aperti[k]

    def salva(self):
        for (tipo, ti, tj), (a, cambiato) in self.aperti.items():
            if cambiato:
                np.save(self.dir / f"{tipo}_{ti}_{tj}.npy", a)
                self.aperti[(tipo, ti, tj)][1] = False

    def _giro(self, E0, N0, forma):
        """i riquadri che toccano la griglia: (riquadro, fetta nella griglia, fetta nel riquadro)."""
        ny, nx = forma; i0, j0 = int(round(E0 / G)), int(round(N0 / G))
        for tj in range(j0 // RIQUADRO, (j0 + ny - 1) // RIQUADRO + 1):
            for ti in range(i0 // RIQUADRO, (i0 + nx - 1) // RIQUADRO + 1):
                a0, a1 = max(j0, tj * RIQUADRO), min(j0 + ny, (tj + 1) * RIQUADRO)
                b0, b1 = max(i0, ti * RIQUADRO), min(i0 + nx, (ti + 1) * RIQUADRO)
                yield (ti, tj), (slice(a0 - j0, a1 - j0), slice(b0 - i0, b1 - i0)), (slice(a0 - tj * RIQUADRO, a1 - tj * RIQUADRO), slice(b0 - ti * RIQUADRO, b1 - ti * RIQUADRO))

    def leggi(self, tipo, E0, N0, forma):
        out = np.full(forma, np.nan, dtype=np.float32) if tipo == "q" else np.full(forma, 255, dtype=np.uint8)
        for t, g, r in self._giro(E0, N0, forma):
            out[g] = self.riquadro(tipo, *t)[0][r]
        return out

    def scrivi(self, tipo, E0, N0, valori, dove):
        """scrive nei riquadri le celle di 'valori' indicate da 'dove'."""
        for t, g, r in self._giro(E0, N0, valori.shape):
            if dove[g].any():
                q = self.riquadro(tipo, *t)
                q[0][r][dove[g]] = valori[g][dove[g]]; q[1] = True

    def quote(self, E0, N0, serve):
        """quote sulla griglia per le celle di 'serve'; scarica quelle che mancano. NaN dove non c'è il dato."""
        z = self.leggi("q", E0, N0, serve.shape)
        manca = serve & np.isnan(z)
        if manca.any():
            punti, dove = [], []
            for j in range(serve.shape[0]):   # avanti e indietro, così i punti consecutivi restano vicini
                col = np.nonzero(manca[j])[0]
                for i in (col[::-1] if j % 2 else col):
                    punti.append((E0 + i * G, N0 + j * G)); dove.append((j, i))
            for (j, i), v in zip(dove, profilo(punti)):
                z[j, i] = VUOTA if v is None else v
            self.scrivi("q", E0, N0, z, manca); self.salva()
        z = z.astype(float); z[z == VUOTA] = np.nan
        # celle isolate senza quota (righe dove il servizio non risponde): media delle due vicine
        ny, nx = z.shape
        for j, i in zip(*np.nonzero(serve & np.isnan(z))):
            for (a, b), (c, d) in (((j, i - 1), (j, i + 1)), ((j - 1, i), (j + 1, i))):
                if 0 <= a and c < ny and 0 <= b and d < nx and not np.isnan(z[a, b]) and not np.isnan(z[c, d]):
                    z[j, i] = (z[a, b] + z[c, d]) / 2
                    break
        z[~serve] = np.nan
        return z

    def bosco(self, E0, N0, serve):
        b = self.leggi("b", E0, N0, serve.shape)
        manca = serve & (b == 255)
        if manca.any():
            try:
                import rasterio
                from rasterio.windows import Window
            except ImportError:
                return b == 1
            jj, ii = np.nonzero(manca)
            lat, lon = lv95_wgs(E0 + ii * G, N0 + jj * G)
            for la, lo in {(int(a // 3) * 3, int(o // 3) * 3) for a, o in zip(lat, lon)}:
                m = (lat // 3 * 3 == la) & (lon // 3 * 3 == lo)
                with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR", CPL_VSIL_CURL_ALLOWED_EXTENSIONS=".tif"):
                    with rasterio.open(WORLDCOVER.format(f"N{la:02d}E{lo:03d}")) as ds:
                        T = ds.transform
                        col = np.floor((lon[m] - T.c) / T.a).astype(int); rig = np.floor((lat[m] - T.f) / T.e).astype(int)
                        r0, c0 = rig.min(), col.min()
                        a = ds.read(1, window=Window(c0, r0, col.max() + 1 - c0, rig.max() + 1 - r0))
                        b[jj[m], ii[m]] = a[rig - r0, col - c0] == 10
            self.scrivi("b", E0, N0, b, manca); self.salva()
        return b == 1


def importa(terreno, file_zip):
    """dalla cache per gita di una volta (<gid>.npz con z, E0, N0; <gid>_bosco.npz con b) ai riquadri."""
    Z = zipfile.ZipFile(file_zip); nomi = set(Z.namelist())
    for n in sorted(nomi):
        if not n.endswith(".npz") or n.endswith("_bosco.npz"):
            continue
        c = np.load(io.BytesIO(Z.read(n))); z = c["z"].astype(np.float32); E0, N0 = float(c["E0"]), float(c["N0"])
        terreno.scrivi("q", E0, N0, z, ~np.isnan(z))
        nb = n[:-4] + "_bosco.npz"
        if nb in nomi:
            b = np.load(io.BytesIO(Z.read(nb)))["b"].astype(np.uint8)
            terreno.scrivi("b", E0, N0, b, ~np.isnan(z))
        terreno.salva(); terreno.aperti.clear()
        print(n)


# --- misura ---

def distanze(pd, forma, E0, N0, raggio):
    """per ogni cella: distanza dal punto più vicino della linea e il suo indice."""
    ny, nx = forma; dist = np.full(forma, 1e9); vicino = np.full(forma, -1, dtype=np.int32)
    w = int((raggio + 2 * G) // G) + 1
    for k, (e, n) in enumerate(pd):
        ci, cj = int(round((e - E0) / G)), int(round((n - N0) / G))
        i0, i1, j0, j1 = max(0, ci - w), min(nx, ci + w + 1), max(0, cj - w), min(ny, cj + w + 1)
        if i0 >= i1 or j0 >= j1:
            continue
        d = np.hypot((E0 + np.arange(i0, i1) * G)[None, :] - e, (N0 + np.arange(j0, j1) * G)[:, None] - n)
        sub = dist[j0:j1, i0:i1]; m = d < sub
        sub[m] = d[m]; vicino[j0:j1, i0:i1][m] = k
    return dist, vicino


def griglia(terreno, pd):
    """terreno e bosco nella fascia attorno alla linea: z (NaN fuori), E0, N0, bosco."""
    E = [p[0] for p in pd]; N = [p[1] for p in pd]
    E0 = math.floor((min(E) - FASCIA - 2 * G) / G) * G; N0 = math.floor((min(N) - FASCIA - 2 * G) / G) * G
    forma = (int((max(N) + FASCIA + 2 * G - N0) // G) + 2, int((max(E) + FASCIA + 2 * G - E0) // G) + 2)
    serve = distanze(pd, forma, E0, N0, FASCIA)[0] <= FASCIA + G
    return terreno.quote(E0, N0, serve), E0, N0, terreno.bosco(E0, N0, serve)


def horn(z):
    """pendenza ed esposizione (gradi) con il metodo di Horn."""
    s = np.full(z.shape, np.nan); a = np.full(z.shape, np.nan)
    e = z[:-2, 2:] + 2 * z[1:-1, 2:] + z[2:, 2:]; w = z[:-2, :-2] + 2 * z[1:-1, :-2] + z[2:, :-2]
    n = z[2:, :-2] + 2 * z[2:, 1:-1] + z[2:, 2:]; so = z[:-2, :-2] + 2 * z[:-2, 1:-1] + z[:-2, 2:]
    dx = (e - w) / (8 * G); dy = (n - so) / (8 * G)
    s[1:-1, 1:-1] = np.degrees(np.arctan(np.hypot(dx, dy))); a[1:-1, 1:-1] = np.degrees(np.arctan2(-dx, -dy)) % 360
    s[np.isnan(z)] = np.nan
    return s, a


settore = lambda a: int(((a + 22.5) % 360) // 45)


def scarichi(z, dist, vicino):
    """per ogni cella: il punto della linea su cui scarica seguendo la massima pendenza (-1 se nessuno) e la lunghezza del cammino."""
    ny, nx = z.shape; arriva = np.full((ny, nx), -1, dtype=np.int32); lungo = np.zeros((ny, nx)); ok = ~np.isnan(z)
    ordine = np.argsort(np.where(ok, z, np.inf), axis=None)
    intorno = [(-1, -1), (-1, 0), (-1, 1), (0, -1), (0, 1), (1, -1), (1, 0), (1, 1)]
    for piatto in ordine[:int(ok.sum())]:
        j, i = divmod(int(piatto), nx)
        if dist[j, i] <= ARRIVO:
            arriva[j, i] = vicino[j, i]
            continue
        meglio, bj, bi, bd = 0.0, -1, -1, 0.0
        for dj, di in intorno:
            jj, ii = j + dj, i + di
            if 0 <= jj < ny and 0 <= ii < nx and ok[jj, ii]:
                dd = G * (1.41421356 if dj and di else 1.0); g = (z[j, i] - z[jj, ii]) / dd
                if g > meglio:
                    meglio, bj, bi, bd = g, jj, ii, dd
        if bj >= 0 and arriva[bj, bi] >= 0 and lungo[bj, bi] + bd <= CAMMINO_MAX:
            arriva[j, i] = arriva[bj, bi]; lungo[j, i] = lungo[bj, bi] + bd
    return arriva, lungo


def bilineare(arr, E0, N0, e, n):
    fx, fy = (e - E0) / G, (n - N0) / G; i, j = int(math.floor(fx)), int(math.floor(fy)); tx, ty = fx - i, fy - j
    if not (0 <= j < arr.shape[0] - 1 and 0 <= i < arr.shape[1] - 1):
        return float("nan")
    v = [arr[j, i], arr[j, i + 1], arr[j + 1, i], arr[j + 1, i + 1]]; pesi = [(1 - tx) * (1 - ty), tx * (1 - ty), (1 - tx) * ty, tx * ty]
    ok = [(a, b) for a, b in zip(v, pesi) if not np.isnan(a)]
    return sum(a * b for a, b in ok) / sum(b for _, b in ok) if ok else float("nan")


def attorno(pd, k, raggio, forma, E0, N0):
    """le celle (j, i, distanza) entro 'raggio' dal punto k."""
    e, n = pd[k]; ci, cj = int(round((e - E0) / G)), int(round((n - N0) / G)); w = int(raggio // G) + 1
    for j in range(max(0, cj - w), min(forma[0], cj + w + 1)):
        for i in range(max(0, ci - w), min(forma[1], ci + w + 1)):
            d = math.hypot(E0 + i * G - e, N0 + j * G - n)
            if d <= raggio:
                yield j, i, d


def cresta(pd, zd, z, E0, N0):
    """una cifra per punto: 1 se il terreno scende da tutte e due le parti della linea (vedi in alto)."""
    n, out = len(pd), []
    for k in range(n):
        (e0, n0), (e1, n1) = pd[max(0, k - 3)], pd[min(n - 1, k + 3)]; d = math.hypot(e1 - e0, n1 - n0)
        if not d:
            out.append("0")
            continue
        ux, uy = (n0 - n1) / d, (e1 - e0) / d
        lati = [[bilineare(z, E0, N0, pd[k][0] + v * m * ux, pd[k][1] + v * m * uy) - zd[k] for m in (20, 30, 40, 50, 60)] for v in (1, -1)]
        out.append("1" if all(max(q) <= 2 and min(q[1:4]) <= -5 for q in lati) else "0")   # con un NaN i confronti sono falsi
    return "".join(out)


def misura(pd, zd, z, E0, N0, bosco):
    """pd: punti LV95 dalla cima al fondo, uno ogni 20 m; zd: le loro quote. Ritorna i campi di tratti.json, senza gid."""
    s, a = horn(z); dist, vicino = distanze(pd, z.shape, E0, N0, FASCIA); arriva, lungo = scarichi(z, dist, vicino); n = len(pd)
    S = [bilineare(s, E0, N0, e, nn) for e, nn in pd]
    sv, av, B, lato = [0.0] * n, [None] * n, [None] * n, []
    for k in range(n):
        celle = sorted(((float(s[j, i]), float(a[j, i]), j, i) for j, i, _ in attorno(pd, k, VICINO, z.shape, E0, N0)
                        if not np.isnan(s[j, i]) and z[j, i] >= zd[k] - SOTTO), reverse=True)
        if celle:
            tre = celle[:3]; sv[k] = tre[-1][0]
            av[k] = math.degrees(math.atan2(sum(math.sin(math.radians(c[1])) for c in tre), sum(math.cos(math.radians(c[1])) for c in tre))) % 360
            B[k] = round(100 * sum(1 for c in celle if bosco[c[2], c[3]]) / len(celle))
        else:
            sv[k] = S[k] if not math.isnan(S[k]) else 0.0; av[k] = bilineare(a, E0, N0, *pd[k])
        per = {}
        for j, i, _ in attorno(pd, k, LATO, z.shape, E0, N0):
            if not np.isnan(s[j, i]) and s[j, i] >= 30:
                per.setdefault(settore(a[j, i]), []).append((float(s[j, i]), float(z[j, i])))
        riga = []
        for sc, c in sorted(per.items()):
            c.sort(reverse=True)
            if len(c) >= 3 and round(c[2][0]) >= LATO_MIN:
                riga.append([sc, round(c[2][0]), round(statistics.median(x[1] for x in c))])
        lato.append(riga)
    up = [dict() for _ in range(n)]
    for j, i in zip(*np.nonzero((s >= 30) & (arriva >= 0) & (dist > VICINO))):
        k = int(arriva[j, i]); zz = float(z[j, i]); ss = float(s[j, i])
        if zz < zd[k] + 5 or (zz - zd[k]) / max(lungo[j, i], G) < math.tan(math.radians(ANGOLO_MIN)):
            continue
        u = up[k].setdefault(settore(a[j, i]), [0, 0, 0, zz, zz, ss, 0])
        u[0] += 1; u[1] += ss >= 35; u[2] += ss >= 40; u[3] = min(u[3], zz); u[4] = max(u[4], zz); u[5] = max(u[5], ss); u[6] += bool(bosco[j, i])
    pts = [[round(c, 5) for c in lv95_wgs(*p)] for p in pd]
    reg, ultima = [], None
    for p in pts:
        ultima = eaws.microregione(*p) or ultima; reg.append(ultima)
    reg = [r or next(x for x in reg if x) for r in reg]
    return {"n": n, "pts": pts, "z": [round(v) for v in zd], "s": [None if math.isnan(v) else round(v) for v in S], "sv": [round(v) for v in sv],
            "a": [None if v is None or math.isnan(v) else settore(v) for v in av], "b": B,
            "up": [[[sc, u[0], int(u[1]), int(u[2]), round(u[3]), round(u[4]), round(u[5]), int(u[6])] for sc, u in sorted(d.items())] for d in up],
            "reg": reg, "lato": lato, "cresta": cresta(pd, zd, z, E0, N0)}


# --- linee ---

def ricampiona(xy, passo=PASSO):
    out = [xy[0]]; resto = passo
    for (x0, y0), (x1, y1) in zip(xy, xy[1:]):
        d = math.hypot(x1 - x0, y1 - y0); pos = 0.0
        while d - pos >= resto:
            pos += resto; t = pos / d
            out.append((x0 + (x1 - x0) * t, y0 + (y1 - y0) * t)); resto = passo
        resto -= d - pos
    return out


def sv_griglia(z, s):
    """per ogni cella la stessa misura di 'sv': terza pendenza più alta tra le celle entro 20 m non più basse di 5 m."""
    ny, nx = z.shape; strati = []
    for dj in range(-2, 3):
        for di in range(-2, 3):
            if math.hypot(dj, di) * G > VICINO:
                continue
            zs = np.full((ny, nx), np.nan); ss = np.full((ny, nx), np.nan)
            j0, j1 = max(0, -dj), min(ny, ny - dj); i0, i1 = max(0, -di), min(nx, nx - di)
            zs[j0:j1, i0:i1] = z[j0 + dj:j1 + dj, i0 + di:i1 + di]; ss[j0:j1, i0:i1] = s[j0 + dj:j1 + dj, i0 + di:i1 + di]
            strati.append(np.where((zs >= z - SOTTO) & ~np.isnan(ss), ss, -1.0))
    strati = np.stack(strati); ordinati = np.sort(strati, axis=0)[::-1]; quante = (strati >= 0).sum(axis=0)
    out = np.where(quante >= 3, ordinati[2], np.where(quante == 2, ordinati[1], np.where(quante == 1, ordinati[0], np.nan)))
    out[np.isnan(z)] = np.nan
    return out


def linea_dolce(z, E0, N0, pd):
    """la linea meno ripida dalla cima al fondo entro CORRIDOIO dalla linea pd: punti ogni 20 m e quote, o None se non c'è un cammino."""
    s, _ = horn(z); SV = sv_griglia(z, s)
    peso = np.where(np.isnan(SV), 1e4, 1 + np.where(SV < 25, 0, ((SV - 25) / 5.0) ** 2 * 2))
    ok = (distanze(pd, z.shape, E0, N0, FASCIA)[0] <= CORRIDOIO) & ~np.isnan(z)
    cella = lambda p: (int(round((p[1] - N0) / G)), int(round((p[0] - E0) / G)))
    A, B = cella(pd[0]), cella(pd[-1]); ok[A] = ok[B] = True
    costo = {A: 0.0}; prima = {}; coda = [(0.0, A)]
    while coda:
        c0, u = heapq.heappop(coda)
        if u == B:
            break
        if c0 > costo.get(u, 1e18):
            continue
        for dj, di in ((-1, -1), (-1, 0), (-1, 1), (0, -1), (0, 1), (1, -1), (1, 0), (1, 1)):
            v = (u[0] + dj, u[1] + di)
            if not (0 <= v[0] < z.shape[0] and 0 <= v[1] < z.shape[1]) or not ok[v]:
                continue
            c = c0 + G * (1.4142 if dj and di else 1.0) * peso[v]
            if c < costo.get(v, 1e18):
                costo[v] = c; prima[v] = u; heapq.heappush(coda, (c, v))
    if B not in prima and A != B:
        return None
    celle = [B]
    while celle[-1] != A:
        celle.append(prima[celle[-1]])
    xy = [(E0 + i * G, N0 + j * G) for j, i in reversed(celle)]
    liscia = []   # media mobile su 5 nodi, estremi fermi: toglie i gradini della griglia
    for k in range(len(xy)):
        m = min(k, len(xy) - 1 - k, 2); pezzo = xy[k - m:k + m + 1]
        liscia.append((sum(p[0] for p in pezzo) / len(pezzo), sum(p[1] for p in pezzo) / len(pezzo)))
    rs = ricampiona(liscia); zd = [bilineare(z, E0, N0, e, n) for e, n in rs]
    return None if any(v != v for v in zd) else (rs, zd)


def linea_gpx(file):
    """la salita di un GPX, dalla cima al fondo: punti LV95 ogni 20 m e quote del modello del terreno. Solo le coordinate."""
    testo = pathlib.Path(file).read_text(encoding="utf-8")
    p = [(*wgs_lv95(float(m.group(1)), float(m.group(2))), float(m.group(3) or "nan"))
         for m in re.finditer(r'<trkpt lat="([-\d.]+)" lon="([-\d.]+)">\s*(?:<ele>([-\d.]+)</ele>)?', testo)]
    alto = max(range(len(p)), key=lambda i: p[i][2])
    rado = [p[alto][:2]]
    for e, n, _ in p[alto - 1::-1]:   # dal punto più alto verso la partenza
        if math.hypot(e - rado[-1][0], n - rado[-1][1]) >= 10:
            rado.append((e, n))
    rs = ricampiona(rado); zd = profilo(rs)
    if any(v is None for v in zd):
        raise SystemExit("mancano quote del terreno lungo la traccia")
    return rs, zd


# --- file dei dati ---

def leggi_tratti(nome):
    f = RADICE / "dati" / nome
    return json.loads(f.read_text(encoding="utf-8")) if f.exists() else []


def scrivi_tratti(nome, tratti):
    riga = lambda t: json.dumps({k: t[k] for k in CAMPI if k in t}, ensure_ascii=False, separators=(",", ":"))
    (RADICE / "dati" / nome).write_text("[\n" + ",\n".join(riga(t) for t in tratti) + "\n]\n", encoding="utf-8")


def linea_di(t):
    """la linea di una gita di tratti.json in LV95, con le sue quote."""
    return [wgs_lv95_inversa(*p) for p in t["pts"]], [float(v) for v in t["z"]]


def main():
    if len(sys.argv) < 3 or sys.argv[2] not in ("dolci", "gpx", "verifica", "cresta", "importa"):
        raise SystemExit(__doc__)
    terreno, cosa, resto = Terreno(sys.argv[1]), sys.argv[2], sys.argv[3:]
    if cosa == "importa":
        return importa(terreno, resto[0])
    if cosa == "cresta":
        for nome in ("tratti.json", "gulliver/tratti.json"):
            righe = leggi_tratti(nome)
            for t in righe:
                if "pts" in t:
                    pd, zd = linea_di(t); t["cresta"] = cresta(pd, zd, *griglia(terreno, pd)[:3])
            if righe:
                scrivi_tratti(nome, righe)
        return
    tratti = leggi_tratti("tratti.json")
    if cosa == "gpx":
        file, gid = resto
        k = next(i for i, t in enumerate(tratti) if t["gid"] == gid)
        pd, zd = linea_gpx(file)
        tratti[k] = {"gid": gid, **misura(pd, zd, *griglia(terreno, pd))}
        scrivi_tratti("tratti.json", tratti)
        # una traccia vera non ha la linea meno ripida
        scrivi_tratti("tratti_dolce.json", [t for t in leggi_tratti("tratti_dolce.json") if t["gid"] != gid])
        return print(gid, "da", tratti[k]["z"][0], "a", tratti[k]["z"][-1], "m,", tratti[k]["n"], "punti")
    catalogo = {g["gid"]: g for g in json.loads((RADICE / "dati" / "catalogo.json").read_text(encoding="utf-8"))}
    scelti = [t for t in tratti if (not resto or t["gid"] in resto) and "pts" in t]   # senza la linea non c'è niente da rifare
    if cosa == "verifica":
        for t in scelti:
            pd, zd = linea_di(t); m = misura(pd, zd, *griglia(terreno, pd))
            print(t["gid"], {k: sum(1 for a, b in zip(m[k], t[k]) if a != b) for k in ("sv", "a", "b", "up", "lato")}, "punti diversi su", t["n"])
        return
    dolci = {t["gid"]: t for t in leggi_tratti("tratti_dolce.json")}
    for t in scelti:
        if catalogo[t["gid"]].get("linea_fonte") == "traccia GPS":
            dolci.pop(t["gid"], None)
            continue
        pd, _ = linea_di(t); z, E0, N0, _ = griglia(terreno, pd)
        r = linea_dolce(z, E0, N0, pd)
        if not r:
            print(t["gid"], "nessun cammino nel corridoio"); dolci.pop(t["gid"], None)
            continue
        dolci[t["gid"]] = {"gid": t["gid"], **misura(*r, *griglia(terreno, r[0]))}
        del dolci[t["gid"]]["cresta"]   # la regola della cresta vale solo per l'itinerario: due sconti insieme sarebbero troppi
        print(t["gid"], dolci[t["gid"]]["n"], "punti")
    scrivi_tratti("tratti_dolce.json", [dolci[t["gid"]] for t in tratti if t["gid"] in dolci])


if __name__ == "__main__":
    main()
