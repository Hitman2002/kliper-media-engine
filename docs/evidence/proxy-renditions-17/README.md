# PROXY-RENDITION-17 — dva nezavisna nalaza kandidata 0f6a144 (lokalno, bez GitHub CI)

Bez push-a, CI-ja, merge-a i deploymenta; arhitektura, TS algoritam i DVR nisu menjani.

| Nalaz | Uzrok | Ispravka |
|---|---|---|
| 1 evidencija pri oporavku | `Path.glob()` guta greške listanja (vraća delimičan/prazan spisak), pa `_recover` nije video `.ledger-2` i `_prune` je nastavio | `_listing()` nad `os.scandir` (greška se prijavljuje); `RecoveryError`; `_prune` prvo lista, tek onda briše; ista zamena u `_settle_epochs`, `_reap`, strays |
| 2 čitalac tokom zamene | `_retire` piše `.retired` pa briše `.retiring`, a `_was_committed` je gledao `.retired` pa `.retiring`: između dva pogleda nema nijedne oznake | provera `.retiring` pa `.retired` (uvek nađena bar jedna) |

Dokazi: `review16-before-0f6a144.log` (EIO/EACCES: success, URI se menja; međupogled `FileNotFoundError True`) i
`review16-after.log` (RecoveryError, `.ledger-2` ostaje, URI se ne menja, nema međupogleda). Novi testovi
`ListingsAndMarkers` (5): EIO/EACCES na listanju epohe, trake i korena (ništa se ne briše, ponavljanje bezbedno, URI
nepromenjen), `_reap` listanje, sva stanja oznaka, konkurentno čitanje između oznaka (nit + hook, deterministički),
nikad potvrđena epoha odbijena dok se `.view` nije pomerio. `mutations.log`: 3 mutacije, sve oborene.
Dokazne skripte: `verify.py` (povučen pogled i `RecoveryError` se prijavljuju umesto pada) i I4 u `transitions17.py`
(truje sve mirror fajlove i traži svaki kroz `serve`; ranija kontrola je trovala jedan fajl a tražila drugi).
