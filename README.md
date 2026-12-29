# Split Decision

Semaforo valanghe per gite scialpinistiche in giornata da Milano: ogni gita riceve un verde (dentro i limiti), un giallo (da valutare) o un rosso (oltre i limiti) incrociando il bollettino valanghe del giorno con pendenza, esposizione e quota di ogni tratto della traccia. Accanto al voto c'è lo stato della neve, dalle relazioni recenti e dalle stazioni.

**Il semaforo valanghe non sostituisce il bollettino ufficiale né la valutazione sul posto.** È un calcolo automatico su tracce approssimate e può sbagliare.

## Come funziona

GitHub Actions (`.github/workflows/aggiorna.yml`) ricalcola tutto da novembre a maggio, verso le 17:30, le 19:30 e le 8:30 ora italiana, e pubblica la pagina su GitHub Pages. Se il calcolo fallisce resta online l'ultima pagina, che mostra la data del bollettino e avvisa quando è passata.

- `planner/aggiorna.py`: sceglie la data, legge le fonti, scrive il sito in `_site/` e una riga per gita in `storico/`.
- `planner/eaws.py`: bollettini e microregioni.
- `planner/voto.py`: la regola del semaforo valanghe, che nel codice e in questo file si chiama anche voto; le soglie sono in `REGOLE`. Una gita rossa sulla linea dell'itinerario diventa gialla ("dipende dalla linea") se la linea meno ripida entro 100 m non è rossa e non ha tratti oltre i limiti; il verde lo dà solo la linea dell'itinerario.
- `planner/meteo.py`: previsioni per i cinque giorni dopo quello del bollettino. Per quei giorni il voto è provvisorio: parte dall'ultimo bollettino e, con almeno 10 cm di neve nuova o vento di almeno 50 km/h a 3000 m, usa un grado di pericolo in più; con almeno 30 cm niente verde. È una regola prudente scelta per questo sito, non una regola pubblicata.
- `planner/neve.py`, `relazioni.py`, `stazioni.py`: stato della neve.
- `planner/pagina.html`: il sito. Le viste (`#gite`, `#gita-<gid>/<giorno>`, `#preferite/<giorno>/<gid>/<gid>`, `#preferite` da sola per le proprie, `#ultime`, `#link`, `#come-si-legge`, `#fonti`) stanno nello stesso file e leggono `dati.json`. Il giorno sta nell'indirizzo perché il voto cambia da un giorno all'altro; i link senza giorno valgono ancora. Le preferite (al massimo cinque gite; nel codice si chiamano `rosa`, il primo nome, e i vecchi link `#rosa/…` valgono ancora) sono salvate solo nel browser: il link contiene già tutto, senza server. Nella scheda il profilo ha un cursore legato al punto sulla mappa: `aggiorna.py` scrive per ogni punto grado di pericolo (`cg`), pendenza (`cp`), esposizione (`ce`), limite del giorno (`cl`, posizione in `limiti`) e motivo del colore (`cc`, `cs`), presi dal punto messo peggio in 40 m. Il tempo di salita, pause comprese, è calcolato nella pagina: un'ora ogni 4 km o 400 m di dislivello, sommati (formula di Munter). I filtri sono descritti una volta sola, nell'elenco `FILTRI`: da lì vengono le voci, i conteggi e le etichette di quelli attivi. Una gita senza il dato non viene tolta, tranne nella difficoltà, che ha la voce "non indicata".
- `planner/manifest.webmanifest`: nome e icona per chi mette il sito nella schermata del telefono.
- `planner/mappe/`: immagini di fondo delle mappe (`fondo` e `rilievo` per quella con tutte le gite, una per ogni gita, `zona` per tutte le miniature), disegnate da `strumenti/mappe.py`. Si rifanno a mano quando cambia il catalogo; una gita senza immagine resta senza mappa. La miniatura nell'elenco e nelle preferite è un ritaglio di `zona.webp` (77 KB, una sola per tutte le gite) con il punto della gita, il paese più vicino e uno più noto: i nomi stanno in `PAESI`, nella pagina, e la carta si rifà con `strumenti/mappe.py --miniature`. Nella scheda della gita si vede la mappa offline, di cui la pagina scarica solo i riquadri che servono; l'immagine resta di riserva, se il file della mappa manca.
- `planner/offline/`: le mappe che si salvano sul telefono e si aprono senza rete, una per gita (`offline/#<gid>`), e l'elenco di quelle salvate. Le disegna a mano `strumenti/mappe_offline.py`, dopo `strumenti/scarica_terreno.py` e `strumenti/scarica_dati_mappe.py`. I file `.mappa` pesano circa 330 MB in tutto e stanno nel ramo `mappe-offline`; `pesi.json` dice quali gite ce l'hanno.
- Nel catalogo, per le traversate: `solo_discesa` (la linea misurata è solo la discesa, quindi niente tempo di salita), `punto_partenza` (dove si lascia l'auto, per tempi d'auto e parcheggio) e `giorni`, se ne servono più di uno.
- `planner/gpx.py`: i GPX per l'orologio, uno per gita in `_site/gpx/`, scritti a ogni calcolo. Per le uscite Camptocamp è la traccia intera dell'autore (`dati/uscite.json`), perché in `tratti.json` c'è quasi sempre la sola discesa; per le altre gite è la linea del voto, dalla partenza alla cima, con "indicativa" nel nome se non è una traccia registrata. Con `solo_discesa` nel catalogo (traversate che partono da un'altra valle) va dalla cima all'arrivo. Per le tracce di Gulliver non c'è un file: la pagina manda all'itinerario originale.
- `planner/leaflet/`: la libreria delle mappe, inclusa così com'è.
- `planner/logo/`: il logo (`logo.svg` con la scritta, `simbolo.svg` senza) e le icone per il telefono. Nella barra e nell'icona della scheda il simbolo è ridisegnato con fessura più larga, perché resti leggibile in piccolo.
- `dati/`: catalogo delle gite e terreno già misurato ogni 20 m di traccia: `tratti.json` per la linea dell'itinerario, `tratti_dolce.json` per la linea meno ripida entro 100 m.
- `strumenti/linee.py`: misura il terreno lungo una linea, cerca la linea meno ripida e porta in `tratti.json` la salita di un GPX (solo le coordinate). Si lancia a mano; servono numpy e rasterio. Con `verifica` rimisura le linee già in `tratti.json`: i punti sono salvati con 5 decimali, circa 1 m, quindi qualche punto cambia di poco e il voto è lo stesso in 340 casi su 342 (114 gite, 3 giorni).
- `strumenti/camptocamp.py`: porta in `tratti.json` la traccia di un'uscita Camptocamp o la linea di un itinerario, e scrive nel catalogo autore, data e licenza.
- `strumenti/tracce_uscite.py`: scarica in `dati/uscite.json` le tracce intere delle uscite Camptocamp del catalogo, senza orari. Si lancia a mano quando cambia un campo `uscita`.
- `strumenti/disegna.py`: disegna una linea da partenza a cima sul terreno e sui sentieri di OpenStreetMap, per una gita senza traccia libera. È una prova: nessuna gita del catalogo la usa. Su 25 gite con una traccia vera dà lo stesso colore in 81 confronti su 100 e un colore più ottimista in 16.
- `dati/gulliver/`: 18 gite la cui linea è una traccia presa da Gulliver, tenute a parte dal resto del catalogo. Stesso formato di `catalogo.json` e `tratti.json`; il voto le legge se la cartella esiste.
- `strumenti/auto.py`: stima i tempi d'auto d'inverno tra le partenze, e da Milano, e scrive `dati/auto.json`, usato dal Piano B e per i tempi da Milano mostrati nel sito (quelli del catalogo restano come confronto e per le gite che mancano). Parte dalle strade di OpenStreetMap e toglie quelle chiuse a gennaio; non conosce traffico, neve sulla strada e chiusure del giorno. Si lancia a mano quando cambia il catalogo (servono numpy, scipy e pyarrow): una gita che manca in `auto.json` resta senza Piano B. Sulle 80 gite di cui il catalogo ha il tempo da Milano calcolato con OSRM lo scarto è entro -5% e +8% in 8 casi su 10.
- `strumenti/parcheggi.py`: cerca su OpenStreetMap il parcheggio più vicino all'inizio di ogni traccia, su una strada aperta d'inverno, e scrive `dati/parcheggi.json`, usato dal pulsante "Parcheggio" della scheda. Usa la stessa cartella di `auto.py`; si lancia a mano quando cambia il catalogo.
- `dati/escluse.json`: gite tolte dal sito, con il motivo. I dati restano nel catalogo: per rimettere una gita basta cancellare la sua riga.

