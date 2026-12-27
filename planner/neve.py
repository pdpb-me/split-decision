"""Stato della neve per gita, dalle relazioni recenti (blocco B).

Fonti:
- uscite Camptocamp degli ultimi giorni (relazioni.py);
- altezza neve alle stazioni SLF (stazioni.py);
- altezza neve del modello ICON-D2 (Open-Meteo), solo indicativa.

Per ogni gita si cercano le relazioni:
- "stessa valle": stessa microregione EAWS ed entro VALLE_KM, oppure entro VICINO_KM;
- "stessa esposizione": esposizione della relazione entro un settore (45°) da quella prevalente della discesa.
Ogni relazione dà una quota neve: quella dichiarata, altrimenti la quota di partenza se la neve c'era dal basso.
Il tratto senza neve è quota neve - quota di partenza della gita.

Stati:
- confermata: una relazione nella stessa valle e stessa esposizione, con tratto senza neve entro PORTAGE_MAX;
- improbabile: tratto senza neve oltre PORTAGE_MAX (misurato o stimato);
- stimata: nessuna relazione nella stessa valle ed esposizione. Nell'ordine: altezza neve di oggi alle stazioni SLF
  entro STAZ_KM e alla quota della partenza (stazioni.py); quota neve dalle relazioni entro STIMA_KM con esposizione
  simile (mediana); altezza neve del modello ICON-D2 (solo indicativa).
Regola: solo una gita "confermata" con al massimo PORTAGE_OK di tratto senza neve può essere prima scelta.
Solo libreria standard.
"""
import collections, datetime, json, math, statistics, time, urllib.error, urllib.request

import eaws

VALLE_KM = 12       # stessa microregione ed entro questa distanza
VICINO_KM = 6       # oppure entro questa distanza, qualunque microregione
STIMA_KM = 30       # raggio per la stima quando non c'è una relazione nella valle
GIORNI = 10         # età massima di una relazione
PORTAGE_OK = 150    # dislivello senza neve accettabile per una prima scelta
PORTAGE_MAX = 400   # oltre: neve improbabile (o gita snaturata)
STAZ_KM = 15        # stazioni di misura considerate entro questa distanza, sullo stesso versante delle Alpi
STAZ_DZ = 300       # e entro questo dislivello dalla partenza della gita
HS_OK = 20          # cm al suolo in campo aperto per dire che si parte con gli sci
HS_POCA = 10        # sotto: neve assente o quasi
SETT = ["N", "NE", "E", "SE", "S", "SO", "O", "NO"]
ESP_C2C = {"N": 0, "NE": 1, "E": 2, "SE": 3, "S": 4, "SW": 5, "W": 6, "NW": 7}
COND_C2C = {"excellent": "ottime", "good": "buone", "average": "discrete", "poor": "scarse", "awful": "pessime"}
VAL_C2C = {"recent_avalanche": "valanghe recenti", "natural_avalanche": "valanga spontanea", "accidental_avalanche": "valanga provocata",
           "danger_sign": "segnali di pericolo"}


def km(a, b):
    dx = (a[1] - b[1]) * 111.32 * math.cos(math.radians((a[0] + b[0]) / 2))
    dy = (a[0] - b[0]) * 110.57
    return math.hypot(dx, dy)


def dsett(a, b):
    d = abs(a - b) % 8
    return min(d, 8 - d)


def prepara_relazioni(grezze):
    """Lista di relazioni: fonte, data, titolo, url, lat, lon, micro, esp [settori], q_part, q_cima, quota_neve
    (None se ignota), q_fonte ('dichiarata' | 'dal basso'), neve (testo), giudizio, valanghe (testo o None)."""
    out = []
    for r in grezze:
        if r.get("lat") is None:
            continue
        q = [x for x in (r.get("quota_neve_salita"), r.get("quota_neve_discesa")) if x]
        qn, qf = (max(q), "dichiarata") if q else (None, None)
        if qn is None and r.get("neve_quantita") in ("good", "excellent") and r.get("quota_min"):
            qn, qf = r["quota_min"], "dal basso"
        val = ", ".join(VAL_C2C[v] for v in r.get("valanghe") or [] if v in VAL_C2C) or None
        out.append({"fonte": "Camptocamp", "data": r["data"], "titolo": r["titolo"] or "uscita senza titolo", "url": r["url"], "lat": r["lat"], "lon": r["lon"],
                    "esp": [ESP_C2C[e] for e in r.get("esposizioni") or [] if e in ESP_C2C], "q_part": r.get("quota_min"),
                    "q_cima": r.get("quota_max"), "quota_neve": qn, "q_fonte": qf,
                    "neve": COND_C2C.get(r.get("condizioni")) and "condizioni " + COND_C2C[r["condizioni"]],
                    "giudizio": {"excellent": 5, "good": 4, "average": 3, "poor": 2, "awful": 1}.get(r.get("condizioni")), "valanghe": val,
                    "micro": eaws.microregione(r["lat"], r["lon"])})
    return out


