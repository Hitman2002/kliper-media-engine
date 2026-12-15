# Phase 1B.1.1 · Control Plane Hardening

Osnova je `63aced2d7bb6e0fc1987cee8fab712e9b95429ff`. [Originalna nezavisna revizija](reviews/phase1b1-acceptance-2026-12-15.md) sačuvana je bez izmene posle provere poverljivih podataka. Nezavisno prihvatanje ove isporuke i odobrenje vlasnika prethode merge-u. Phase 1B.2 je planirana u [ADR-022](adr-phase1b2-supervisor.md).

| Nalaz | Status | Provera ili uslov |
|---|---|---|
| A1 · CI na integrisanom SHA-u | Rešeno | Channel Manager workflow ima push filter za ciljnu i izvornu granu. Stvarni integrisani run sledi posle odobrenog merge-a. |
| B1 · Delimični PUT resetuje polja | Rešeno | PATCH menja dostavljena polja, PUT zahteva puna javna polja. Caller rename, nullable polja, tajna, stale revizija i rollback testirani. |
| B2 · Desired state kroz konfiguraciju | Rešeno | POST/PUT/PATCH odbijaju polje. Migracija 002 postavlja stopped, čuva istorijski audit i povećava reviziju. Start/Stop/Restart ostaju 501. |
| B3 · CIDR i Caller politika | Rešeno za ovu fazu | Testirana IPv4 sintaksa, limit od 32, eksplicitni /0, bezbedan lokalni default i Caller politika. Provera stvarne DNS rezolucije i numerički handoff zahtev su ADR-a za budući supervisor. |
| B4 · Supervisor odluke | Dokumentovano | ADR definiše peer UID, dozvole, komande, dobijanje konfiguracije i ključa, procesni identitet, idempotentnost, oporavak i test izolacije devet drugih kanala. |
| C1 · Autentikacija i limit tela | Rešeno | ASGI i stvarni HTTP testovi za 401 pre čitanja, 413 za Content-Length i chunked, ASGI bez Content-Length i prekid prijema pri prekoračenju. Limit 16 KiB. |
| C2 · Rate limit, neuspešna autentikacija, javni docs i TLS | Otvoreno pre servera | Lokalni bind je loopback. Pre izlaganja definisati TLS, ograničenje stope i timeout-e, audit neuspele autentikacije i politiku pristupa dokumentaciji. |
| C3 · Zamena portova i deadlock | Rešeno za API pisce | Transakcioni advisory lock pre reda i indeksa. Dvanaest konkurentnih zamena daje 24 konflikta bez izmene revizije ili audita. Deadlock, lock timeout i serialization failure i dalje imaju zaseban 503 i Retry-After. |
| C4 · Oštećen red i traceback | Ublaženo | Tipizovana validacija daje redigovani 503. Lista je fail-closed dok se red ne popravi. Test uklanja obavezno polje iz reda. |
| C5 · Reproduktivne zavisnosti | Rešeno za CI platformu | Pydantic 2.14.4 je direktno pinovan. Runtime i test wheel hash lock-ovi provereni za Linux x86_64 i CPython 3.12. |
| C6 · Dodatne negativne regresije | Rešeno | Testovi obuhvataju 503, nevažeće verzije i rollback migracija, privatne fajlove i rollback audita. |
| C7 · Stvarna šema i arhitektonske odluke | Rešeno | Implementirani REST ugovor odvaja ciljne tabele, dokumentuje SQL/Fernet i razdvojena stanja. ER dijagram prikazuje novu kolonu. |
| C8 · Readiness, vezivanje šifrata i rotacija | Delimično rešeno | Ready proverava tačan checksum šeme i da ključ dešifruje sačuvane vrednosti. Testirana pogrešna verzija i ključ. Vezivanje šifrata za kanal i rotacija ključa ostaju pre servera. |
| C9 · Namenske DB uloge / audit privilegije | Otvoreno pre servera | Lokalno se koristi namenska izolovana baza. Produkcioni runtime, migrator i supervisor dobijaju odvojene uloge, audit bez UPDATE/DELETE privilegija. |
| C10 · Duplikati JSON ključeva i numerički bind_host | Delimično rešeno | Numerički bind_host daje 422. Parser kod duplikata ključeva koristi poslednju vrednost. Odbijanje duplih ključeva ostaje opciono. |
| C11 · Produkcioni slotovi i stvarna dostupnost portova | Otvoreno pre servera | Default je 10020–10029, lokalni testni opseg 12020–12029. Operator odobrava portove za okruženje, a supervisor proverava stvarni bind pre starta. |

Lokalno je prošlo 20/20 kontrolnih testova sa PostgreSQL 18.7 i 79/79 postojećih razvojnih testova, uz Ruff lint i format. [Vodič za API](phase1b1-api.md), [Installation](phase1b1-installation.md), [Troubleshooting](phase1b1-troubleshooting.md), [Source Code Reference](source-code-reference.md) i [indeks](repository-index.md) opisuju primenu.

Shared-server pilot ostaje blokiran. ADR je projektna odluka za lokalnu Phase 1B.2 koja zahteva zasebno odobrenje. Gateway, postojeće razvojne zaštite i istorijski dokazi zadržavaju testirane verzije.

## Prihvatanje kontrolnog sloja

Ciljana nezavisna revizija prihvata implementaciju na `25adeb0a21913d287f7cde3977cefaf9ff698298` uz uslove. Odobrenje vlasnika obuhvata dokumentacioni commit i običan merge, posle obe zelene provere na PR-u. Za nastavak je potreban zeleni Channel Manager i Gateway CI na stvarnom merge SHA-u. Sledeći korak je dizajn supervisora i njegova ciljana nezavisna potvrda. [Ciljana nezavisna revizija](reviews/phase1b1.1-acceptance-2026-12-15.md)

Migracija 002 postavlja postojeću nameru na stopped, menja reviziju i dopunjuje ACL. Povratak zahteva kompatibilan, proveren backup iz vremena pre migracije. Stari binar sa novom bazom nije bezbedan rollback. [Vodič za lokalnu instalaciju i rollback](phase1b1-installation.md)
