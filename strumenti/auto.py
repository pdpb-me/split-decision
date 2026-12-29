"""Tempi d'auto d'inverno tra le partenze delle gite, e da Milano, per il Piano B: scrive dati/auto.json.

Uso: python3 strumenti/auto.py CARTELLA [VERSIONE]
CARTELLA tiene l'estratto delle strade (OpenStreetMap da Overture Maps su AWS, circa 350 MB): se manca lo scarica.
Si lancia a mano quando cambia il catalogo, in circa due minuti. Servono numpy, scipy e pyarrow. Se c'è HTTPS_PROXY lo usa.

- Le strade chiuse a gennaio sono fuori: OpenStreetMap ne ha i mesi di chiusura (Gran San Bernardo, Spluga, Gottardo,
  San Bernardino, Novena, Furka, San Marco...). CHIUSI aggiunge quelle che non li hanno. I trafori restano aperti.
- I treni navetta (Furka, Oberalp, Lötschberg, Vereina) non ci sono.
- La velocità è il limite, ridotto secondo il tipo di strada e nelle curve: vedi VEL e ACC. Traffico, neve sulla strada e
  chiusure del giorno non ci sono. Controllo: sulle partenze di cui il catalogo ha il tempo da Milano calcolato con OSRM
  la stampa finale dice quanto si scosta.

Il file: "partenze" sono i gruppi di gite che partono dallo stesso posto, con i minuti da Milano; "gite" dice il gruppo di
ogni gita (null se nessuna strada aperta d'inverno arriva entro SENZA_STRADA_KM); "vicine" ha per ogni gruppo quelli entro
MAX_MIN, dal più vicino: [gruppo, minuti d'auto, minuti di strada in comune venendo da Milano, dove si divide, 1 se si
passa dal traforo del Gran San Bernardo].
"""
import json, math, os, pathlib, sys, time

import numpy as np

RADICE = pathlib.Path(__file__).resolve().parent.parent
VERSIONE = "2026-12-16.0"
SUD, OVEST, NORD, EST = 44.95, 6.60, 47.15, 10.70
MILANO = (45.4642, 9.1900)
# tipo di strada: km/h senza limite segnato, quota del limite che si tiene davvero
VEL = {"motorway": (120, .85), "trunk": (90, .82), "primary": (70, .8), "secondary": (60, .78), "tertiary": (50, .76),
       "unclassified": (40, .7), "residential": (30, .7), "living_street": (15, .7), "service": (20, .7)}
ACC = 2.5            # m/s2 di lato in curva: a 20 m di raggio sono 25 km/h
PASSO = 20           # m: lunghezza delle corde su cui si misura la curva
NODO_S = 3           # secondi persi a ogni incrocio fuori da autostrade e superstrade
VICINO_KM = 2        # attorno alle partenze contano anche le strade di servizio
MAX_MIN = 75         # oltre non si scrive; la pagina propone fino a 60, e fino a 75 solo se entro 60 non c'è niente
LUOGO_KM = 4, 1.5    # il nome del bivio è quello di una città entro 4 km, se no di un paese entro 1,5 km, se no manca
STESSA_MIN = 3       # partenze più vicine di così sono lo stesso posto
SENZA_STRADA_KM = 2
TRAFORO = (45.86, 7.16, 45.90, 7.19)   # galleria del Gran San Bernardo: riquadro S O N E
# strade chiuse d'inverno senza mesi in OpenStreetMap: nome, riquadro S O N E
CHIUSI = [("Via Alpsu", 46.62, 8.60, 46.68, 8.73)]   # Oberalp, tra Andermatt e Tschamut (alpen-paesse.ch): si passa in treno


def scarica(f, versione):
    import pyarrow.compute as pc, pyarrow.dataset as ds, pyarrow.fs as fs, pyarrow.parquet as pq
    proxy = os.environ.get("HTTPS_PROXY")
    s3 = fs.S3FileSystem(anonymous=True, region="us-west-2", **({"proxy_options": proxy} if proxy else {}))
    d = ds.dataset(f"overturemaps-us-west-2/release/{versione}/theme=transportation/type=segment/", filesystem=s3, format="parquet")
    c = pc.field
    box = (c("bbox", "xmin") < EST) & (c("bbox", "xmax") > OVEST) & (c("bbox", "ymin") < NORD) & (c("bbox", "ymax") > SUD)
    pq.write_table(d.to_table(columns=["bbox", "geometry", "class", "connectors", "access_restrictions", "speed_limits", "names"],
                              filter=box & (c("subtype") == "road") & c("class").isin(list(VEL))), f)


MESI = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()


