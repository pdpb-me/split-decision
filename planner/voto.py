"""Voto valanghe per gita: incrocia il bollettino del giorno con il terreno misurato tratto per tratto.

Input: dati/catalogo.json, dati/tratti.json e dati/tratti_dolce.json (terreno già misurato), bollettini EAWS (eaws.py), neve (neve.py).

Regola (punto di partenza, da tarare). Per ogni punto della traccia (uno ogni 20 m):
  - grado di pericolo alla quota del punto, nella microregione del punto;
  - "zona critica" = esposizione e quota del punto dentro quelle di un problema valanghivo del bollettino;
  - limite di pendenza entro 20 m dalla traccia:
        pericolo 1: 40° nella zona critica, nessun limite fuori
        pericolo 2: 30° nella zona critica, 35° fuori
        pericolo 3: 30° ovunque, e niente pendii >= 30° che scaricano sulla traccia
        pericolo 4-5: no
Colore della gita:
  rosso   pericolo 4 su un tratto;
          con pericolo 3: più di 100 m di traccia oltre il limite, o più di 40 m oltre il limite di almeno 5°,
          o più di 200 m di traccia sotto pendii ripidi nella zona critica,
          o più di 200 m di traccia "oltre" (vedi sotto), anche solo per i pendii accanto;
          con pericolo 1-2: più di 40 m di traccia "oltre" (vedi sotto)
  giallo  con pericolo 3: almeno 40 m oltre il limite, o più di 60 m sotto pendii ripidi in zona critica,
          o più di 150 m sotto pendii ripidi fuori zona critica;
          con pericolo 1-2: più di 40 m oltre il limite in zona critica, o più di 100 m fuori, o più di 20 m oltre
          il limite di 5°, o più di 150 m sotto pendii di almeno 35° in zona critica;
          con pericolo 3 anche il verde diventa giallo se c'è un punto "oltre"
  verde   il resto
  senza bollettino   se manca il pericolo anche solo su un tratto (e il resto non è già rosso): mai un verde a metà
"Oltre" = limiti del metodo di riduzione (https://files.bergpunkt.ch/mb_hangneigungsmesser.pdf):
        pericolo 2: 40° entro 20 m dalla traccia
        pericolo 3: 35° su tutto il pendio (entro 70 m dalla traccia, o sopra se scarica sulla traccia)
        pericolo 4-5: sempre
  Fuori dalla zona critica vale un grado in meno; la quota si sconta una volta sola, perché il grado cambia già con lei.
Una gita rossa ha anche un grado di superamento (1-3), che non cambia il colore: dice quanta traccia è oltre i limiti, non
quanto è probabile una valanga. 1 fino a 200 m, 2 oltre, 3 oltre 800 m o un quarto della traccia; 3 sempre con pericolo 4.
Regola della cresta (REGOLE["cresta"], spenta se False). Quando la linea sta sul filo, cioè il terreno scende da tutte e due
le parti (campo "cresta" dei tratti), un fianco ripido accanto e più basso della linea non è "oltre" ma "da valutare": la gita
resta almeno gialla. Il fianco conta per intero se il bollettino dà neve ventata o cornici a quella quota ed esposizione, e
sempre fuori dal filo, dove la linea taglia un pendio. Non vale per la linea meno ripida: sarebbero due sconti insieme.
Per ogni gita si dice anche dove comincia il problema salendo: "dentro i limiti" fin dove non c'è niente da valutare,
poi "da valutare", poi "oltre".
I pendii ripidi sopra la traccia coperti da bosco (ESA WorldCover) non fanno scattare il rosso: contano come nota.

Due linee. La linea di un itinerario è disegnata a mano e può tagliare pendii più ripidi di quelli dove si passa davvero.
Per questo ogni gita ha anche la linea meno ripida entro 100 m dall'itinerario (tratti_dolce.json, calcolata sul terreno
da strumenti/linee.py). Una gita rossa sull'itinerario diventa gialla, e dice che il voto dipende dalla linea, se la
linea meno ripida non è rossa e non ha nessun tratto "oltre". Il verde lo dà solo la linea dell'itinerario. Le gite con
una traccia GPS vera non hanno la seconda linea. Controllo su 19 tracce vere e 3 giorni (dicembre 2026), sulla parte
di gita davvero percorsa: stesso colore della traccia vera in 50 confronti su 57, contro 46 con la sola linea
dell'itinerario; più severo in 3 (erano 7), più ottimista in 4 (gli stessi).
"""
import collections, copy, datetime, json
from zoneinfo import ZoneInfo

