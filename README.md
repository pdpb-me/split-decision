# Mappe offline

Le mappe offline delle 156 gite di split-decision, una per file `.mappa`. Il sito le prende da qui a ogni pubblicazione.

Si rifanno con gli script `strumenti/scarica_dati_mappe.py`, `strumenti/scarica_terreno.py` e `strumenti/mappe_offline.py` del ramo principale. Per non far crescere il repository, quando le mappe già presenti cambiano il ramo si riduce a un solo commit; le mappe di gite nuove si aggiungono con un commit in più, che pesa uguale.

Fonti: swisstopo, Regione Piemonte (CC BY 4.0), Regione autonoma Valle d'Aosta (CC BY 4.0), © OpenStreetMap contributors (ODbL), Camptocamp (CC BY-SA). Quelle usate in ogni mappa sono scritte nel file e nella pagina della mappa.

Ogni file contiene anche la traccia della gita. Le tracce delle uscite Camptocamp (CC BY-NC-ND 3.0) restano dei loro autori, citati nel file. Le 18 tracce prese da Gulliver non hanno una licenza libera e si tolgono su richiesta: l'elenco è in `dati/gulliver/` del ramo principale, e qui vanno cancellati i file `.mappa` con lo stesso nome.
