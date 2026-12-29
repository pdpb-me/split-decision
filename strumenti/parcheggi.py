"""Il parcheggio più vicino all'inizio di ogni traccia: scrive dati/parcheggi.json, per il pulsante "Parcheggio" della scheda.

Uso: python3 strumenti/parcheggi.py CARTELLA [VERSIONE]
CARTELLA è quella di strumenti/auto.py e tiene gli estratti di OpenStreetMap (da Overture Maps su AWS): quelli che mancano
si scaricano. Si lancia a mano quando cambia il catalogo, in circa due minuti. Servono numpy, scipy e pyarrow.

- Contano i parcheggi segnati su OpenStreetMap, tranne quelli privati o riservati a clienti, residenti e dipendenti.
- Il parcheggio deve stare entro STRADA_M da una strada aperta a gennaio e raggiungibile da Milano: uno su un passo chiuso
  non serve. Che sia sgomberato dalla neve non lo dice nessuno di questi dati.
- Se non ce n'è, vale anche un parcheggio proprio alla partenza (ALLA_PARTENZA_M: metri dalla traccia, metri dalla strada
  aperta): OpenStreetMap fa cominciare certe chiusure un po' prima di dove d'inverno si lascia davvero l'auto (Saint-Rhémy).
- Entro MAX_M in linea d'aria dall'inizio della traccia; se non ce n'è nessuno la gita non compare e la pagina porta
  all'inizio della traccia.

Il file: "gite" ha per ogni gita [latitudine, longitudine, metri in linea d'aria dall'inizio della traccia]; "chiuse" sono le
gite senza parcheggio che partono da una strada chiusa d'inverno (CHIUSA_M: metri dalla strada, metri dalla prima aperta).
"""
import json, math, os, pathlib, sys

import numpy as np

import auto

MAX_M = 600
STRADA_M = 80
ALLA_PARTENZA_M = 200, 300
CHIUSA_M = 200, 1000
RISERVATI = {"private", "no", "permit", "customers", "residents", "employees", "delivery", "agricultural", "forestry", "military"}


def scarica(f, versione):
    import pyarrow.compute as pc, pyarrow.dataset as ds, pyarrow.fs as fs, pyarrow.parquet as pq
    proxy = os.environ.get("HTTPS_PROXY")
    s3 = fs.S3FileSystem(anonymous=True, region="us-west-2", **({"proxy_options": proxy} if proxy else {}))
    d = ds.dataset(f"overturemaps-us-west-2/release/{versione}/theme=base/type=infrastructure/", filesystem=s3, format="parquet")
    c = pc.field
    box = (c("bbox", "xmin") < auto.EST) & (c("bbox", "xmax") > auto.OVEST) & (c("bbox", "ymin") < auto.NORD) & (c("bbox", "ymax") > auto.SUD)
    pq.write_table(d.to_table(columns=["bbox", "source_tags"], filter=box & (c("class") == "parking")), f)


def metri(p, Q):
    return np.hypot(Q[:, 0] - p[0], (Q[:, 1] - p[1]) * math.cos(math.radians(p[0]))) * 111200


def main():
    from scipy.sparse import csr_matrix
    from scipy.sparse.csgraph import connected_components
    import pyarrow.parquet as pq
    cart, versione = pathlib.Path(sys.argv[1]), (sys.argv[2:] or [auto.VERSIONE])[0]
    cart.mkdir(parents=True, exist_ok=True)
    f, fp = cart / "strade.parquet", cart / "parcheggi.parquet"
    if not f.exists(): auto.scarica(f, versione)
    if not fp.exists(): scarica(fp, versione)
    T = {}
    for d in (auto.RADICE / "dati", auto.RADICE / "dati" / "gulliver"):
        T |= {t["gid"]: (t.get("pts") or t["capi"])[-1] for t in json.loads((d / "tratti.json").read_text(encoding="utf-8"))}
    for d in (auto.RADICE / "dati", auto.RADICE / "dati" / "gulliver"):
        T |= {g["gid"]: g["punto_partenza"] for g in json.loads((d / "catalogo.json").read_text(encoding="utf-8")) if g.get("punto_partenza")}
    # strade aperte a gennaio e collegate a Milano, come in auto.py
    X, A = auto.rete(f, list(T.values()))
    i, j = A[:, 0].astype(int), A[:, 1].astype(int)
    lab = connected_components(csr_matrix((A[:, 2], (i, j)), (len(X), len(X))), connection="strong")[1]
    S = X[lab == np.bincount(lab).argmax()]
    P = []
    for r in pq.read_table(fp).to_pylist():
        if dict(r["source_tags"] or ()).get("access") in RISERVATI: continue
        b = r["bbox"]
        P.append(((b["ymin"] + b["ymax"]) / 2, (b["xmin"] + b["xmax"]) / 2, max(b["ymax"] - b["ymin"], (b["xmax"] - b["xmin"]) * .7) * 55600))
    P = np.array(P)
    gite, chiuse = {}, []
    for gid, p in sorted(T.items()):
        d = metri(p, P)
        V = [(k, metri(P[k], S).min()) for k in np.argsort(d) if d[k] <= MAX_M]
        # la distanza si misura dal centro: un piazzale grande (P[k, 2] è metà del suo lato) sta più lontano dalla strada
        k = next((k for k, s in V if s <= STRADA_M + P[k, 2]), None)
        if k is None: k = next((k for k, s in V if d[k] <= ALLA_PARTENZA_M[0] and s <= ALLA_PARTENZA_M[1]), None)
        if k is not None: gite[gid] = [round(P[k, 0], 5), round(P[k, 1], 5), round(d[k])]
        else:
            print("  senza parcheggio:", gid, "il più vicino a", round(d.min()), "m")
            if metri(p, X).min() <= CHIUSA_M[0] and metri(p, S).min() > CHIUSA_M[1]: chiuse.append(gid)
    print(len(gite), "gite su", len(T), "con un parcheggio entro", MAX_M, "m")
    f = auto.RADICE / "dati" / "parcheggi.json"
    f.write_text(json.dumps({"fonte": f"OpenStreetMap, estratto Overture Maps {versione}", "gite": gite, "chiuse": chiuse}, separators=(",", ":")) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