def a_gennaio(durante):
    """la regola vale a gennaio? Senza mesi vale sempre se non ha orari; con soli orari o giorni non conta."""
    if not durante:
        return True
    p = durante.replace(";", " ").split()[0]
    t = [x[:3] for x in p.split("-")]
    if t[0] not in MESI:
        return False
    a, b = MESI.index(t[0]), MESI.index(t[-1]) if t[-1] in MESI else MESI.index(t[0])
    return a == 0 or a > b


def permessi(regole, a, b):
    """(avanti, indietro) per un'auto diretta lì, nel tratto a-b del segmento. Vale l'ultima regola che riguarda il caso."""
    m, su, giu = (a + b) / 2, True, True
    for r in regole or ():
        w = r["when"] or {}
        if w.get("mode") and not {"motor_vehicle", "vehicle", "car"} & set(w["mode"]):
            continue
        if w.get("vehicle") or w.get("recognized") or not a_gennaio(w.get("during")):
            continue
        si = r["access_type"] != "denied"
        if w.get("using") and not (si and {"at_destination", "as_customer"} & set(w["using"])):
            continue
        if r["between"] and not r["between"][0] <= m <= r["between"][1]:
            continue
        if w.get("heading") != "backward":
            su = si
        if w.get("heading") != "forward":
            giu = si
    return su, giu


def linea(wkb):
    n = int.from_bytes(wkb[5:9], "little")
    return np.frombuffer(wkb, "<f8", 2 * n, 9).reshape(n, 2)


def rete(f, partenze):
    import pyarrow as pa_, pyarrow.compute as pc, pyarrow.parquet as pq
    t = pq.read_table(f)
    t = t.filter(pc.is_in(t["class"], pa_.array(list(VEL))))
    b = t["bbox"].combine_chunks()
    x0, x1, y0, y1 = (b.field(k).to_numpy(zero_copy_only=False) for k in ("xmin", "xmax", "ymin", "ymax"))
    vicino = np.zeros(len(x0), bool)
    for la, lo in partenze:
        dy, dx = VICINO_KM / 111.2, VICINO_KM / 77
        vicino |= (x0 < lo + dx) & (x1 > lo - dx) & (y0 < la + dy) & (y1 > la - dy)
    tieni = vicino | ~pc.is_in(t["class"], pa_.array(["service"])).to_numpy(zero_copy_only=False)
    t, vicino = t.filter(pa_.array(tieni)), vicino[tieni]
    nodi, coord, archi = {}, [], []

    def nodo(chiave, p):
        i = nodi.get(chiave)
        if i is None:
            i = nodi[chiave] = len(coord)
            coord.append((p[1], p[0]))
        return i

    k = -1
    for lotto in t.to_batches(max_chunksize=50000):
        C = {n: lotto.column(n).to_pylist() for n in ("geometry", "class", "connectors", "access_restrictions", "speed_limits", "names")}
        for geo, cl, con, acc, lim, nomi in zip(*C.values()):
            k += 1
            P = linea(geo)
            d = np.diff(P, axis=0) * (111200 * math.cos(math.radians(P[0, 1])), 111200)
            L = np.hypot(d[:, 0], d[:, 1])
            cum = np.concatenate(([0], np.cumsum(L)))
            tot = cum[-1]
            if tot <= 0:
                continue
            chiuso = any(n == ((nomi or {}).get("primary")) and s < P[0, 1] < N and o < P[0, 0] < E for n, s, o, N, E in CHIUSI)
            if chiuso:
                continue
            # curva: raggio dal cambio di direzione tra le corde di PASSO m prima e dopo ogni pezzo, così i vertici fitti non contano
            meta = (cum[:-1] + cum[1:]) / 2
            q = np.concatenate([meta - PASSO, meta, meta + PASSO]).clip(0, tot)
            ex, ey = np.interp(q, cum, np.concatenate(([0], np.cumsum(d[:, 0])))), np.interp(q, cum, np.concatenate(([0], np.cumsum(d[:, 1]))))
            ex, ey = ex.reshape(3, -1), ey.reshape(3, -1)
            dev = np.arctan2(ey[2] - ey[1], ex[2] - ex[1]) - np.arctan2(ey[1] - ey[0], ex[1] - ex[0])
            dev = np.abs((dev + np.pi) % (2 * np.pi) - np.pi)
            dev[(meta < PASSO / 2) | (meta > tot - PASSO / 2)] = 0
            tetto = np.sqrt(ACC * np.maximum(PASSO / np.maximum(dev, 1e-3), 8)) * 3.6
            base, quota = VEL[cl]
            v = np.full(len(L), base * quota)
            meta /= tot
            for s in lim or ():
                if s["max_speed"] and not (s["when"] or {}).get("vehicle") and not (s["when"] or {}).get("during"):
                    a, z = s["between"] or (0, 1)
                    v[(meta >= a) & (meta <= z)] = s["max_speed"]["value"] * quota
            sec = L / (np.minimum(v, tetto) / 3.6)
            csec = np.concatenate(([0], np.cumsum(sec)))
            tagli = {round(c["at"], 9): c["connector_id"] for c in con or ()}
            if vicino[k]:   # vicino alle partenze ogni punto della strada è un nodo, per agganciarsi bene
                for i, x in enumerate(cum / tot):
                    if not any(abs(x - y) < 1e-6 for y in tagli):
                        tagli[float(x)] = (k, i)
            T = sorted(tagli)
            for a, z in zip(T, T[1:]):
                su, giu = permessi(acc, a, z)
                if not (su or giu):
                    continue
                pa, pz = (np.array([np.interp(x * tot, cum, P[:, j]) for j in (0, 1)]) for x in (a, z))
                i, j = nodo(tagli[a], pa), nodo(tagli[z], pz)
                s = np.interp(z * tot, cum, csec) - np.interp(a * tot, cum, csec)
                lento = cl not in ("motorway", "trunk")
                if su: archi.append((i, j, s, lento))
                if giu: archi.append((j, i, s, lento))
    A = np.array(archi)
    # incrocio: un nodo da cui si va verso almeno tre altri nodi (accessi privati e strade agricole non ci sono)
    U = np.unique(np.sort(A[:, :2], axis=1), axis=0).astype(int)
    grado = np.bincount(U.ravel(), minlength=len(coord))
    A[:, 2] += NODO_S * ((grado[A[:, 1].astype(int)] >= 3) & (A[:, 3] > 0))
    return np.array(coord), A   # da, a, secondi, 1 se strada normale


