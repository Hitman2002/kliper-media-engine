# Razvojni plan Kliper Media Engine-a

[Phase 1B.1.1](phase1b1.1-results.md) učvršćuje konfiguraciju, lifecycle granicu, Listener ACL, Caller politiku, ograničenje tela zahteva i integracioni CI. [ADR-022](adr-phase1b2-supervisor.md) prethodi stvarnim lifecycle operacijama.

## Trenutno stanje

- **Phase 1A.2, lokalno provereno.** Native SRT gateway, Caller i Listener, dva nezavisna izlaza, Live HLS preview preko MediaMTX-a, nadzor procesa i SRT statistika. [Rezultati](phase1a2-results.md) i [Zorin provere](zorin-development-setup.md) opisuju granice merenja. File Sink je testni izlaz.
- **Phase 1A.2.1–1A.2.3, završeno.** Prihvaćene su ispravke gateway-a, merenja i bezbednog upravljanja razvojnim resursima. [Završna revizija](reviews/phase1a2.3-final-review.md) i [status](../PROJECT_STATUS.md) beleže obim prihvatanja.
- **Phase 1A.3, APPROVED.** [Završni rezultat](phase1a3-final-results.md) potvrđuje deset SRT kanala sa File Sink-om i Live HLS-om tokom najmanje 60 minuta prema [kriterijumima 1A.3.3](phase1a3.md). [Phase 1A.3.2](phase1a3.2-results.md) zadržava FAIL. Zaseban budući test DVR kapaciteta zahteva sesijski DVR.
- **Shared-server pilot je blokiran.** Lokalni rezultat ne odobrava rad na serveru.
- **Dokumentacija je deo svake isporuke.** Primeni [plan dokumentacije](documentation-plan.md) u istom PR-u kao funkcionalnost.

## Planirani rad i kriterijumi prihvatanja