import eaws, meteo, neve

SECT = ["N", "NE", "E", "SE", "S", "SO", "O", "NO"]
REGOLE = {
    "limiti": {"1": {"critica": 40, "fuori": None}, "2": {"critica": 30, "fuori": 35}, "3": {"critica": 30, "fuori": 30}},
    "margine_forte": 5,
    "oltre": {"1": None, "2": 40, "3": 35},   # metodo di riduzione, nella zona critica
    "rosso": {"p3_oltre_m": 100, "p3_forte_m": 40, "p3_sopra_critica_m": 200, "p3_metodo_m": 200, "p12_oltre_m": 40},
    "giallo": {"p3_oltre_m": 20, "p3_sopra_critica_m": 60, "sopra_attenzione_m": 150,
               "p12_oltre_critica_m": 40, "p12_oltre_fuori_m": 100, "p12_forte_m": 20},
    "celle_min_sopra": 3,
    "cresta": False,   # fianchi sotto il filo al massimo gialli: allenta il voto, si accende solo se lo si sceglie
    "superamento": {"medio_m": 200, "alto_m": 800, "alto_pct": 25},
}
PASSO = 20


def tratti_contigui(flags):
    """gruppi di punti consecutivi (tollerando un buco di un punto)."""
    out, cur = [], None
    for i, f in enumerate(flags):
        if f:
            if cur and i - cur[1] <= 2:
                cur[1] = i
            else:
                cur = [i, i]; out.append(cur)
    return out


def esp_txt(sett):
    return "-".join(SECT[s] for s in sorted(set(sett), key=lambda s: (s + 4) % 8)) if sett else ""


def grado_locale(b, z, sett):
    """grado del metodo di riduzione: uno in meno fuori dalla zona critica."""
    d = b.grado(z)
    pr = [p for p in b.problemi if p["tipo"] not in ("no_distinct_avalanche_problem", "favourable_situation")]
    if d in (0, 4, 5) or not pr or sett is None or b.critici(z, sett):
        return d
    if d < b.max and any(not p["asp"] or sett in p["asp"] for p in pr):
        return d   # la quota è già scontata nel grado
    return max(1, d - 1)


def sotto_cresta(t, k, b, sc, zz, R):
    """vero se il fianco (settore sc, quota zz) sta sotto il filo di cresta su cui passa la linea, senza neve ventata né cornici."""
    if not R["cresta"] or zz >= t["z"][k] or t.get("cresta", "")[k:k + 1] != "1":
        return False
    return not any(p["tipo"] in ("wind_slab", "cornices") and (not p["asp"] or sc in p["asp"])
                   and (p["lo"] is None or zz >= p["lo"]) and (p["hi"] is None or zz < p["hi"]) for p in b.problemi)


