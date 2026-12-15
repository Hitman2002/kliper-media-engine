# Phase 1B.1 · Osnova Channel Manager-a

Phase 1A.3 integrisana je običnim merge commitom [21f7e8d463125d9815d7fbf09a48ea27946e66d8](https://github.com/Hitman2002/kliper-media-engine/commit/21f7e8d463125d9815d7fbf09a48ea27946e66d8). [GitHub CI integracije](https://github.com/Hitman2002/kliper-media-engine/actions/runs/49404842108) prošao je pre početka rada. Ostaju važeći nezavisni APPROVED i istorijski FAIL iz 1A.3.2.

## Isporuka

- FastAPI kontrolni servis sa Bearer autentikacijom, odvojenim pravima, verzionisanim REST rutama i OpenAPI-jem.
- PostgreSQL migracija sa proverom checksum-a, deset nezavisnih slotova, optimistične revizije konfiguracije, audit istorija i šifrovane passphrase vrednosti. Rezervacije porta i promene se commit-uju atomski.
- Liveness i readiness, konfiguracija i razlikovanje željenog stanja, zatečenog stanja i zdravlja procesa. Operacije gateway procesa imaju eksplicitan 501.
- Lokalni API nema pristup Docker-u. Plan komunikacije u 1B.2 koristi namenski supervisor preko lokalnog Unix socket-a sa OS autentikacijom i ograničenim dozvolama. Protokol prenosi samo tip akcije, stabilni ID kanala i reviziju. Supervisor proverava vlasništvo i dozvoljene akcije i direktno upravlja samo svojim procesima. Za tajne definisati odvojeno dostavljanje kroz privatne fajlove, bez tajni u argv-u ili statusu.
- Trajni standard održivosti, navigacioni indeks i Source Code Reference. Završna nezavisna revizija i optimizacija evidentirane su u roadmap-u.

## Provere

Lokalno je prošlo osam PostgreSQL/HTTP integracionih testova i svih 79 postojećih razvojnih testova. Proveren je stvarni restart API procesa i zasebnog PostgreSQL kontejnera, svih deset slotova, Caller/Listener i Stream ID validacija, konkurentna rezervacija porta, odbijanje zastarele revizije, autentikacija i uloge, redakcija odgovora i logova i očuvanje prethodne konfiguracije. Ruff proverava stil i format.

## Vodiči i dijagrami

- [API primeri](phase1b1-api.md) · [Ugovor](api-contract.md) · OpenAPI na `http://127.0.0.1:18081/openapi.json`
- [Installation](phase1b1-installation.md) · [Troubleshooting](phase1b1-troubleshooting.md)
- [Arhitektura Mermaid](diagrams/phase1b-control-plane.mmd) · [SVG](diagrams/phase1b-control-plane.svg) · [Dijagram baze](diagrams/phase1b-database.mmd)
- [Source Code Reference](source-code-reference.md) · [Indeks repozitorijuma](repository-index.md)

## Granice i sledeća podfaza

Nedostaju stvarno merenje i lifecycle gateway procesa. Izvršavanje, autorizovani supervisor protokol, deduplikacija komandi i usklađivanje desired/observed/health pripadaju 1B.2. Pokretanje procesa mora proveriti stvarnu dostupnost porta. Produkovno upravljanje ključevima, rotacija i backup/restore, TLS i odvojene DB uloge zahtevaju proveru pre deployment-a. Shared-server pilot ostaje blokiran.