**Phase 1B · APPROVED WITH CONDITIONS.** Phase 1A.3 je integrisana sa zelenim CI-jem. [Phase 1B.1](phase1b1-results.md) donosi osnovu Channel Manager-a i REST API-ja. [Phase 1B.2](../NEXT_TASK.md) planira stvarni lifecycle gateway-a i telemetriju. Kontrolni sloj je integrisan u [PR #6](https://github.com/Hitman2002/kliper-media-engine/pull/6). Dizajn je uslovno prihvaćen. [DB osnova 1B.2.1](phase1b2.1-results.md) ima [ciljane ispravke](phase1b2.1-remediation-results.md). [Testni worker 1B.2.2](phase1b2.2-results.md) i ispravke su uslovno prihvaćeni i integrisani u PR #7. [Trajni runtime 1B.2.3](phase1b2.3-results.md) čeka nezavisni pregled. Laboratorija zahteva novu odluku vlasnika i potvrdu R-1 do R-3 i P-1 do P-4. [ADR-022](adr-phase1b2-supervisor.md) i [acceptance plan](phase1b2-acceptance-plan.md) određuju redosled. Plan obuhvata deset konfiguracija, validaciju portova i SRT parametara, perzistenciju, autentikaciju, pojedinačne komande, nadzor procesa, centralni health i Live HLS URL. Željeno i zatečeno stanje kanala i zdravlje procesa imaju odvojena polja. Namerni Stop ne sme aktivirati oporavak.

Za produkciju su otvoreni [serverski nalazi](../PROJECT_STATUS.md), kvote i retencija, TSan, WAN prekidi, duži testovi, različiti bitrate i video profili i više gledalaca po putanji.

| Oblast | Kako proveravamo rezultat |
|---|---|
| Kanali, portovi i procesi | Operater preko REST API-ja konfiguriše SRT Caller ili Listener, pokreće i zaustavlja stream i vidi stvarno stanje posle restarta. Konflikti portova se odbijaju. |
| Protokoli i monitoring | Za svaki podržani ulaz i izlaz provereni su prijem, distribucija i oporavak prema [matrici protokola](protocol-matrix.md). Operater vidi prisustvo signala, bitrate, gubitke i stanje svakog izlaza. |
| Live HLS | API vraća URL plejliste kanala. Ovlašćeni player prikazuje aktuelni signal bez potrebe da DVR bude uključen. |
| DVR i arhiva | Operater bira odobrenu lokaciju i politiku snimanja. Sesije imaju odvojene segmente. Proveravaju se kvote, čuvanje, oporavak i integritet arhive. |
| DVR HLS tokom prenosa | Dok snimanje traje, player sa URL-om sesije reprodukuje raniji deo i dobija nove završene segmente. Posle reconnect-a vidi označeni prekid. Sledeći događaj na istom kanalu ne menja prethodnu plejlistu. |
| Samostalni administrativni panel | Bez glavne Kliper aplikacije operater upravlja kanalima, procesima, izlazima, snimanjem i arhivom, prati statistiku i proverava Live i DVR reprodukciju. |
| Kapacitet | Posebno izmeriti dugotrajan rad deset kanala sa DVR-om i paralelnom reprodukcijom. Prihvaćeni test deset kanala pokriva File Sink i Live HLS. |

## Integracija sa glavnom Kliper aplikacijom

Glavna aplikacija koristi [REST API i Live/DVR HLS URL-ove](api-contract.md). Samo glavna aplikacija upravlja korisničkim video projektima i pruža video editor, sečenje, montažu, izdvajanje i eksport klipova. Te funkcije su van plana Media Engine-a.

## Trajni standard kvaliteta koda

- Održavaj jednostavne, čitljive i modularne komponente sa jasnim odgovornostima, doslednim imenima i preglednom strukturom direktorijuma.
- Ponovo koristi postojeću logiku kada ugovor ostaje isti. Uvedi zavisnost ili apstrakciju kada rešava konkretan problem. Dokumentuj javne funkcije i interfejse.
- Koristi standardizovane logove bez tajni, predvidivu obradu grešaka, automatizovane provere kvaliteta u CI-ju i regresione testove za kritična ponašanja.
- Uz svaki relevantan novi izvorni fajl ažuriraj Source Code Reference i navigacioni indeks. Zabeleži putanju, namenu, odgovornosti, glavne funkcije ili javne interfejse, zavisnosti i pripadajuće testove.
- Očuvaj prihvaćeno streaming jezgro. Svaka optimizacija zahteva obrazloženje, relevantne testove, uporediva merenja pre i posle i dokaz očuvanog ponašanja. Stilske promene same ne opravdavaju refactoring prihvaćenog jezgra.

Održavaj [Source Code Reference](source-code-reference.md) i [navigacioni indeks](repository-index.md) u istom commitu ili PR-u kao implementaciju. [Roadmap](roadmap.md) beleži završnu reviziju i optimizaciju.

## Završna faza · Code Quality, Architecture Audit, Refactoring, Performance Optimization & Technical Documentation

Posle funkcionalnog razvoja sprovesti nezavisnu reviziju celog izvornog koda, arhitekture i bezbednosti. Na osnovu nalaza ukloniti mrtav i nepotrebno dupliran kod i refaktorisati kompleksne module. Za optimizacije CPU-a, RAM-a, diska, mreže i baze zabeležiti profil opterećenja, početne vrednosti, cilj, uporediva merenja i regresione provere.

Dopuniti Source Code Reference, navigacioni indeks, dokumentaciju strukture i migracija baze, arhitektonske, procesne i sekvencijalne dijagrame i priručnike za korisnike, administratore i developere. Završiti regresione i performance testove i obezbediti nezavisno prihvatanje optimizovane verzije. Ova faza je planirana. Trenutna isporuka uvodi standard i primenjuje ga na novi kod.

## 16.12.2026 · Sledeća kontrolna tačka

PR #8 je integrisan u 1076155. [1B.2.4](phase1b2.4-results.md) uvodi kod za sistemski slot 01. Potrebna je nezavisna provera 005, brokera, authority, pripreme artefakata i paketa. Posebno zatvoriti ili formalno prihvatiti GW-SRT-1 pre izgradnje artefakta. Odobrenja za hipervizor, VM, promene u gostu, REST adapter i prvo paljenje su odvojena. Tek posle dokaza u gostu razmatrati proširenje na Caller i druge slotove. Shared-server pilot je blokiran.

## 16.12.2026 · 1B.2.5

[Rezultati](phase1b2.5-results.md). Sledeće: ciljana nezavisna revizija D-1–D-3, adaptera i artefakata, pa posebno odobrenje za jedan stvarni lab Start. Shared-server pilot blokiran.

### Posle ispravki PR #10

[Nezavisno ponavljanje](phase1b2.5-results.md#nezavisno-ponavljanje) → odluka o integraciji → posebno odobrena [instalacija i negativne OS probe](lab-installation.md) → odluke o gateway poreklu i GW-SRT-1 → zasebna saglasnost za Live slot 01. Shared-server pilot ostaje blokiran.

## Phase 2C

[Proxy Video](proxy-video.md) · [Python modul i testovi](../proxy/) · lokalno proverena CPU grana, DVR adapter i NVIDIA merenja ostaju otvoreni.

## Phase 2C.2

[Proxy 2.0](proxy-contract-v2.md) · Lokalno provereni odmotani PTS, restart, ograničeni ACK red i završni status. Sledi usaglašavanje sa DVR v2.

## QA-1.2 · Proxy referentni sadržaj

[Odobreni lokalni obim i kriterijumi](qa-1.2-proxy-content.md): stvarni CPU H.264 Proxy 2.0 nad svih deset prihvaćenih QA-1.1 izvora, source/half, obe audio trake, nezavisno semantičko poređenje i precizna originalna/Proxy PTS mapa. Poseban draft PR, nezavisna revizija pre integracije.

## RE-1.1 · Release manifest i inventar — završeno

PR #38 spojen merge commit-om `b7667e4` (24.12.2026), posle nezavisne revizije RE-1.8 (GO). Ovo nije odobrenje izdanja proizvoda: `stale_attestation` i `attestation_not_approved` ostaju. Sledeće: [paketi i offline distribucija](release/re2-plan.md).
