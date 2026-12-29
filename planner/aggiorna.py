"""Ricalcola il voto e costruisce il sito in _site/.

Uso: python3 planner/aggiorna.py [AAAA-MM-GG]
Senza data sceglie da solo: dalle 17 il giorno dopo, appena tutti i bollettini sono usciti (dalle 19 anche se ne manca
qualcuno); altrimenti oggi. Se non c'è nessun bollettino non scrive niente: resta online la pagina precedente, che
mostra la sua data e avvisa da sola quando è vecchia.
Solo libreria standard.
"""
import csv, datetime, json, os, pathlib, shutil, sys
from zoneinfo import ZoneInfo

import eaws, gpx, neve, relazioni, stazioni, voto

RADICE = pathlib.Path(__file__).resolve().parent.parent
SITO = RADICE / "_site"
K = 2  # un punto del profilo ogni 40 m
LIMITI = [None] + sorted({x for r in voto.REGOLE["limiti"].values() for x in r.values() if x})   # limiti di pendenza, citati per posizione
ULTIME_KM = 15  # "Ultime uscite": distanza massima dalla cima di una gita del catalogo


def scegli_bollettini(adesso):
    oggi = adesso.date()
    if adesso.hour >= 17:
        domani = (oggi + datetime.timedelta(days=1)).isoformat()
        boll, manca = eaws.bollettini(domani)
        if boll and (not manca or adesso.hour >= 19):
            return domani, boll, manca
        print("bollettini di domani incompleti, mancano:", ", ".join(manca))
    return (oggi.isoformat(), *eaws.bollettini(oggi.isoformat()))


def prova(nome, funzione, avvisi, *args):
    """una fonte della neve che non risponde non ferma il voto: la pagina lo dice."""
    try:
        dati = funzione(*args)
    except Exception as e:
        print(nome, "non disponibile:", repr(e))
        dati = []
    if not dati:
        avvisi.append(f"{nome}: nessun dato in questo calcolo, lo stato della neve è meno affidabile.")
    return dati


def compatta(g):
    idx = range(0, len(g["prof_z"]), K)
    peggio = lambda s, i: max(s[i:i + K], key="-0124".index)
    out = {k: v for k, v in g.items() if not k.startswith("prof_") and k != "pts"}
    out["pz"] = [g["prof_z"][i] for i in idx]
    out["ps"] = "".join(peggio(g["prof_stato"], i) for i in idx)
    out["pu"] = "".join(max(g["prof_sopra"][i:i + K]) for i in idx)
    out["pd"] = "".join(max(g["prof_zona"][i:i + K]) for i in idx)
    out["pg"] = "".join(max(g["prof_grado"][i:i + K]) for i in idx)
    # valori del cursore: di ogni coppia di punti si tiene quello messo peggio, così il numero spiega il colore
    peso = lambda i: ("-0124".index(g["prof_stato"][i]), int(g["prof_zona"][i]), int(g["prof_grado"][i]), g["prof_punto"][i]["pend"])
    P = [g["prof_punto"][max(range(i, min(i + K, len(g["prof_z"]))), key=lambda j: (peso(j)[1],) + peso(j))] for i in idx]
    out["cg"] = "".join(str(p["grado"]) for p in P)
    out["cp"] = [p["pend"] for p in P]
    out["ce"] = "".join("-" if p["esp"] is None else str(p["esp"]) for p in P)
    out["cl"] = "".join(str(LIMITI.index(p["lim"])) for p in P)
    out["cc"] = "".join(str(p["causa"][0]) for p in P)   # 1 sulla traccia, 2 sopra, 4 accanto, sommati
    out["cs"] = {i: p["causa"][1] for i, p in enumerate(P) if p["causa"][1]}
    # traccia per la mappa, un punto per ogni punto del profilo: il primo in 1e-5 gradi, gli altri come differenza
    out["pt"] = delta(g["pts"][::K])
    if g.get("due_linee"):   # la linea meno ripida, per disegnarla accanto a quella dell'itinerario
        out["due_linee"] = {k: v for k, v in g["due_linee"].items() if k != "pts"} | {"pt": delta(g["due_linee"]["pts"][::K])}
    return out