def modello(punti, giorno):
    """Altezza neve del modello ICON-D2 (Open-Meteo) alle 12 del giorno, in cm, per una lista di (lat, lon).
    Indicazione grossolana: celle di 2 km, fondovalle e creste mescolati. None dove il servizio non risponde."""
    key = lambda p: f"{p[0]:.4f},{p[1]:.4f}"
    val = {}
    unici = list({key(p): p for p in punti}.values())
    for i in range(0, len(unici), 50):
        ch = unici[i:i + 50]
        url = ("https://api.open-meteo.com/v1/forecast?latitude=" + ",".join(f"{p[0]:.4f}" for p in ch) + "&longitude=" +
               ",".join(f"{p[1]:.4f}" for p in ch) + f"&hourly=snow_depth&models=icon_d2&start_date={giorno}&end_date={giorno}&timezone=Europe%2FRome")
        d = None
        for attesa in (0, 65):   # Open-Meteo limita le chiamate al minuto: un secondo tentativo dopo un minuto
            time.sleep(attesa)
            try:
                d = json.load(urllib.request.urlopen(urllib.request.Request(url, headers=eaws.UA), timeout=60))
                break
            except urllib.error.HTTPError as e:
                err = f"{e} {e.read()[:200]}"
                if "Daily" in err:   # limite giornaliero: inutile riprovare
                    break
            except Exception as e:
                err = e
        if d is None:
            print("modello neve non disponibile:", err)
            break
        for p, x in zip(ch, d if isinstance(d, list) else [d]):
            v = [a for a in x["hourly"]["snow_depth"][9:15] if a is not None]
            val[key(p)] = round(100 * sum(v) / len(v)) if v else None
    return [val.get(key(p)) for p in punti]


def prepara_stazioni(st):
    for x in st:
        x["micro"] = eaws.microregione(x["lat"], x["lon"])
    return st


def esposizione_discesa(t):
    """Settore prevalente della discesa (tratti di almeno 10°), più il secondo se pesa almeno il 30%."""
    c = collections.Counter(a for a, s in zip(t["a"], t["s"]) if a is not None and s is not None and s >= 10)
    if not c:
        c = collections.Counter(a for a in t["a"] if a is not None)
    if not c:
        return []
    tot = sum(c.values())
    top = c.most_common(2)
    return [top[0][0]] + ([top[1][0]] if len(top) > 1 and top[1][1] >= 0.3 * tot else [])