def scarica_luoghi(f, versione):
    import pyarrow.compute as pc, pyarrow.dataset as ds, pyarrow.fs as fs, pyarrow.parquet as pq
    proxy = os.environ.get("HTTPS_PROXY")
    s3 = fs.S3FileSystem(anonymous=True, region="us-west-2", **({"proxy_options": proxy} if proxy else {}))
    d = ds.dataset(f"overturemaps-us-west-2/release/{versione}/theme=divisions/type=division/", filesystem=s3, format="parquet")
    c = pc.field
    box = (c("bbox", "xmin") < EST) & (c("bbox", "xmax") > OVEST) & (c("bbox", "ymin") < NORD) & (c("bbox", "ymax") > SUD)
    pq.write_table(d.to_table(columns=["geometry", "names", "subtype", "class"], filter=box & (c("subtype") == "locality") & c("class").isin(["city", "town", "village"])), f)


def main():
    from scipy.sparse import csr_matrix
    from scipy.sparse.csgraph import connected_components, dijkstra
    import pyarrow.parquet as pq
    cart, versione = pathlib.Path(sys.argv[1]), (sys.argv[2:] or [VERSIONE])[0]
    cart.mkdir(parents=True, exist_ok=True)
    f, fl = cart / "strade.parquet", cart / "luoghi.parquet"
    if not f.exists(): scarica(f, versione)
    if not fl.exists(): scarica_luoghi(fl, versione)
    G, T = [], {}
    for d in (RADICE / "dati", RADICE / "dati" / "gulliver"):
        G += json.loads((d / "catalogo.json").read_text(encoding="utf-8"))
        T |= {t["gid"]: (t.get("pts") or t["capi"])[-1] for t in json.loads((d / "tratti.json").read_text(encoding="utf-8"))}
    T |= {g["gid"]: g["punto_partenza"] for g in G if g.get("punto_partenza")}   # traversate: si parte lontano dal fondo della linea
    G.sort(key=lambda g: g["gid"])
    t0 = time.time()
    X, A = rete(f, [T[g["gid"]] for g in G])
    # tra due nodi vicini può esserci più di una strada: si tiene la più rapida
    A = A[np.lexsort((A[:, 2], A[:, 1], A[:, 0]))]
    A = A[np.concatenate(([True], (np.diff(A[:, 0]) != 0) | (np.diff(A[:, 1]) != 0)))]
    n, i, j = len(X), A[:, 0].astype(int), A[:, 1].astype(int)
    M = csr_matrix((A[:, 2], (i, j)), (n, n))
    lab = connected_components(M, connection="strong")[1]
    # ci si aggancia solo a strade normali: non a una galleria autostradale sotto il passo
    piano = np.zeros(n, bool)
    piano[i[A[:, 3] > 0]] = piano[j[A[:, 3] > 0]] = True
    ok = np.where((lab == np.bincount(lab).argmax()) & piano)[0]

    def aggancia(la, lo):
        d = np.hypot(X[ok, 0] - la, (X[ok, 1] - lo) * math.cos(math.radians(la))) * 111.2
        return ok[d.argmin()], d.min()

    print(n, "nodi", len(A), "tratti", round(time.time() - t0), "s", flush=True)
    dm, prima = dijkstra(M, indices=aggancia(*MILANO)[0], return_predecessors=True)
    dm = dm / 60
    S, senza = [], set()
    for k, g in enumerate(G):
        nodo, d = aggancia(*T[g["gid"]])
        S.append(nodo)
        if d > SENZA_STRADA_KM:
            senza.add(k)
            print(f"  nessuna strada aperta d'inverno: {g['nome']} da {g['partenza']}, la più vicina a {d:.1f} km")
    # gruppi di partenze: la prima gita, in ordine di gid, fa da capofila
    D = dijkstra(M, indices=S, limit=(MAX_MIN + 10) * 60)[:, S] / 60
    capi, gruppo = [], {}
    for k in range(len(G)):
        if k in senza: continue
        c = next((q for q, h in enumerate(capi) if max(D[h, k], D[k, h]) <= STESSA_MIN), None)
        if c is None:
            c = len(capi); capi.append(k)
        gruppo[k] = c
    # traforo: una coppia ci passa se andare alla galleria e poi alla meta dura quanto la strada diretta
    s, o, N, E = TRAFORO
    dentro = np.where((X[:, 0] > s) & (X[:, 0] < N) & (X[:, 1] > o) & (X[:, 1] < E) & ~piano)[0]
    H = [S[k] for k in capi]
    da, a = dijkstra(M, indices=dentro)[:, H] / 60, dijkstra(M.T.tocsr(), indices=dentro)[:, H] / 60
    L = [(r["names"]["primary"], r["class"] == "village", *np.frombuffer(r["geometry"], "<f8", 2, 5)) for r in pq.read_table(fl).to_pylist() if r["names"]]
    LX, paese = np.array([(y, x) for _, _, x, y in L]), np.array([v for _, v, _, _ in L])

    def luogo(p):
        d = np.hypot(LX[:, 0] - p[0], (LX[:, 1] - p[1]) * math.cos(math.radians(p[0]))) * 111.2
        for tra, entro in ((~paese, LUOGO_KM[0]), (paese, LUOGO_KM[1])):
            k = np.where(tra, d, 99).argmin()
            if tra[k] and d[k] <= entro: return L[k][0]
        return None

    strada = []
    for h in H:
        P = []
        while h >= 0:
            P.append(h); h = prima[h]
        strada.append(P)
    vicine = []
    for p, h in enumerate(capi):
        su, V = set(strada[p]), []
        for q, k in enumerate(capi):
            if q == p or D[h, k] > MAX_MIN: continue
            bivio = next(x for x in strada[q] if x in su)
            traforo = bool(len(dentro)) and bool((a[:, p] + da[:, q] <= D[h, k] + .05).any())
            V.append([q, round(D[h, k]), round(dm[bivio]), luogo(X[bivio]), int(traforo)])
        vicine.append(sorted(V, key=lambda v: v[1]))
    fuori = {"strade": f"OpenStreetMap, estratto Overture Maps {versione}",
             "partenze": [[G[k]["partenza"], round(dm[S[k]])] for k in capi], "gite": {g["gid"]: gruppo.get(k) for k, g in enumerate(G)}, "vicine": vicine}
    righe = ",\n".join(f" {json.dumps(k)}: " + ("[\n" + ",\n".join("  " + json.dumps(x, ensure_ascii=False) for x in v) + "\n ]" if isinstance(v, list) else json.dumps(v, ensure_ascii=False, indent=2 if isinstance(v, dict) else None)) for k, v in fuori.items())
    (RADICE / "dati" / "auto.json").write_text("{\n" + righe + "\n}\n", encoding="utf-8")
    r = np.array([dm[S[k]] / g["auto_min"] for k, g in enumerate(G) if k not in senza and g["auto_min"] and not g["auto_stimata"]])
    print(f"{len(capi)} partenze; tempo da Milano rispetto al catalogo (OSRM, {len(r)} gite): mediana {np.median(r):.2f}, 8 su 10 tra {np.percentile(r, 10):.2f} e {np.percentile(r, 90):.2f}")


if __name__ == "__main__":
    main()