def delta(pts):
    """una linea per la mappa: il primo punto in 1e-5 gradi, gli altri come differenza dal precedente."""
    q = [[round(c * 1e5) for c in p] for p in pts]
    return q[0] + [b[j] - a[j] for a, b in zip(q, q[1:]) for j in (0, 1)]


def ultime(relazioni_c2c, gite):
    """le uscite Camptocamp nelle zone del catalogo, dalla più recente: dati strutturati e link, mai il testo della relazione."""
    per_itinerario = {g["c2c"].rstrip("/").split("/")[-1]: g["gid"] for g in gite if g.get("c2c")}
    out = []
    for r in relazioni_c2c:
        if r["lat"] is None:
            continue
        km, vicina = min(((neve.km((r["lat"], r["lon"]), g["pts"][0]), g) for g in gite), key=lambda x: x[0])
        gid = next((per_itinerario[str(i)] for i in r["rotte"] if str(i) in per_itinerario), None)
        if km > ULTIME_KM and not gid:
            continue
        out.append({
            "data": r["data"], "titolo": r["titolo"] or "uscita senza titolo", "url": r["url"], "area": vicina["area"], "gid": gid,
            "dislivello": r["dislivello"], "quota_max": r["quota_max"], "esp": [neve.SETT[neve.ESP_C2C[e]] for e in r["esposizioni"] if e in neve.ESP_C2C],
            # una quota neve pari o sopra la cima è un errore di compilazione
            "quota_neve": max((q for q in (r["quota_neve_salita"], r["quota_neve_discesa"]) if q and q < (r["quota_max"] or 9999)), default=None),
            "condizioni": neve.COND_C2C.get(r["condizioni"]),
            "valanghe": ", ".join(neve.VAL_C2C[v] for v in r["valanghe"] if v in neve.VAL_C2C) or None,
        })
    return out


# quote di partenza da Camptocamp dove il fondo della linea misurata non è la partenza: traversate che scendono altrove, o linea che comincia più in basso.
# Le altre sono state confrontate con gli accessi di Camptocamp il 29/12/2026 (125 gite su 157 ne hanno uno)
PARTENZE = {
    "325026": 1375,   # Feil: si sale da Stierva, si scende a Tiefencastel
    "46659": 1666,    # Grivola, Punta Rossa: si parte da Valnontey, si scende a Crétaz
    "52308": 904,     # Chaiserstuel: si parte da Fell, si scende a Sankt Jakob
    "113353": 1372,   # Cima dell'Asnas: Bocchetta di Sessera, poi la strada scende
}