def oltre_metodo(t, k, b, R, cresta=False):
    """pendii oltre i limiti del metodo di riduzione al punto k: [(dove, pendenza, settore, quota)].
    Con cresta=True solo i fianchi lasciati fuori dalla regola della cresta, che valgono "da valutare"."""
    z, sett, L, out = t["z"][k], t["a"][k], R["oltre"], []
    if cresta:
        return [("accanto", sl, sc, zz) for sc, sl, zz in t["lato"][k] if b.grado(z) < 4 and b.grado(zz) < 4
                and grado_locale(b, zz, sc) == 3 and sl >= L["3"] and sotto_cresta(t, k, b, sc, zz, R)]
    if b.grado(z) >= 4:
        return [("traccia", t["sv"][k], sett, z)]
    lim = L.get(str(grado_locale(b, z, sett)))
    if lim and t["sv"][k] >= lim:
        out.append(("traccia", t["sv"][k], sett, z))
    for sc, n30, n35, n40, zmin, zmax, smax, n30b in t["up"][k]:
        if n30 - n30b < R["celle_min_sopra"]:
            continue
        if b.grado(zmax) >= 4 or (grado_locale(b, zmax, sc) == 3 and n35 >= R["celle_min_sopra"]):
            out.append(("sopra", smax, sc, zmax))
    for sc, sl, zz in t["lato"][k]:
        if b.grado(zz) < 4 and grado_locale(b, zz, sc) == 3 and sl >= L["3"] and not sotto_cresta(t, k, b, sc, zz, R):
            out.append(("accanto", sl, sc, zz))
    return out


def fin_dove(t, zone, livello):
    """salendo dal fondo: indice del primo punto di un tratto di almeno 40 m con zona >= livello, o None."""
    di_fila = 0
    for k in range(t["n"] - 1, -1, -1):
        di_fila = di_fila + 1 if zone[k] >= livello else 0
        if di_fila == 2:
            return k + 1
    return None


def dove(t, reg, boll, zone, oltre, over, up, creste):
    """dove comincia il problema salendo dalla partenza, in dati e in una frase."""
    z, n, fondo = t["z"], t["n"], t["z"][-1]
    tappe = {}
    for nome, liv in (("valutare", 1), ("oltre", 2)):
        k = fin_dove(t, zone, liv)
        if k is None:
            tappe[nome] = None
            continue
        a = k
        while a > 0 and (zone[a - 1] >= liv or (a > 1 and zone[a - 2] >= liv)):
            a -= 1
        ent = []
        for j in range(a, k + 1):
            if zone[j] < liv:
                continue
            ent += oltre[j] + (creste[j] if liv == 1 else [])
            if liv == 1 and over[j]:
                ent.append(("traccia", t["sv"][j], t["a"][j], z[j]))
            if liv == 1 and up[j]:
                ent += [("sopra", e[6], e[0], e[5]) for e in t["up"][j] if e[1] - e[7] >= REGOLE["celle_min_sopra"]]
        b = boll[reg[k]]
        quota = max(z[k:])
        tappe[nome] = {"k": k, "quota": quota, "salita_m": quota - fondo, "lungo_m": (k - a + 1) * PASSO, "quota_tratto": [min(z[a:k + 1]), max(z[a:k + 1])],
                       "pend": max(e[1] for e in ent), "esp": esp_txt([e[2] for e in ent if e[2] is not None]),
                       "tipo": [x for x in ("traccia", "sopra", "accanto") if any(e[0] == x for e in ent)],
                       "grado": max(b.grado(e[3]) for e in ent),
                       "problemi": sorted({eaws.PROB_IT[p] for e in ent if e[2] is not None for p in b.critici(e[3], e[2])})}
    v, o = tappe["valutare"], tappe["oltre"]

    def pezzo(x):
        luogo = {"traccia": "sulla traccia", "sopra": "sopra la traccia", "accanto": "accanto alla traccia"}
        if len(x["tipo"]) > 1:
            luogo |= {"sopra": "sopra", "accanto": "accanto"}
        q = x["quota_tratto"]
        return (f"pendii fino a {x['pend']}° " + " e ".join(luogo[i] for i in x["tipo"]) + (f", esposizione {x['esp']}" if x["esp"] else "")
                + f", tra {q[0]} e {q[1]} m" + (f" ({', '.join(x['problemi'])})" if x["problemi"] else ""))
    if not v:
        testo = "Dentro i limiti fino in cima."
    else:
        testo = (f"Dentro i limiti fino a {v['quota']} m ({v['salita_m']} m di salita)." if v["salita_m"] >= 100
                 else "Da valutare quasi dalla partenza.")
        if not o:
            testo += f" Primo passaggio da valutare: {pezzo(v)}."
        elif o["quota"] - v["quota"] < 30:
            testo += f" Da lì oltre i limiti: {pezzo(o)}."
        else:
            testo += f" Primo passaggio da valutare: {pezzo(v)}. Oltre i limiti da {o['quota']} m ({o['salita_m']} m di salita): {pezzo(o)}."
    return {"testo": testo, **tappe}


