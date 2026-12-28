# Gite con una traccia presa da Gulliver

Queste 18 gite hanno come linea la traccia GPS allegata al loro itinerario su [Gulliver](https://www.gulliver.it). Il link alla pagina di ogni itinerario è nel campo `traccia_di` di `catalogo.json` e nella scheda della gita sul sito.

- Delle tracce ci sono solo le coordinate, riprese ogni 20 m: niente orari, nomi, testi o foto.
- Le tracce restano di Gulliver e dei loro autori, che ne riservano il riuso. Non sono coperte dalla licenza CC BY-SA degli altri dati di `dati/` e non vanno riusate senza chiedere a loro.
- Sono qui per scelta di chi cura il sito, senza un'autorizzazione di Gulliver. Se Gulliver o un autore lo chiede, si tolgono.

## Per toglierle

Cancellare questa cartella: il voto e il sito tornano alle altre gite senza altri cambi. Restano da cancellare le immagini `planner/mappe/<gid>.webp` di queste gite e le loro righe in `planner/mappe/mappe.json`. La traccia è anche dentro le mappe offline: nel ramo `mappe-offline` vanno cancellati i file `<gid>.mappa` di queste gite, e le loro righe in `planner/offline/pesi.json`. Per una sola gita basta aggiungerla a `dati/escluse.json`, oppure toglierla dai due file di questa cartella.