def pagina(V, relazioni_c2c):
    L, O = V["regole"]["limiti"], V["regole"]["oltre"]
    regola = [
        f"Pericolo 1: {L['1']['critica']}° nella zona critica, nessun limite fuori.",
        f"Pericolo 2: {L['2']['critica']}° nella zona critica, {L['2']['fuori']}° fuori.",
        f"Pericolo 3: {L['3']['critica']}° ovunque, e niente pendii di 30° o più che scaricano sulla traccia.",
        f"Oltre questi limiti un passaggio è da valutare. È oltre i limiti del metodo di riduzione a {O['2']}° con pericolo 2 e a {O['3']}° con pericolo 3, dove conta tutto il pendio e non solo la traccia. Fuori dalla zona critica vale un grado in meno.",
        "Pericolo 4 o 5: non si va.",
        "La pendenza è quella del terreno entro 20 m dalla traccia (almeno 300 m² a quella pendenza), senza contare i fianchi sotto una cresta.",
        "Un pendio sopra la traccia conta se la linea di massima pendenza arriva entro 30 m dalla traccia in meno di 350 m, con un angolo di almeno 22°. Quelli nel bosco valgono come nota.",
    ]
    if V["regole"]["cresta"]:
        regola.append(f"Sul filo di una cresta, dove il terreno scende da tutte e due le parti, i fianchi di {O['3']}° o più che restano sotto la traccia sono da valutare, non oltre i limiti. Se il bollettino segnala neve ventata o cornici su quel fianco, contano per intero.")
    avvisi = list(V["avvisi"])
    if V["bollettini_mancanti"]:
        avvisi.insert(0, "Bollettino non disponibile per: " + ", ".join(V["bollettini_mancanti"]) + ". Le gite di quelle zone restano senza semaforo.")
    dati = {k: V[k] for k in ("data", "creato", "fonti", "relazioni", "giorni", "meteo")}
    dati |= {"avviso": " ".join(avvisi) or None, "regola_txt": regola, "passo_profilo": 20 * K, "limiti": LIMITI, "regola_limiti": V["regole"]["limiti"], "gite": [compatta(g) for g in V["gite"]],
              "ultime": ultime(relazioni_c2c, V["gite"])}
    # limiti geografici delle immagini delle mappe; una gita senza immagine resta senza mappa
    dati["mappe"] = json.loads((RADICE / "planner" / "mappe" / "mappe.json").read_text(encoding="utf-8"))
    # peso in byte delle mappe offline; i file stanno nel ramo mappe-offline, li aggiunge il workflow
    dati["offline"] = json.loads((RADICE / "planner" / "offline" / "pesi.json").read_text(encoding="utf-8"))
    # tempi d'auto stimati da strumenti/auto.py: tra le partenze per il Piano B, e da Milano al posto di quelli del catalogo.
    # Una gita che manca lì, o la cui strada è chiusa d'inverno, tiene il tempo del catalogo, segnato "circa"
    auto = json.loads((RADICE / "dati" / "auto.json").read_text(encoding="utf-8"))
    dati["auto"] = {k: v for k, v in auto.items() if k != "strade"}
    parcheggi = json.loads((RADICE / "dati" / "parcheggi.json").read_text(encoding="utf-8"))
    dati["parcheggi"] = {k: v for k, v in parcheggi.items() if k != "fonte"}
    for g in dati["gite"]:
        g["quota_partenza"] = PARTENZE.get(g["gid"].rsplit("-", 1)[-1], g["quota_fondo"])
        gruppo = auto["gite"].get(g["gid"])
        g["auto_stimata"] = gruppo is None
        if gruppo is not None:
            g["auto_min"] = auto["partenze"][gruppo][1]
    shutil.rmtree(SITO, ignore_errors=True)
    SITO.mkdir()
    shutil.copy(RADICE / "planner" / "pagina.html", SITO / "index.html")
    shutil.copy(RADICE / "planner" / "manifest.webmanifest", SITO)   # nome e icona per chi mette il sito sul telefono
    for d in ("font", "leaflet", "logo", "mappe", "offline"):
        shutil.copytree(RADICE / "planner" / d, SITO / d)
    # GPX per l'orologio, uno per gita; la pagina mostra il bottone solo dove il file c'è
    (SITO / "gpx").mkdir()
    intere = gpx.uscite()
    for g, v in zip(dati["gite"], V["gite"]):
        g["gpx"] = gpx.scrivi(v, intere, SITO / "gpx")
    (SITO / "dati.json").write_text(json.dumps(dati, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")


def storico(V):
    """una riga per gita e per giorno: serve a rivedere le soglie a fine stagione."""
    d = RADICE / "storico"
    d.mkdir(exist_ok=True)
    with open(d / f"{V['data']}.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f, lineterminator="\n")
        # voto_itinerario: il voto sulla sola linea dell'itinerario, diverso da "voto" quando decide la linea meno ripida
        w.writerow(["gid", "voto", "pericolo_min", "pericolo_max", "neve", "voto_itinerario"])
        w.writerows([g["gid"], g["colore"], g["grado_min"], g["grado_max"], g["neve"]["stato"], (g.get("due_linee") or {}).get("itinerario", g["colore"])]
                    for g in sorted(V["gite"], key=lambda g: g["gid"]))


def main():
    if len(sys.argv) > 1:
        data = datetime.date.fromisoformat(sys.argv[1]).isoformat()
        boll, manca = eaws.bollettini(data)
    else:
        data, boll, manca = scegli_bollettini(datetime.datetime.now(ZoneInfo("Europe/Rome")))
    if boll:
        avvisi = []
        rel = prova("Relazioni Camptocamp", relazioni.leggi, avvisi, neve.GIORNI + 2)
        sta = prova("Stazioni SLF", stazioni.leggi, avvisi)
        V = voto.calcola(data, boll, manca, rel, sta, avvisi)
        pagina(V, rel)
        storico(V)
    else:
        print(f"nessun bollettino per il {data}: resta online la pagina precedente")
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a") as f:
            f.write(f"pubblica={'true' if boll else 'false'}\ndata={data}\n")


if __name__ == "__main__":
    main()
