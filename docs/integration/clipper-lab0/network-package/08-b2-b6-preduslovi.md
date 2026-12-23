# 8. Operativni preduslovi B1–B6 i dokaz za zatvaranje

Stvarni LAB-0A je **NO-GO** dok B2–B6 nisu zatvoreni. B1 je zatvoren nezavisnim prihvatanjem implementacije PR #28 (SHA `7682f4e4c1a97125abeb3c16c3a1821155964603`); merge PR #28 ide posle integracije PR #35 ([PROJECT_STATUS](../../../../PROJECT_STATUS.md)). Ova tabela je **evidencija, ne potvrda**: nijedan od B2–B6 nije zatvoren.

| Preduslov | Šta znači | Ko odobrava | Dokaz potreban za zatvaranje | Stanje |
|---|---|---|---|---|
| **B1** | Nezavisno prihvatanje PR #28 | nezavisni pregled | izveštaj LAB3111 (GO za implementaciju); merge posle PR #35 i zelenog CI | implementacija prihvaćena; merge čeka PR #35 |
| **B2** | Rotacija laboratorijske lozinke gosta (SEC-INC-LAB-1), lokalno preko konzole, pre svake mreže | vlasnik | zapis vlasnika da je rotirana, vreme (`rotation.done_at_utc`), potvrda da je nova vrednost samo kod vlasnika; **bez ispisa lozinke i bez njenog hash-a u repozitorijumu**; `rotation.sec_inc_lab_1_done_before_network=true` i `done_at_utc < network_enabled_at_utc` u manifestu | otvoreno |
| **B3** | Prihvaćen zaseban mrežni plan i odobren paket check/apply/rollback | nezavisni pregled + vlasnik | nezavisan pregled ovog paketa (`rendered/SHA256SUMS` hash), pisano odobrenje primene sa referencom koja se upisuje u `LAB0A_APPROVAL_REF` | paket pripremljen, čeka pregled i odobrenje primene |
| **B4** | Odobren boot VM-a, kopija diska i hash | vlasnik | `qemu-img check` čist, kopija `lab01.qcow2` (putanja, ne sadržaj), `disk_sha256_before` u manifestu, pisano odobrenje boot-a | otvoreno |
| **B5** | Razmena SHA-256 digesta tokena monitor identiteta | Clipper (generiše), vlasnik (prima) | Clipper potvrđuje da je token generisan lokalno (0600) i da je poslat samo digest kanalom koji vlasnik odredi; `check token-entry` = 0; digest se nikad ne objavljuje u repozitorijumu/PR-u/komentaru | otvoreno |
| **B6** | Popunjen i potpisan zajednički manifest | oba tima | `check manifest` = 0 na popunjenom manifestu (hashevi instaliranog = očekivanom, Clipper commit/build/probe/konfiguracija, `id8`, rotacija pre mreže, prozor 60 min, oba potpisa) | otvoreno |

Dodatno pre termina (nisu B-kapije, ali su uslov): bilateralna potvrda predloženih kriterijuma 95 % OK i ≤ 2 uzastopna ne-OK (ili dogovor da se termin ocenjuje samo izmerenim vrednostima); dogovoren datum prozora; osiguran slobodan TCP 18181 i UDP 11020–11029 na domaćinu.