Le gite con `linea_fonte` "ricostruita" non avevano una traccia con licenza libera: la linea unisce itinerari Camptocamp vicini (`linee_c2c`) e la rete swisstopo, e può scostarsi dall'itinerario abituale. Con `linea_fonte` "traccia GPS" la linea è una traccia registrata sul posto: si ferma dove si è fermata la traccia (`sotto_cima`) e non ha la linea meno ripida. Se la traccia è di un'uscita Camptocamp, il campo `uscita` ne tiene numero, autore, data e licenza, e la pagina li mostra nella scheda (`strumenti/camptocamp.py`). Con `senza_linea` la traccia non si può pubblicare: in `tratti.json` la gita ha le misure ogni 20 m ma non i punti (`pts`), e al loro posto `capi`, cima e partenza presi come luoghi da OpenStreetMap e Camptocamp. La pagina dà profilo e voto, senza linea sulla mappa.

Per provarlo in locale serve solo Python 3.11 o più recente:

```
python3 planner/aggiorna.py              # oppure con una data: 2026-12-28
python3 -m http.server -d _site
```

## Fonti e licenze dei dati

| Dati | Fonte | Licenza |
|---|---|---|
| Itinerari e tracce (`dati/`) | [Camptocamp](https://www.camptocamp.org) e contributori; link per gita in `catalogo.json` | [CC BY-SA 3.0](https://creativecommons.org/licenses/by-sa/3.0/); valgono le stesse condizioni per `catalogo.json`, `tratti.json` e `tratti_dolce.json`. La linea di Mont Arp Vieille è una traccia GPS di chi cura il sito, pubblicata alle stesse condizioni |
| Tracce GPS delle gite con il campo `uscita` | uscite [Camptocamp](https://www.camptocamp.org): autore, data e numero dell'uscita in `catalogo.json`, link `https://www.camptocamp.org/outings/<numero>` | [CC BY-NC-ND 3.0](https://creativecommons.org/licenses/by-nc-nd/3.0/): i punti (`pts`) di queste gite restano dell'autore, si riusano solo così come sono, senza scopo commerciale, citando autore e link. Non passano sotto CC BY-SA. In `tratti.json` la traccia è ripresa ogni 20 m lungo la discesa (o la salita, se la discesa manca), senza spostarla; in `uscite.json` e nei GPX ci sono tutti i punti dell'autore, senza orari |
| Tracce delle gite in `dati/gulliver/` | tracce GPS allegate agli itinerari di [Gulliver](https://www.gulliver.it); link per gita nel campo `traccia_di` | nessuna licenza libera: restano di Gulliver e dei loro autori, che ne riservano il riuso. Qui ci sono solo le coordinate, riprese ogni 20 m. Non sono coperte dalla licenza degli altri dati e non vanno riusate. Si tolgono su richiesta: vedi `dati/gulliver/LEGGIMI.md` |
| Cima dell'Asnas (`senza_linea`) | misure fatte su un GPX della [Scuola Righini](https://www.scuolarighini.it) | il GPX non è pubblicato qui: ci sono solo pendenze, esposizioni e quote ogni 20 m, senza coordinate |
| Rete degli itinerari di sci, terreno | © swisstopo (swissALTI3D, swissALTIRegio) | dati aperti, con citazione della fonte |
| Terreno in Italia | [TINITALY 1.1](https://doi.org/10.13127/tinitaly/1.1), Tarquini e altri, INGV 2023 | CC BY 4.0 |
| Bosco | © ESA WorldCover 2021, dati Copernicus Sentinel modificati | CC BY 4.0 |
| Microregioni (`dati/eaws/`) | [EAWS](https://gitlab.com/eaws/eaws-regions) | CC0 |
| Bollettini e stazioni svizzere | [SLF](https://www.slf.ch) | CC BY 4.0 |
| Bollettini italiani | [AINEVA](https://bollettini.aineva.it) | CC BY 4.0 |
| Relazioni recenti | uscite Camptocamp | CC BY-NC-ND 3.0; si citano titolo, data e campi strutturati (quote, dislivello, esposizione, condizioni, valanghe) con il link, niente è salvato qui |
| Modello neve, previsioni | [Open-Meteo](https://open-meteo.com) (ICON-D2 per la neve al suolo) | CC BY 4.0, uso non commerciale |
| Rilievo delle mappe | [Terrain Tiles](https://registry.opendata.aws/terrain-tiles/) di Mapzen su AWS, da SRTM, GMTED2010 ed EU-DEM | con [citazione delle fonti](https://github.com/tilezen/joerd/blob/master/docs/attribution.md) |
| Mappe offline, terreno | © swisstopo (swissALTI3D 2 m, swissALTIRegio 10 m); [Regione Piemonte](https://www.geoportale.piemonte.it/geonetwork/srv/api/records/r_piemon:224de2ac-023e-441c-9ae0-ea493b217a8e), DTM ICE 2009-2011 a 5 m; dati estratti dal [Modello Digitale del Terreno (DTM) della Regione Autonoma Valle d'Aosta](https://geoportale.regione.vda.it/download/dtm/), 2005/2008; il resto TINITALY 1.1 e RGE ALTI (IGN). Tutto rielaborato su celle da 5 m | dati aperti con citazione della fonte (swisstopo, IGN); CC BY 4.0 (Piemonte, Valle d'Aosta, TINITALY) |
| Mappe offline, strade, sentieri, nomi | © [OpenStreetMap contributors](https://www.openstreetmap.org/copyright), estratto [Overture Maps](https://overturemaps.org) | ODbL 1.0 |
| Tempi d'auto (`dati/auto.json`) e parcheggi (`dati/parcheggi.json`) | calcolati su © [OpenStreetMap contributors](https://www.openstreetmap.org/copyright), estratto [Overture Maps](https://overturemaps.org) | ODbL 1.0 |
| Mappe offline, rifugi | Camptocamp | CC BY-SA 3.0 |
| Mappe (`planner/leaflet/`) | [Leaflet](https://leafletjs.com) 1.9.4 | BSD 2-Clause |
| Caratteri (`planner/font/`) | IBM Plex Sans | SIL OFL 1.1 |
