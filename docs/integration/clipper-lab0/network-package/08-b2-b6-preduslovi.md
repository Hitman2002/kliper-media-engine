# 8. Operativni preduslovi B1–B6 i dokaz za zatvaranje

Stvarni LAB-0A je **NO-GO** dok B2–B6 nisu zatvoreni. B1 je zatvoren nezavisnim prihvatanjem implementacije PR #28 (SHA `7682f4e4c1a97125abeb3c16c3a1821155964603`); PR #35 i PR #28 su spojeni (integracija `414c4d4`) ([PROJECT_STATUS](../../../../PROJECT_STATUS.md)). Ova tabela je **evidencija, ne potvrda**: nijedan od B2–B6 nije zatvoren.

| Preduslov | Šta znači | Ko odobrava | Dokaz potreban za zatvaranje | Stanje |
|---|---|---|---|---|
| **B1** | Nezavisno prihvatanje PR #28 | nezavisni pregled | izveštaj LAB3111 (GO za implementaciju); merge PR #28 u `414c4d4`, CI na SHA kandidata zelen (postgres tek posle ponavljanja, vidi [integracija](evidence/integration-pr28.md)) | zatvoren |
| **B2** | Rotacija laboratorijske lozinke gosta (SEC-INC-LAB-1), lokalno preko konzole, pre svake mreže | vlasnik | zapis vlasnika da je rotirana, vreme (`rotation.done_at_utc`), potvrda da je nova vrednost samo kod vlasnika; **bez ispisa lozinke i bez njenog hash-a u repozitorijumu**; `rotation.sec_inc_lab_1_done_before_network=true` i `done_at_utc < network_enabled_at_utc` u manifestu | otvoreno |
| **B3** | Prihvaćen zaseban mrežni plan i odobren paket check/apply/rollback | nezavisni pregled + vlasnik | nezavisan pregled tačnog git SHA (`package.git_commit`) i `PACKAGE-SHA256SUMS` (`package.inventory_sha256`), pisano odobrenje primene čija se referenca upisuje u `LAB0A_APPROVAL_REF` i u manifest (`package.approval_ref`), `LAB0A_PACKAGE_SHA` = SHA-256 `rendered/SHA256SUMS` | paket pripremljen, čeka pregled i odobrenje primene |
| **B4** | Odobren boot VM-a, kopija diska i hash | vlasnik | `qemu-img check` čist, kopija `lab01.qcow2` (putanja, ne sadržaj), `disk_sha256_before` u manifestu, pisano odobrenje boot-a | otvoreno |
| **B5** | Razmena SHA-256 digesta tokena monitor identiteta | Clipper (generiše), vlasnik (prima) | Clipper potvrđuje da je token generisan lokalno (0600) i da je poslat samo digest kanalom koji vlasnik odredi; `check token-entry` = 0; digest se nikad ne objavljuje u repozitorijumu/PR-u/komentaru | otvoreno |
| **B6** | Potpisana saglasnost (manifest u fazi `consent`) **pre** omogućavanja mreže | oba tima | `check manifest --stage draft` = 0, zatim oba potpisa vezana za SHA-256 sadržaja, potpisnici nezavisno potvrđeni, potpisano posle rotacije i pre početka prozora, `check manifest --stage consent` = 0. Mrežno vreme i zapisnik izvršenja nisu deo potpisa; upisuju se kasnije (`record`) | otvoreno |

Dodatno pre termina (nisu B-kapije, ali su uslov): bilateralna potvrda predloženih kriterijuma 95 % OK i ≤ 2 uzastopna ne-OK (ili dogovor da se termin ocenjuje samo izmerenim vrednostima); dogovoren datum prozora; osiguran slobodan TCP 18181 i UDP 11020–11029 na domaćinu.
