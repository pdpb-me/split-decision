# Split Decision

Voto valanghe per gite scialpinistiche in giornata da Milano: ogni gita riceve un verde, un giallo o un rosso incrociando il bollettino valanghe del giorno con pendenza, esposizione e quota di ogni tratto della traccia. Accanto al voto c'è lo stato della neve, dalle relazioni recenti e dalle stazioni.

**Il voto non sostituisce il bollettino ufficiale né la valutazione sul posto.** È un calcolo automatico su tracce approssimate e può sbagliare.

## Come funziona

GitHub Actions (`.github/workflows/aggiorna.yml`) ricalcola tutto da novembre a maggio, verso le 17:30, le 19:30 e le 8:30 ora italiana, e pubblica la pagina su GitHub Pages. Se il calcolo fallisce resta online l'ultima pagina, che mostra la data del bollettino e avvisa quando è passata.

- `planner/aggiorna.py`: sceglie la data, legge le fonti, scrive il sito in `_site/` e una riga per gita in `storico/`.
- `planner/eaws.py`: bollettini e microregioni.
- `planner/voto.py`: la regola del voto; le soglie sono in `REGOLE`.
- `planner/neve.py`, `relazioni.py`, `stazioni.py`: stato della neve.
- `planner/pagina.html`: il sito. Le viste (`#gite`, `#gita-<gid>`, `#come-si-legge`, `#fonti`) stanno nello stesso file e leggono `dati.json`.
- `dati/`: catalogo delle gite e terreno già misurato ogni 20 m di traccia.

Le gite con `linea_fonte` "ricostruita" non avevano una traccia con licenza libera: la linea unisce itinerari Camptocamp vicini (`linee_c2c`) e la rete swisstopo, e può scostarsi dall'itinerario abituale.

Per provarlo in locale serve solo Python 3.11 o più recente:

```
python3 planner/aggiorna.py              # oppure con una data: 2026-12-28
python3 -m http.server -d _site
```

## Fonti e licenze dei dati

| Dati | Fonte | Licenza |
|---|---|---|
| Itinerari e tracce (`dati/`) | [Camptocamp](https://www.camptocamp.org) e contributori; link per gita in `catalogo.json` | [CC BY-SA 3.0](https://creativecommons.org/licenses/by-sa/3.0/); valgono le stesse condizioni per `catalogo.json` e `tratti.json` |
| Rete degli itinerari di sci, terreno | © swisstopo (swissALTI3D, swissALTIRegio) | dati aperti, con citazione della fonte |
| Terreno in Italia | [TINITALY 1.1](https://doi.org/10.13127/tinitaly/1.1), Tarquini e altri, INGV 2023 | CC BY 4.0 |
| Bosco | © ESA WorldCover 2021, dati Copernicus Sentinel modificati | CC BY 4.0 |
| Microregioni (`dati/eaws/`) | [EAWS](https://gitlab.com/eaws/eaws-regions) | CC0 |
| Bollettini e stazioni svizzere | [SLF](https://www.slf.ch) | CC BY 4.0 |
| Bollettini italiani | [AINEVA](https://bollettini.aineva.it) | CC BY 4.0 |
| Relazioni recenti | uscite Camptocamp | CC BY-NC-ND 3.0; si citano titolo, data e quota neve con il link, niente è salvato qui |
| Modello neve | [Open-Meteo](https://open-meteo.com), ICON-D2 | CC BY 4.0, uso non commerciale |
| Caratteri (`planner/font/`) | Barlow Condensed, IBM Plex | SIL OFL 1.1 |
