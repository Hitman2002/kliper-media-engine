# Phase 1B.2.3 · Trajni identitet u simulaciji

Osnova je [PR #7](https://github.com/Hitman2002/kliper-media-engine/pull/7), merge f43f324d59abe53842a4bac929e84cb2af7b562e. [Nezavisna revizija prethodne faze](reviews/phase1b2.2-acceptance-2026-12-15.md) prihvatila je B-1 do B-4. Ova isporuka čeka zasebnu reviziju.

[Mermaid](diagrams/phase1b23-runtime.mmd) · [SVG](diagrams/phase1b23-runtime.svg) · [Preuzimanje](diagrams/phase1b23-adoption.mmd) · [ER](diagrams/phase1b-database.mmd) · [REST](api-contract.md) · [Granice poverenja](adr-phase1b2-supervisor.md)

## Lokalni rezultati

Na zasebnom PostgreSQL 18.7 uz Python 3.12 prošlo je 67 kontrolnih i 79 razvojnih testova. Kontrolni skup sadrži 53 regresije, 12 [runtime provera](../control_plane/tests/test_runtime.py) i dve [statičke provere laboratorijskog paketa](../control_plane/tests/test_lab_review.py). Prvi prolaz je otkrio pogrešan boot identitet cilja pri Stop-u i gubitak orphaned pri ponovnom upisu. Ispravljeno uz očuvanje prethodnih testova. Ponoviti na novom označenom loopback klasteru po [CI postupku](../.github/workflows/control-plane-ci.yml). API komande i dalje vraćaju 501.

| Rizik | Dokaz i ograničenje |
|---|---|
| R-1 | Implementiran u simulaciji. test_new_interpreter_after_patch pokreće nov Python interpreter bez starih objekata i proverava identičan zapis slota. test_crash_after_manifest i test_crash_after_activation_then_patch pokrivaju obe granice pada. test_invalid_manifests_isolate_ten, test_parent_link_rejected i test_boot_and_stale_generation pokrivaju oštećenja, dozvole, linkove, generaciju, artefakt, boot i strani ID. test_recovery_uses_authorized_port potvrđuje staru konfiguraciju. |
| R-2 | Implementiran u 004. test_quarantine_restart_and_safe_stop proverava nestao manifest, novi worker i API, odbijene Start, Restart i recovery, zadržan port i siguran Stop tek uz povratak dokaza. test_upgrade_003_keeps_audit potvrđuje očuvanje audita i ponovljenu migraciju. |
| R-3 | Implementiran u statusu. test_stale_and_permissions, test_telemetry_ages_out i test_confirmed_stop_in_new_epoch proveravaju starost, redosled, prava i potvrđen izlazak. Poslednji uspeh i trenutno poverenje su odvojeni. Prag 15 s je lokalna pretpostavka. |
| R-4 | Otvoreno. [Ugovor](adr-phase1b2-supervisor.md#r-4) zahteva svežu odluku u brokeru. TOCTOU ostaje. |
| R-5 | Otvoreno. Stvarni sistemski backend i zajednički ugovorni testovi, dokaz cgroup-a i polkit ograničenja tek slede. |
| R-6 | Otvoreno pre pilota. Potrebno je izmeriti i ograničiti broj konekcija i trajanje upita i neaktivnih transakcija po ulozi. |

## Odluka

[Laboratorijski manifesti](../lab/review/README.md) su za pregled. [Plan jednog Listener-a](../NEXT_TASK.md) je uslovan. Testovi sa disk zapisima ne dokazuju ponašanje pri nestanku napajanja, stvarni bind, stvarni InvocationID, zaštitu od kompromitovanog servisnog UID-a ili OS izolaciju. OCI identitet konačne slike, ELF i rootfs hash i nezavisno odobrenje još nedostaju. VM, prvo paljenje i shared-server pilot ostaju NO-GO.

## Gateway CI dijagnostika · 15.12.2026.

Na istom SHA-u `8e353e5d2d3d82af3003a920afb1480506cfaabe` sačuvana su oba ishoda run-a 49611496278. Jednom je ponovljen samo neuspešni job, pre izmene bilo kog fajla. U odnosu na merge f43f324 nema promene u gateway/ ni u komandama workflow-a. Dodata je grana za push.

| Pokušaj | Integracioni skup | Dalji koraci |
|---|---|---|
| [1 · FAIL](https://github.com/Hitman2002/kliper-media-engine/actions/runs/49611496278/job/152781762319) · [izvod](evidence/phase1b2.3-gateway-ci/job1.json) | 62 otkrivena, 51 uspešan, 1 pad, 10 zahteva testnu sliku | Koraci 11–18 preskočeni |
| [2 · PASS](https://github.com/Hitman2002/kliper-media-engine/actions/runs/49611496278/job/152852246311) · [izvod](evidence/phase1b2.3-gateway-ci/job2.json) | 52 uspešna na osnovnoj slici, svih 10 preostalih potvrđeno po imenu na slici sa testnim hook-ovima | Svih osam koraka prošlo. Dodatno 17 izvršavanja sa hook-ovima (1 + 8 + 8) i 30 pod ASan/UBSan (8 + 8 + 1 + 1 + 1 + 11). Brojevi se preklapaju. |

**Uzrok prvog pada ostaje nepotvrđen.** Na [liniji 577](https://github.com/Hitman2002/kliper-media-engine/blob/8e353e5d2d3d82af3003a920afb1480506cfaabe/gateway/tests/test_gateway.py#L577) prvi red posle strip bio je prazan. Nije moguće razlikovati EOF od praznog reda. Izlazni kod 1 u logu pripada testnom koraku. Stderr, izlazni kod Docker klijenta, režim i iteracija nisu zabeleženi. Upozorenja o nezatvorenim pipe-ovima posle pada ne utvrđuju razlog izlaska.

Dockerfile.peer gradi /peer i /race sa Alpine 3.20.3 i libsrt 1.5.3-r0. Test bira /race preko --entrypoint. Ista slika je neposredno pre pada prošla 100 sinhronizovanih pokušaja. U race.c pre puts i fflush postoje izlazi 2 (argumenti, režim, razrešavanje gateway) i 3 (SRT inicijalizacija, socket, TRANSTYPE, SNDSYN za abort). Moguć je i raniji neuspeh Docker pokretanja. Čekanje barijere (4), povezivanje (10) i slanje (11 za send) dolaze tek posle ready. Log ne dokazuje DNS kvar, problem SRT-a ili regresiju streaming jezgra.

[Pregled prethodnih 45 izvršavanja](evidence/phase1b2.3-gateway-ci/history.tsv) daje 36 uspeha ovog testa, osam bez zabeleženog testa i jedan [drugačiji pad](https://github.com/Hitman2002/kliper-media-engine/actions/runs/49103511713) pri završnoj proveri received_bytes (0 umesto više od 10000). Nema prethodne iste greške u pregledanim logovima.

Posle pokušaja 2, izolovani commit `dde8cc31864a55be19e5e1151319a7e9d3c8cb74` dodaje oznaku neuspelog koraka u gateway/tests/race.c i ograničeni ispis režima, indeksa od nule, slike, izlaznog koda, stdout i stderr u gateway/tests/test_gateway.py. Samo posle neuspele provere reda prikupljaju se dodatni podaci. Sintetički izlazi 2, 3 i 125 zadržali su pad i prikazali kontekst. To nisu reprodukcije originalnog uzroka. Oba režima i po deset pokušaja, barijera, assertions i postojeći rokovi za uspešnu putanju ostaju isti. Bez automatskog ponavljanja ili izmene jezgra.

**Odluka za pregled.** Posle oba zelena workflow-a na završnom dokumentacionom SHA-u grana je spremna za nezavisnu reviziju. Uzrok ostaje otvoren. Pri ponavljanju prvo sačuvati nove detalje. Merge i provisioning ostaju blokirani.

## Granice prihvatanja na 69055a3

[Nezavisna revizija](reviews/phase1b2.3-acceptance-2026-12-15.md) prihvata simulaciju uz uslove.

- G-1. Promena boot ID-a, gubitak manifesta ili prekid pre njegove objave mogu trajno zadržati karantin i rezervaciju porta. Potrebna je auditovana potvrda praznog slota.
- G-2. Dokaz za Stop proverava worker. U 004 supervisor može direktno pozvati finish_operation sa pozitivnim ishodom i osloboditi lease i karantin bez nezavisnog dokaza.
- G-3. Posle 15 s i zaustavljeni kanal bez novog opažanja postaje unknown. Prag pretpostavlja tri ciklusa od 5 s. Periodični servis još ne postoji. Proveriti i skok sata unazad.
- P-2 zahteva ispravke dozvola, identiteta i zavisnosti iz [laboratorijskog plana](../lab/review/README.md). GW-FLAKE-1 ostaje otvoren.

## GW-FLAKE-1 · Izbor IPv4 adrese za /race

[Push na d729816](https://github.com/Hitman2002/kliper-media-engine/actions/runs/49654921943/job/152937527441) je pao pre ready u abort iteraciji 9 (brojanje od nule). Peer je prijavio getaddrinfo(gateway) Try again i kod 2. [PR provera](https://github.com/Hitman2002/kliper-media-engine/actions/runs/49654933033) prošla je zasebno. Nije utvrđeno zašto je Docker DNS privremeno zakazao. Za stariji FAIL na 8e353e5 nema potvrde istog uzroka.

Na `e7a686db27092cffa1350ebfa00d8221ec024552` oba testa koriste Docker ID iz privatnog cidfile-a, tačno ime, aktivno stanje i ID sopstvene mreže. /race prihvata samo numerički IPv4. Završni FFmpeg koristi isti endpoint. Ostali senderi zadržavaju hostname. Nema naknadnog DNS pokušaja, promena barijere, rokova ili očekivanih kodova.

[Lokalni dokazi](evidence/phase1b2.3-gateway-ci/gw-flake-1.json) sadrže redigovane izvode i SHA-256 originalnih logova. Dva negativna testa su prošla, uključujući stvarni neuspešni connect na susednom portu. Od pet unapred zadatih uzastopnih izvršavanja oporavka prvo je palo posle ready i barijere. Kod 10 umesto 0 u disconnect označava neuspešan srt_connect. Indeks i razlog odbijanja nisu zabeleženi. Naredna četiri prošla su uključujući audio i video. Svih 100 sinhronizovanih A/B pokušaja prošlo je sa kodovima [0,10] i bez mešanja sadržaja. Privremeni opt-in opozvan. Stanje kontejnera pre i posle je jednako.

**Odluka** · Zavisnost od DNS-a na ovim putanjama uklonjena. Stabilnost pet uzastopnih testova nije potvrđena. Posebno ispitati SRT pad. Za integraciju se čekaju ciljana revizija i odobrenje vlasnika.

## GW-SRT-1 · Otvoreno, APPROVED WITH CONDITIONS za Git i razvoj

[Završna revizija, §8–9](reviews/gwflake1-acceptance-2026-12-16.md) prihvata GW-FLAKE-1 i jezgro. [Evidencija](evidence/phase1b2.3-gateway-ci/gw-srt-1.json) čuva SHA-256 po broju izvršavanja od 1. Codex 4/5, Claude original 20/20 i instrumentisano 10/10, ukupno lokalno 34/35. Claude je potvrdio oporavak, video i audio u 30/30. Na 190 instrumentisanih prelaza nije zabeleženo odbijanje. Razmak peer-ova 127–153 ms, connect (go→exit) 97–137 ms. Na a1d6f66 četiri uspešna CI workflow-a, od kojih dva Gateway. Uzrok originalnog disconnect koda 10 nije potvrđen. Nije reprodukovan u kampanji. source_busy je samo hipoteza.

Neuspešan blokirajući connect sada beleži SRT kod, tekst i razlog odbijanja pre zatvaranja. Neizmenjeni abort koristi neblokirajući poziv. Pri ponavljanju zaustaviti prolaz kroz kontrolnu tačku i sačuvati dijagnostiku za instrumentisanu kampanju. Pre izgradnje artefakta za prvi Start nalaz mora biti zatvoren ili posebno formalno prihvaćen.