def causa(oltre, over, up):
    """perché un punto è colorato: [dove (1 traccia, 2 sopra, 4 accanto, sommati), pendenza massima sopra o accanto]."""
    dove = {d for d, *_ in oltre} | ({"traccia"} if over else set()) | ({"sopra"} if up else set())
    pend = [e[1] for e in oltre if e[0] != "traccia"] + [e[6] for e in up]
    return [sum(v for d, v in (("traccia", 1), ("sopra", 2), ("accanto", 4)) if d in dove), max(pend, default=0)]


def superamento(metri, quattro, n, pend, R):
    """quanto una gita rossa è oltre i limiti: metri (traccia oltre, oltre i 30° con pericolo 3, sotto pendii critici) e grado 1-3."""
    tipo = next((i for i, m in enumerate(metri) if m), 0); m, pct = metri[tipo], round(100 * metri[tipo] / (n * PASSO)); S = R["superamento"]
    grado = 3 if quattro or m > S["alto_m"] or pct >= S["alto_pct"] else 2 if m > S["medio_m"] else 1
    return {"grado": grado, "m": m, "pct": pct, "tipo": ("oltre", "ripido", "sotto")[tipo], "pend": pend, "quattro": quattro}


def valuta(t, reg, boll, R=REGOLE):
    n = t["n"]
    D, crit, lim, over, strong, up_core, up_att, up_bosco = [], [], [], [], [], [], [], []
    manca = set()
    for k in range(n):
        b = boll.get(reg[k])
        z, sett = t["z"][k], t["a"][k]
        if not b:
            manca.add(reg[k]); D.append(None); crit.append([]); lim.append(None)
            over.append(False); strong.append(False); up_core.append(False); up_att.append(False); up_bosco.append(False)
            continue
        d = b.grado(z); c = b.critici(z, sett)
        D.append(d); crit.append(c)
        L = None
        if d in (1, 2, 3):
            L = R["limiti"][str(d)]["critica" if c else "fuori"]
        lim.append(L)
        sv = t["sv"][k]
        over.append(L is not None and sv >= L)
        strong.append(L is not None and sv >= L + R["margine_forte"])
        uc = ua = ub = False
        for sc, n30, n35, n40, zmin, zmax, smax, n30b in t["up"][k]:
            du = b.grado(zmax); cu = b.critici(zmax, sc)
            aperte = n30 - n30b
            if du >= 3:
                if aperte >= R["celle_min_sopra"]:
                    if cu: uc = True
                    else: ua = True
                elif n30 >= R["celle_min_sopra"]:
                    ub = True
            elif du == 2 and cu and n35 >= R["celle_min_sopra"] and aperte >= R["celle_min_sopra"]:
                ua = True
        up_core.append(uc); up_att.append(ua); up_bosco.append(ub)

    m = lambda fl: PASSO * sum(fl)
    Vt, Vs, Uc, Ua, Ub = m(over), m(strong), m(up_core), m(up_att), m(up_bosco)
    V3 = m([over[k] and D[k] == 3 for k in range(n)]); Vs3 = m([strong[k] and D[k] == 3 for k in range(n)])
    Vc12 = m([over[k] and D[k] in (1, 2) and bool(crit[k]) for k in range(n)])
    Vf12 = m([over[k] and D[k] in (1, 2) and not crit[k] for k in range(n)])
    Vs12 = Vs - Vs3
    Vc = V3 + Vc12; Vf = Vf12
    quattro = [k for k in range(n) if D[k] and D[k] >= 4]
    noti = [d for d in D if d]
    dmax, dmin = (max(noti), min(noti)) if noti else (None, None)

    oltre = [oltre_metodo(t, k, boll[reg[k]], R) if reg[k] in boll else [] for k in range(n)]
    creste = [oltre_metodo(t, k, boll[reg[k]], R, cresta=True) if reg[k] in boll else [] for k in range(n)]
    zone = [2 if oltre[k] else 1 if creste[k] or over[k] or up_core[k] or up_att[k] else 0 for k in range(n)]
    O12 = m([bool(oltre[k]) and D[k] in (1, 2) for k in range(n)]); O3 = m([bool(oltre[k]) and D[k] == 3 for k in range(n)])

    # tratti critici (per il motivo e per la scheda)
    segm = []
    for a, b_ in tratti_contigui(over):
        ks = [k for k in range(a, b_ + 1) if over[k]]
        segm.append({"da_m": a * PASSO, "lungo_m": (b_ - a + 1) * PASSO, "quota": [min(t["z"][a:b_ + 1]), max(t["z"][a:b_ + 1])],
                     "pend": max(t["sv"][k] for k in ks), "esp": esp_txt([t["a"][k] for k in ks if t["a"][k] is not None]),
                     "grado": max(D[k] for k in ks), "limite": min(lim[k] for k in ks),
                     "problemi": sorted({p for k in ks for p in crit[k]})})
    sopra = []
    for a, b_ in tratti_contigui([x or y for x, y in zip(up_core, up_att)]):
        ent = [e for k in range(a, b_ + 1) for e in t["up"][k]]
        if not ent:
            continue
        sopra.append({"da_m": a * PASSO, "lungo_m": (b_ - a + 1) * PASSO, "quota_traccia": [min(t["z"][a:b_ + 1]), max(t["z"][a:b_ + 1])],
                      "quota_pendii": [min(e[4] for e in ent), max(e[5] for e in ent)], "pend_max": max(e[6] for e in ent),
                      "ettari": round(sum(e[1] for e in ent) / 100, 1), "esp": esp_txt([e[0] for e in ent]),
                      "zona_critica": any(up_core[a:b_ + 1])})

    if not noti:
        colore = "senza bollettino"
    elif quattro:
        colore = "rosso"
    elif (V3 > R["rosso"]["p3_oltre_m"] or Vs3 > R["rosso"]["p3_forte_m"] or Uc > R["rosso"]["p3_sopra_critica_m"]
          or O3 > R["rosso"]["p3_metodo_m"] or O12 > R["rosso"]["p12_oltre_m"]):
        colore = "rosso"
    elif len(noti) < n:
        colore = "senza bollettino"
    elif (V3 > R["giallo"]["p3_oltre_m"] or Uc > R["giallo"]["p3_sopra_critica_m"] or Ua > R["giallo"]["sopra_attenzione_m"]
          or Vc12 > R["giallo"]["p12_oltre_critica_m"] or Vf12 > R["giallo"]["p12_oltre_fuori_m"] or Vs12 > R["giallo"]["p12_forte_m"]
          or O12 or O3 or any(creste)):
        colore = "giallo"
    else:
        colore = "verde"

    # motivo in chiaro
    bs = {reg[k]: boll[reg[k]] for k in range(n) if reg[k] in boll}
    b0 = boll.get(reg[0]) or (list(bs.values())[0] if bs else None)
    frasi = []
    if b0:
        if dmax == dmin:
            frasi.append(f"Pericolo {dmax} su tutta la gita")
        else:
            soglia = min(t["z"][k] for k in range(n) if D[k] == dmax)
            frasi.append(f"Pericolo {dmax} sopra {round(soglia, -1)} m circa, {dmin} sotto")
        pr = []
        for p in b0.problemi:
            if p["tipo"] in eaws.PROB_IT and p["tipo"] not in ("no_distinct_avalanche_problem", "favourable_situation"):
                q = (f" sopra {p['lo']} m" if p["lo"] else "") + (f" sotto {p['hi']} m" if p["hi"] else "")
                e = "tutte le esposizioni" if len(p["asp"]) in (0, 8) else esp_txt(p["asp"])
                pr.append(f"{eaws.PROB_IT[p['tipo']]} ({e}{q})")
        if pr:
            frasi.append("Problemi: " + "; ".join(dict.fromkeys(pr)))
    if quattro:
        frasi.append(f"Pericolo 4 tra {min(t['z'][k] for k in quattro)} e {max(t['z'][k] for k in quattro)} m: non si va")
    if segm:
        big = sorted(segm, key=lambda s: -s["lungo_m"])[:3]
        extra = [x for x in (f"{Vc} m in zona critica" if Vc else "", f"{Vs} m di almeno 5°" if Vs else "") if x]
        qt = lambda q: f"{q[0]} m" if q[1] - q[0] < 10 else f"{q[0]}-{q[1]} m"
        frasi.append(f"{Vt} m di traccia oltre il limite" + (f" ({', '.join(extra)})" if extra else "") + ": " + "; ".join(
            f"{s['lungo_m']} m fino a {s['pend']}° a {qt(s['quota'])} {s['esp']}"
            + (f" in zona {', '.join(eaws.PROB_IT[p] for p in s['problemi'])}" if s["problemi"] else "") for s in big))
    elif noti and not quattro:
        frasi.append("La traccia resta sotto il limite di pendenza" if O12 or O3 else "Nessun tratto oltre il limite di pendenza")
    if O3 and not quattro:
        frasi.append(f"{O3} m di traccia con pendii di almeno {R['oltre']['3']}° sulla traccia, accanto o sopra, con pericolo 3: oltre i limiti del metodo di riduzione")
    if any(creste) and not quattro:
        frasi.append(f"{m([bool(c) for c in creste])} m sul filo di cresta con fianchi di almeno {R['oltre']['3']}° più in basso: da valutare")
    if Uc:
        frasi.append(f"{Uc} m di traccia sotto pendii ripidi nella zona critica")
    if Ua:
        frasi.append(f"{Ua} m di traccia sotto pendii ripidi da tenere d'occhio")
    if Ub:
        frasi.append(f"{Ub} m di traccia sotto pendii ripidi boscati")
    if manca:
        frasi.append("Bollettino mancante per " + ", ".join(sorted(x or "zona senza microregione" for x in manca)))
    return {
        "colore": colore, "motivo": ". ".join(frasi) + ".", "grado_max": dmax, "grado_min": dmin,
        "oltre_m": Vt, "oltre_critica_m": Vc, "oltre_fuori_m": Vf, "forte_m": Vs, "sopra_critica_m": Uc, "sopra_attenzione_m": Ua, "sopra_bosco_m": Ub,
        "tratti_critici": segm, "pendii_sopra": sopra,
        "dove": dove(t, reg, boll, zone, oltre, over, [x or y for x, y in zip(up_core, up_att)], creste) if len(noti) == n else None,
        # per il profilo: quota e stato di ogni punto (0 ok, 1 oltre il limite, 2 oltre di 5°, 4 pericolo 4, - senza bollettino)
        "prof_z": t["z"],
        "prof_stato": "".join("-" if D[k] is None else "4" if D[k] >= 4 else "2" if strong[k] else "1" if over[k] else "0" for k in range(n)),
        "prof_sopra": "".join("2" if up_core[k] else "1" if up_att[k] else "0" for k in range(n)),
        "prof_zona": "".join(map(str, zone)),   # 0 dentro i limiti, 1 da valutare, 2 oltre
        "prof_grado": "".join(str(d or 0) for d in D),
        # per il cursore sul profilo: pendenza entro 20 m, esposizione, limite del giorno, perché il punto è colorato
        "prof_punto": [{"grado": D[k] or 0, "pend": t["sv"][k], "esp": t["a"][k], "lim": lim[k], "causa": causa(
            oltre[k] + creste[k], over[k], [e for e in t["up"][k] if e[1] - e[7] >= R["celle_min_sopra"]] if up_core[k] or up_att[k] else [])} for k in range(n)],
        "superamento": superamento((O12 + O3, V3, Uc), len(quattro) * PASSO, n, max((e[1] for o in oltre for e in o), default=0), R) if colore == "rosso" else None,
        "microregioni": [{"id": r, "nome": bs[r].nome, "fonte": bs[r].fonte} for r in bs] or [{"id": r} for r in dict.fromkeys(reg)],
        "punteggio": (5000 if quattro else 0) + 3 * V3 + Vc12 + Vf12 // 2 + 2 * Vs + 2 * Uc + Ua // 2,
    }


