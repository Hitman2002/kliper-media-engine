# PROXY-RENDITION-11 — N1–N6 (kandidat 3cd1857, lokalno, bez GitHub CI)

Pre (`before-3cd1857.log`): nova matrica `proxy/test_renditions_commit.py` na prethodnom kodu (3cd1857, sa minimalnim stubovima za nova imena): 42 neuspeha, 14 grešaka. Posle: 21/21 prolazi (`after-tests.log`: 132 testa CI liste i nove matrice, OK, 1 preskočen: `external legacy samples`, od ranije).

| Nalaz | Šta je bilo | Šta je sada |
|---|---|---|
| N1 | `.window` proveravan samo po tipu | verzija, identitet epohe, SHA-256 kanonskog sadržaja, tačna polja, jedan celi prozor u svim playlistama, master epohe, knjiga (`.ledger-<seq>`) sa hash-om i brojem; zastareo zapis odbijen kroz oznaku najviše sekvence (`.renditions.seq`); nevažeće stanje: nema objave u istoj epohi, oporavak povlači pogled |
| N2 | `lambda: _restore_text(current / WINDOW, old)` (late binding) i `_read_text` je grešku čitanja tumačio kao „nema fajla" | svi povratni pozivi vezuju bajtove (`o=old`), čitanje razlikuje nepostojanje od I/O greške, potvrda je poslednji korak pa se `.window` pre potvrde ne dira |
| N3 | povlačenje bez trajnog zapisa, oporavak je vraćao master | `.rend-withdrawing` (epoha + vreme) prvi; oporavak ga dovršava; zadržavanje od zapisanog vremena |
| N4 | `except OSError: pass` u oporavku | `RecoveryError`; servira se samo potvrđeno; idempotentno; čišćenje posle popravke, I/O greška čitanja zapisa ne povlači pogled |
| N5 | `serve` je čitao nove segmente i delimično zamenjene playliste | `serve` čita samo potvrđeni zapis (playlisti, master, alijasi iz zapisa; segment samo ako ga zapis navodi) |
| N6 | `_recover` brisao sve `*.part`/`*.tmp` u korenu sesije | samo `.rend-` imena; `index.tmp`, `private.m3u8.tmp`, `*.ts.tmp`, `*.part` ostaju |

Reprodukcije iz paketa PR47v8 (`after-reproductions.log`, `live.py` A2/B2 i ostale) prolaze; `cleanup-serialised.py` prolazi. Seed serije: 1–60 sekvencijalno, 100–160 konkurentno (pre poslednje izmene) i 200–240 oba (na završnom kodu) prolaze.
Namenski izmenjena tvrdnja jednog starog testa (`SafeReader`): podmetnut symlink na mirror `v.m3u8`/`master.m3u8` više ne daje `FileNotFoundError` nego potvrđeni tekst iz zapisa (nikad sadržaj izvan direktorijuma): jača garancija, isti cilj.