def stato(t, rels, giorno, micro=None, mod=None, staz=None):
    """t: record di catalogo_tratti. Ritorna il dizionario 'neve' della gita."""
    g0 = datetime.date.fromisoformat(giorno)
    zf, zc = min(t["z"]), max(t["z"])
    n = len(t["pts"])
    pos = t["pts"][n // 2]
    esp = esposizione_discesa(t)
    cand = []
    for r in rels:
        eta = (g0 - datetime.date.fromisoformat(r["data"])).days
        if eta < 0 or eta > GIORNI:
            continue
        d = min(km(pos, (r["lat"], r["lon"])), km(t["pts"][-1], (r["lat"], r["lon"])), km(t["pts"][0], (r["lat"], r["lon"])))
        if d > STIMA_KM:
            continue
        de = min((dsett(a, b) for a in esp for b in r["esp"]), default=None)
        valle = d <= VICINO_KM or (micro and r["micro"] == micro and d <= VALLE_KM)
        cand.append({**r, "dist": d, "eta": eta, "desp": de, "valle": valle})
    stessa = [r for r in cand if r["valle"] and r["desp"] is not None and r["desp"] <= 1]
    valle = [r for r in cand if r["valle"]]

    def tratto(r):  # dislivello senza neve sulla gita secondo la relazione (None se non lo dice)
        if r["quota_neve"] is None:
            return None
        if r["q_fonte"] == "dal basso" and r["quota_neve"] > zf + PORTAGE_OK:
            return None   # partita più in alto con neve dal basso: non dice nulla sulla parte bassa di questa gita
        return max(0, r["quota_neve"] - zf)

    def mostra(rs, k=3):
        rs = sorted(rs, key=lambda r: (r["eta"], r["dist"]))[:k]
        return [{"fonte": r["fonte"], "data": r["data"], "titolo": r["titolo"], "url": r["url"], "km": round(r["dist"], 1),
                 "esp": "-".join(SETT[e] for e in r["esp"]) or None, "stessa_esp": r["desp"] is not None and r["desp"] <= 1,
                 "quota_neve": r["quota_neve"], "q_fonte": r["q_fonte"], "q_part": r["q_part"], "neve": r["neve"],
                 "giudizio": r["giudizio"], "valanghe": r["valanghe"]} for r in rs]

    val = sorted({f"{r['valanghe']} ({r['data'][8:]}/{r['data'][5:7]}, {r['titolo'].split(' : ')[0].split(' da ')[0]})" for r in valle if r["valanghe"]})
    esp_txt = "-".join(SETT[e] for e in esp) or "n.d."
    sv = []
    for x in staz or []:
        if not micro or not x.get("micro") or x["micro"][:4] != micro[:4]:   # stessa zona SLF (CH-4 Vallese, CH-5 Grigioni nord, CH-6 Ticino...)
            continue
        d = min(km(pos, (x["lat"], x["lon"])), km(t["pts"][-1], (x["lat"], x["lon"])))
        if d <= STAZ_KM:
            sv.append({**x, "km": round(d, 1)})
    sv.sort(key=lambda x: x["km"])
    base = {"esposizione": esp_txt, "n_valle": len(valle), "n_stessa": len(stessa), "valanghe_viste": val[:4],
            "modello_cm": list(mod) if mod else None,
            "stazioni": [{k: x[k] for k in ("nome", "quota", "km", "hs", "hn24", "rete")} for x in sorted(sv[:5], key=lambda x: x["quota"])]}

    con_q = [(tratto(r), r) for r in stessa if tratto(r) is not None]
    if con_q:
        # la relazione più recente vale di più: si prende la mediana delle ultime 3
        ult = sorted(con_q, key=lambda x: (x[1]["eta"], x[1]["dist"]))[:3]
        p = int(statistics.median(x[0] for x in ult))
        qn = zf + p
        giud = [r["giudizio"] for _, r in ult if r["giudizio"]]
        st = "confermata" if p <= PORTAGE_MAX and qn < zc - 200 else "improbabile"
        if st == "confermata":
            mot = (f"Neve dalla partenza" if p <= 50 else f"Neve da circa {qn} m: {p} m di dislivello a piedi") + \
                  f" secondo {len(ult)} relazion{'e' if len(ult) == 1 else 'i'} nella stessa valle ed esposizione ({esp_txt}), la più recente del {ult[0][1]['data'][8:]}/{ult[0][1]['data'][5:7]}""" + (f" ({ult[0][1]['eta']} giorni fa)." if ult[0][1]['eta'] > 4 else ".")
        else:
            mot = f"Le relazioni nella stessa valle ed esposizione ({esp_txt}) danno neve solo da circa {qn} m: {p} m di dislivello senza neve dalla partenza a {zf} m."
        return {**base, "stato": st, "quota_neve": qn, "senza_neve_m": p, "prima_scelta": st == "confermata" and p <= PORTAGE_OK,
                "giudizio": round(sum(giud) / len(giud), 1) if giud else None, "motivo": mot, "relazioni": mostra([r for _, r in con_q])}

    # stima dalle stazioni: misura di oggi in campo aperto, alla quota della partenza
    alla_part = [x for x in sv if abs(x["quota"] - zf) <= STAZ_DZ][:3]
    if alla_part:
        elenco = "; ".join(f"{x['nome']} {x['quota']} m, a {str(x['km']).replace('.', ',')} km: {x['hs']} cm" +
                           (f" (+{round(x['hn24'])} nelle ultime 24 h)" if x.get("hn24") and x["hn24"] >= 3 else "") for x in alla_part)
        vicine = mostra(valle or sorted(cand, key=lambda r: r["dist"])[:3])
        ok = any(x["hs"] >= HS_OK and x["quota"] <= zf + PORTAGE_OK for x in alla_part)       # neve alla quota della partenza o più in basso
        no = any(x["hs"] < HS_POCA and x["quota"] >= zf - 100 for x in alla_part)             # niente neve alla quota della partenza o più in alto
        qui = next((x for x in alla_part if abs(x["quota"] - zf) <= PORTAGE_OK), None)   # la più vicina alla stessa quota decide
        if qui:
            ok, no = qui["hs"] >= HS_OK, qui["hs"] < HS_POCA
        coda = f" Nessuna relazione nella stessa valle ed esposizione ({esp_txt})."
        st, qn, p = "stimata", zf, 0
        if ok and not no:
            mot = f"Stima dalle stazioni SLF vicine ({elenco}): neve dalla partenza." + coda
        elif no and not ok:
            sopra = sorted((x for x in sv if x["quota"] > zf and x["hs"] >= HS_OK), key=lambda x: x["quota"])
            qn = sopra[0]["quota"] if sopra else None
            p = qn - zf if qn else None
            if qn is None or p > PORTAGE_MAX:
                st = "improbabile"
                mot = f"Le stazioni SLF vicine ({elenco}) danno neve assente o quasi alla quota della partenza" + (f"; almeno {HS_OK} cm solo da circa {qn} m ({sopra[0]['nome']})." if qn else ".")
            else:
                mot = f"Stima dalle stazioni SLF vicine ({elenco}): quasi niente alla partenza, almeno {HS_OK} cm da circa {qn} m ({sopra[0]['nome']}), cioè {p} m di dislivello a piedi." + coda
        elif not qui and all(x["hs"] >= HS_OK for x in alla_part):
            qn = min(x["quota"] for x in alla_part)
            p = qn - zf
            mot = f"Stima dalle stazioni SLF vicine ({elenco}): neve certa da circa {qn} m, {p} m sopra la partenza; più in basso da verificare." + coda
        else:
            qn, p = None, None
            mot = f"Stima dalle stazioni SLF vicine ({elenco}): " + (f"poca neve alla quota della partenza ({zf} m), fondo da verificare." if qui else
                                                                    f"nessuna alla quota della partenza ({zf} m), neve da verificare.") + coda
        return {**base, "stato": st, "quota_neve": qn, "senza_neve_m": p, "prima_scelta": False, "giudizio": None, "motivo": mot, "relazioni": vicine}

    # stima: relazioni entro STIMA_KM con esposizione simile (entro 1 settore; se poche, entro 2)
    for lim in (1, 2):
        sim = [r for r in cand if tratto(r) is not None and r["desp"] is not None and r["desp"] <= lim]
        if len(sim) >= 2:
            break
    vicine = mostra(valle or sorted(cand, key=lambda r: r["dist"])[:3])
    if len(sim) >= 2:
        qn = int(statistics.median(r["quota_neve"] for r in sorted(sim, key=lambda r: r["dist"])[:7]))
        p = max(0, qn - zf)
        st = "stimata" if p <= PORTAGE_MAX and qn < zc - 200 else "improbabile"
        dove = "nella valle ci sono relazioni solo su altre esposizioni" if valle else "nessuna relazione nella stessa valle"
        if st == "stimata":
            mot = f"Stima: {dove}; quelle entro {STIMA_KM} km su esposizioni simili ({esp_txt}) danno neve da circa {qn} m" + \
                  (", cioè dalla partenza." if p <= 50 else f", cioè {p} m di dislivello a piedi.")
        else:
            mot = f"Stima: {dove}; quelle entro {STIMA_KM} km su esposizioni simili ({esp_txt}) danno neve solo da circa {qn} m, {p} m sopra la partenza ({zf} m)."
        return {**base, "stato": st, "quota_neve": qn, "senza_neve_m": p, "prima_scelta": False, "giudizio": None, "motivo": mot,
                "relazioni": vicine or mostra(sim)}
    mot = f"Nessuna relazione degli ultimi {GIORNI} giorni entro {STIMA_KM} km su esposizioni simili ({esp_txt})"
    st = "senza dati"   # né relazioni né stazioni: il modello meteo da solo non basta per una stima
    if mod and mod[0] is not None and mod[1] is not None:
        mot += f". Il modello meteo ICON-D2 dà circa {mod[0]} cm alla partenza e {mod[1]} cm a metà gita: indicazione grossolana, da verificare."
        if mod[0] < 5 and mod[1] < 15:
            st = "improbabile"
    else:
        mot += ": la neve va verificata."
    return {**base, "stato": st, "quota_neve": None, "senza_neve_m": None, "prima_scelta": False, "giudizio": None,
            "motivo": mot, "relazioni": vicine}