def alza(b):
    """lo stesso bollettino con il pericolo più alto di un grado: serve a dire quanto regge una gita nei giorni senza bollettino."""
    c = copy.copy(b)
    su = lambda g: min(5, g + 1) if g else g
    c.gradi = [{**x, "g": su(x["g"])} for x in b.gradi]
    c.problemi = [{**p, "g": su(p["g"])} for p in b.problemi]
    c.max = su(b.max)
    return c


def nevicata(b):
    """lo stesso bollettino dopo una grande nevicata: un grado in più e almeno pericolo 3 a tutte le quote, con neve fresca
    su tutte le esposizioni. È la "quantità critica di neve fresca" dell'opuscolo SLF "Attenzione valanghe!"."""
    c = alza(b)
    su = lambda g: max(3, g) if g else g
    c.gradi = [{**x, "g": su(x["g"])} for x in c.gradi]
    c.problemi = [{**p, "g": su(p["g"])} for p in c.problemi] + [
        {"tipo": "new_snow", "asp": [], "lo": None, "hi": None, "quando": "all_day", "g": None, "freq": None, "stab": None, "taglia": None}]
    c.max = max(3, c.max)
    return c


def tendenza(regione, boll):
    """tendenza ufficiale per il giorno dopo ("steady", "increasing", "decreasing"), se è una sola per la regione. SLF la scrive solo a parole."""
    T = {t.get("tendencyType") for k, b in boll.items() if eaws.regione_di(k) == regione for t in b.raw.get("tendency") or []}
    return T.pop() if len(T) == 1 else "varia" if T else None


