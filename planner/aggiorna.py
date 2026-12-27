"""Ricalcola il voto e costruisce il sito in _site/.

Uso: python3 planner/aggiorna.py [AAAA-MM-GG]
Senza data sceglie da solo: dalle 17 il giorno dopo, appena tutti i bollettini sono usciti (dalle 19 anche se ne manca
qualcuno); altrimenti oggi. Se non c'è nessun bollettino non scrive niente: resta online la pagina precedente, che
mostra la sua data e avvisa da sola quando è vecchia.
Solo libreria standard.
"""
import csv, datetime, json, os, pathlib, shutil, sys
from zoneinfo import ZoneInfo

import eaws, neve, relazioni, stazioni, voto

RADICE = pathlib.Path(__file__).resolve().parent.parent
SITO = RADICE / "_site"
K = 2  # un punto del profilo ogni 40 m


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
    # traccia per la mappa, un punto per ogni punto del profilo: il primo in 1e-5 gradi, gli altri come differenza
    q = [[round(c * 1e5) for c in g["pts"][i]] for i in idx]
    out["pt"] = q[0] + [b[j] - a[j] for a, b in zip(q, q[1:]) for j in (0, 1)]
    return out


def pagina(V):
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
    avvisi = list(V["avvisi"])
    if V["bollettini_mancanti"]:
        avvisi.insert(0, "Bollettino non disponibile per: " + ", ".join(V["bollettini_mancanti"]) + ". Le gite di quelle zone restano senza voto.")
    dati = {k: V[k] for k in ("data", "creato", "fonti", "relazioni", "giorni", "meteo")}
    dati |= {"avviso": " ".join(avvisi) or None, "regola_txt": regola, "passo_profilo": 20 * K, "gite": [compatta(g) for g in V["gite"]]}
    # limiti geografici delle immagini delle mappe; una gita senza immagine resta senza mappa
    dati["mappe"] = json.loads((RADICE / "planner" / "mappe" / "mappe.json").read_text(encoding="utf-8"))
    shutil.rmtree(SITO, ignore_errors=True)
    SITO.mkdir()
    shutil.copy(RADICE / "planner" / "pagina.html", SITO / "index.html")
    for d in ("font", "leaflet", "mappe", "prova-mappa"):
        shutil.copytree(RADICE / "planner" / d, SITO / d)
    (SITO / "dati.json").write_text(json.dumps(dati, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")


def storico(V):
    """una riga per gita e per giorno: serve a rivedere le soglie a fine stagione."""
    d = RADICE / "storico"
    d.mkdir(exist_ok=True)
    with open(d / f"{V['data']}.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(["gid", "voto", "pericolo_min", "pericolo_max", "neve"])
        w.writerows([g["gid"], g["colore"], g["grado_min"], g["grado_max"], g["neve"]["stato"]] for g in sorted(V["gite"], key=lambda g: g["gid"]))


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
        pagina(V)
        storico(V)
    else:
        print(f"nessun bollettino per il {data}: resta online la pagina precedente")
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a") as f:
            f.write(f"pubblica={'true' if boll else 'false'}\ndata={data}\n")


if __name__ == "__main__":
    main()
