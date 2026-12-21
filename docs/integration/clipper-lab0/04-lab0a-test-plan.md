# 4. Izvršni plan LAB-0A: redosled, prihvatanje, prekid, čišćenje i preostale blokade

Plan, nije izvršen. Slot 01 je `stopped` tokom celog testa: **bez REST Start-a, bez izvora, bez markera.** LAB-0A ne zavisi od F2, F3, PR #23 ni paketa 3: šest ruta postoji u kodu koji je već instaliran u VM-u (paket 2, `aed40df`).

## Preostale blokade (sve moraju biti zatvorene, svaka posebnim odobrenjem)

| Blokada | Stanje |
|---|---|
| B1 nezavisna revizija PR #28 | otvoreno |
| B2 SEC-INC-LAB-1: lozinka gosta rotirana lokalno preko konzole | otvoreno, obavezno pre bilo kog mrežnog pristupa |
| B3 prihvaćen zaseban mrežni plan ([02](02-mreza-i-identiteti.md)) i odobren paket mrežne konfiguracije (kategorija C) sa `check/apply/rollback` | otvoreno, nema paketa |
| B4 odobren boot VM-a za LAB-0A, uz kopiju diska i hash pre | otvoreno |
| B5 Clipper strana poslala SHA-256 digest tokena kanalom koji vlasnik odredi | otvoreno |
| B6 PR11-GW-1, B2-LAB-1, N-1, PR #18 | ostaju otvoreni i odvojeni, ne blokiraju LAB-0A čitanje |

Dok je B3 otvorena, API ostaje na loopback-u i VM na `-nic none`.

## Redosled

| Korak | Radnja | Vrsta | Prihvatanje |
|---|---|---|---|
| P1 | Domaćin: slobodni TCP 18181 i UDP 11020–11029, `qemu-img check`, kopija i hash `lab01.qcow2` | A | portovi slobodni, kopija i hash zapisani |
| P2 | Boot gosta (odobren, sa mrežnim argv-om iz B3). Preflight 60 s, 13 očitavanja na 5 s, konzola | B | hashevi iz [01](01-build-i-artefakti.md), `AUTO_RECOVERY=False`, šest servisa active bez restarta, `ready`, `stopped`, zakup 0, 0 operacija, UDP 12020 slobodan |
| P3 | Konzola: dodati `clipper-lab0` (`monitor`) u `tokens.json`, restart samo `kliper-api` | C | API `ready`, samo taj unos dodat |
| P4 | Mrežne provere: gost ne vidi domaćina, 18181 sluša samo na 127.0.0.1, `ss -ltn` u gostu | B | sve tačno |
| 1 | `probe` jednom: preflight 200/200, UUID slota 01 iz odgovora, 40 provera | A (domaćin → API) | izlaz 0, `summary.json` `ok=true`, `missing=[]` |
| 2 | Polling 5 min na 5 s sa `monitor`: samo šest GET ruta | A | svi odgovori 200, verdikt stabilan, `age_seconds` ≤ 15 gde je `reliable`, `telemetry.available=false` |
| 3 | Pogrešan token jednom | A | 401 i Clipper prikazuje grešku čitanja, ne stanje kanala |
| 4 | Namerno zastarevanje: zaustaviti **samo** `kliper-supervisor` na ≥ 20 s | **C**, samo uz izričito odobrenje | `reliable=false`/`unknown`, Clipper prikazuje UNKNOWN/STALE, pa posle pokretanja ponovo OK. Bez odobrenja zastarelost se dokazuje samo testovima pravila |
| 5 | Posle: konzola: nema nove operacije ni snimka, zakup 0, `schema_migrations` isti, markeri odsutni | B | tačno |
| 6 | Zatvaranje pristupa po [kriterijumima 1.6](02-mreza-i-identiteti.md#16-kriterijumi-zatvaranja-laboratorijskog-pristupa) | C | sve (a) do (f) |

## Kriterijumi prekida (odmah, bez ponavljanja)

hash se ne poklapa ili `AUTO_RECOVERY` nije `False`; probe izlazi različito od 0; stabilni podaci se promene ili nastane operacija, snimak ili zakup; `monitor` dobije 403 na GET ili uspeh na mutaciju; token ili digest se nađe u izlazu, logu ili poruci; gateway nije `stopped` ili je UDP 12020 zauzet; pokušaj mreže izvan `127.0.0.1:18181`. Posle prekida: VM se gasi, izlaz se čuva, ništa se ne ponavlja bez novog odobrenja.

## Izvršeno ovde i planirano

Izvršeno lokalno (bez VM-a i gosta): `test_clipper_lab0a.py`, 23 testa nad pravom aplikacijom i PostgreSQL-om i nad skriptovanim Engine-om (zahtevi probe, neuspešni scenariji, tajne). Planirano, nije izvršeno: P1 do 6.