def due_linee(v, d, boll, piu1, neve3):
    """una gita rossa sull'itinerario è gialla se la linea meno ripida entro 100 m (d) non è rossa e non ha tratti "oltre".
    Motivo, tappe e profilo restano quelli della linea dell'itinerario, che è quella disegnata sulla mappa."""
    if not d:
        return
    for campo, b in (("colore", boll), ("piu1", piu1), ("neve3", neve3)):
        if v[campo] != "rosso":
            continue
        w = valuta(d, d["reg"], b)
        if w["colore"] not in ("verde", "giallo") or w["dove"]["oltre"]:
            continue
        v[campo] = "giallo"
        if campo == "colore":
            v["due_linee"] = {"itinerario": "rosso", "dolce": w["colore"], "testo": w["dove"]["testo"],
                              "pts": d["pts"]}


def calcola(data, boll, manca, relazioni, stazioni, avvisi):
    """voto di tutte le gite del catalogo: dizionario pronto per la pagina."""
    cat = json.loads((eaws.DATI / "catalogo.json").read_text(encoding="utf-8"))
    escluse = json.loads((eaws.DATI / "escluse.json").read_text(encoding="utf-8"))   # gite tolte a mano: {gid: motivo}
    tratti = {t["gid"]: t for t in json.loads((eaws.DATI / "tratti.json").read_text(encoding="utf-8"))}
    # gite con una traccia presa da Gulliver: stanno in una cartella a parte, che si può cancellare senza toccare altro
    if (eaws.DATI / "gulliver").is_dir():
        cat += json.loads((eaws.DATI / "gulliver" / "catalogo.json").read_text(encoding="utf-8"))
        tratti |= {t["gid"]: t for t in json.loads((eaws.DATI / "gulliver" / "tratti.json").read_text(encoding="utf-8"))}
    cat = [g for g in cat if g["gid"] not in escluse]
    dolci = {t["gid"]: t for t in json.loads((eaws.DATI / "tratti_dolce.json").read_text(encoding="utf-8"))}
    T = [tratti[g["gid"]] for g in cat]
    for t in T:
        # traccia non pubblicabile: ci sono solo le misure. Per meteo, neve e mappa generale bastano cima e partenza ("capi")
        if "pts" not in t:
            (a, b) = t["capi"]
            t["pts"] = [a, [round((a[0] + b[0]) / 2, 5), round((a[1] + b[1]) / 2, 5)], b]
    rels, staz = neve.prepara_relazioni(relazioni), neve.prepara_stazioni(stazioni)
    mod = neve.modello([tuple(t["pts"][-1]) for t in T] + [tuple(t["pts"][len(t["pts"]) // 2]) for t in T], data)
    if all(x is None for x in mod):
        avvisi = avvisi + ["Modello meteo della neve non disponibile."]
    previsioni = meteo.leggi(T, data)
    if not previsioni:
        avvisi = avvisi + ["Previsioni meteo non disponibili."]
    piu1 = {k: alza(b) for k, b in boll.items()}
    neve3 = {k: nevicata(b) for k, b in boll.items()}
    out = []
    for i, (g, t) in enumerate(zip(cat, T)):
        v = valuta(t, t["reg"], boll)
        v["piu1"] = valuta(t, t["reg"], piu1)["colore"]
        v["neve3"] = valuta(t, t["reg"], neve3)["colore"]   # dopo una grande nevicata
        due_linee(v, dolci.get(g["gid"]), boll, piu1, neve3)
        v["cella"], v["pts"] = meteo.cella(*t["pts"][0]), t["pts"]
        v["neve"] = neve.stato(t, rels, data, eaws.microregione(*t["pts"][len(t["pts"]) // 2]), (mod[i], mod[len(T) + i]), staz)
        bosco = [b for b in t.get("b", []) if b is not None]
        v.update(g)
        v.update({"quota_cima": t["z"][0], "quota_fondo": t["z"][-1], "bosco_pct": round(sum(bosco) / len(bosco)) if bosco else None})
        out.append(v)
    ordine = {"verde": 0, "giallo": 1, "rosso": 2, "senza bollettino": 3}
    out.sort(key=lambda v: (ordine[v["colore"]], v["punteggio"]))
    roma = ZoneInfo("Europe/Rome")
    fonti = []
    for r in eaws.REGIONI:
        b = next((x for k, x in boll.items() if eaws.regione_di(k) == r), None)
        pub = None
        if b and b.pubblicato:
            pub = datetime.datetime.fromisoformat(b.pubblicato.replace("Z", "+00:00")).astimezone(roma).strftime("%d/%m alle %H:%M")
        fonti.append({"regione": r, "nome": eaws.NOMI[r], "pubblicato": pub, "tendenza": tendenza(r, boll)})
    print(data, dict(collections.Counter(v["colore"] for v in out)), dict(collections.Counter(v["neve"]["stato"] for v in out)))
    return {"data": data, "creato": datetime.datetime.now(roma).strftime("%d/%m/%Y alle %H:%M"), "regole": REGOLE,
            "bollettini_mancanti": [eaws.NOMI[r] for r in manca], "fonti": fonti, "avvisi": avvisi, "gite": out,
            "giorni": meteo.giorni(data), "meteo": previsioni,
            "relazioni": {"n": len(rels), "fonti": dict(collections.Counter(r["fonte"] for r in rels)),
                          "ultima": max((r["data"] for r in rels), default=None), "giorni": neve.GIORNI,
                          "stazioni": len(staz), "portage_ok": neve.PORTAGE_OK, "portage_max": neve.PORTAGE_MAX, "stima_km": neve.STIMA_KM}}
