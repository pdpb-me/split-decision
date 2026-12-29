"""File GPX delle gite, da mettere su un orologio: uno per gita in _site/gpx/<gid>.gpx.

Tre casi, detti nel nome della traccia e nella nota della scheda perché sull'orologio la linea si segue davvero:
- uscita Camptocamp: la traccia intera dell'autore, salita e discesa (dati/uscite.json);
- altra traccia GPS: la linea del voto, dalla partenza alla meta;
- itinerario, rete swisstopo o linea ricostruita: linea indicativa, dalla partenza alla cima. Con "solo_discesa" nel catalogo
  (traversate che partono da un'altra valle) va dalla cima all'arrivo.
Niente file per le gite senza linea pubblicabile e per quelle con la traccia di Gulliver: la pagina manda all'originale.
"""
import json, re
from xml.sax.saxutils import escape, quoteattr

import eaws, neve

SITO = "https://pdpb-me.github.io/split-decision/"
LICENZE = {"CC BY-SA 3.0": "https://creativecommons.org/licenses/by-sa/3.0/", "CC BY-NC-ND 3.0": "https://creativecommons.org/licenses/by-nc-nd/3.0/"}


def uscite():
    f = eaws.DATI / "uscite.json"
    return json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}


def prepara(g, intere):
    """punti (lat, lon, quota) nell'ordine in cui si percorrono, nome per l'orologio e nota; None se il file non si può dare."""
    if g.get("senza_linea") or g.get("traccia_di"):
        return None
    nome, u = g["nome"].split(" / ")[0].strip(), g.get("uscita")
    intera = intere.get(g["gid"])
    if u and intera and intera["id"] == u["id"]:
        data = "/".join(reversed(u["data"].split("-")))
        p, fondo = intera["pts"], g["pts"][-1]
        altrove = f" Comincia a {p[0][2]} m, lontano dalla partenza indicata, e finisce a {p[-1][2]} m." if neve.km(p[0], fondo) > .3 else ""
        return p, nome, f"È la traccia registrata da {u['autore']} il {data}, salita e discesa.{altrove} Il voto guarda solo la linea disegnata sulla mappa."
    linea = [[*p, z] for p, z in zip(g["pts"], g["prof_z"])]   # dalla cima in giù
    if g["linea_fonte"] == "traccia GPS":
        return linea[::-1], nome, f"È una traccia registrata, solo la salita fino a {g['quota_cima']} m."
    scarto = "Non è una traccia registrata: può scostarsi anche di 50-100 m dal percorso vero."
    if g.get("solo_discesa"):
        return linea, nome + " (discesa, indicativa)", "Linea indicativa della sola discesa, dalla cima a valle. " + scarto
    return linea[::-1], nome + " (indicativa)", "Linea indicativa, dalla partenza alla cima. " + scarto


def fonte(g):
    """autore, licenza e link dell'originale."""
    if g.get("uscita"):
        return g["uscita"]["autore"], g["uscita"]["licenza"], f"https://www.camptocamp.org/outings/{g['uscita']['id']}"
    if g["linea_fonte"] == "rete swisstopo":
        return "swisstopo", None, "https://www.swisstopo.admin.ch"
    if g["linea_fonte"] == "traccia GPS":
        return "Split Decision", "CC BY-SA 3.0", SITO
    return "Camptocamp e contributori" + (", swisstopo" if g.get("linee_swisstopo") else ""), "CC BY-SA 3.0", g.get("c2c") or "https://www.camptocamp.org"


def scrivi(g, intere, cartella):
    """scrive il file e restituisce quello che serve alla pagina: nome del file scaricato e nota."""
    p = prepara(g, intere)
    if not p:
        return None
    punti, nome, nota = p
    autore, licenza, link = fonte(g)
    linee = [f"https://www.camptocamp.org/routes/{i}" for i in g.get("linee_c2c") or []]
    desc = " ".join(filter(None, [
        f"{g['nome']}{', ' + g['variante'] if g.get('variante') else ''}.", nota, *(f"Attenzione: {a}." for a in g["avvisi"]),
        f"Fonte: {autore}{' (' + licenza + ')' if licenza else ''}{', itinerari ' + ' '.join(linee) if linee else ''}.",
        "Il file non dice se la gita è nei limiti: guarda il voto del giorno, il bollettino e il terreno."]))
    copia = f"<copyright author={quoteattr(autore)}><license>{LICENZE[licenza]}</license></copyright>" if licenza else ""
    testo = "\n".join([
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<gpx version="1.1" creator="Split Decision" xmlns="http://www.topografix.com/GPX/1/1" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" xsi:schemaLocation="http://www.topografix.com/GPX/1/1 http://www.topografix.com/GPX/1/1/gpx.xsd">',
        f"<metadata><name>{escape(nome)}</name><desc>{escape(desc)}</desc><author><name>{escape(autore)}</name></author>{copia}<link href={quoteattr(link)}/><link href={quoteattr(SITO + '#gita-' + g['gid'])}/></metadata>",
        f"<trk><name>{escape(nome)}</name><desc>{escape(desc)}</desc><trkseg>",
        *(f'<trkpt lat="{a}" lon="{b}"><ele>{z}</ele></trkpt>' for a, b, z in punti),
        "</trkseg></trk>", "</gpx>", ""])
    (cartella / f"{g['gid']}.gpx").write_text(testo, encoding="utf-8")
    return {"file": re.sub(r"-\d+$", "", g["gid"]) + ".gpx", "nota": nota}
