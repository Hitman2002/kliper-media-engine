# Kliper Media Engine

Pre rada pročitaj redom [kontekst](PROJECT_CONTEXT.md), [trenutno stanje](PROJECT_STATUS.md), [sledeći zadatak](NEXT_TASK.md) i [razvojni plan](docs/roadmap.md). Proveri granu i SHA pre primene uputstava. Uz svaku funkcionalnost u istom PR-u ažuriraj [odgovarajuće vodiče](docs/documentation-plan.md), testove i status. Razdvoji implementirano, provereno i planirano.

Zajednička pravila za sve agente i saradnike su u [AGENTS.md](AGENTS.md). Prati isti opseg faze, bezbednosne granice, Git pravila i obavezu dokumentovanja testova. Tehnički izvor istine je `docs/`.

## Granice odgovornosti

Prati [razvojni plan](docs/roadmap.md) i [REST ugovor](docs/api-contract.md). Engine samostalno upravlja kanalima, portovima, procesima, protokolima ulaza i izlaza (uključujući SRT Caller i Listener), monitoringom signala, statistikom i Live preview-om. U njegov obim ulaze i DVR snimanje, lokacije snimanja, arhiva, REST API i sopstveni administrativni panel.

Engine izdaje Live HLS URL po kanalu i DVR HLS URL po sesiji. DVR mora omogućiti gledanje ranije snimljenih segmenata dok ista sesija još traje, bez mešanja sesija. Glavna Kliper aplikacija koristi REST API i te URL-ove. Samo ona upravlja korisničkim video projektima, video editorom, sečenjem, montažom, izdvajanjem i eksportom klipova. Ne implementiraj te funkcije u Engine-u.

## Mandatory shared server isolation

Korisnička politika izolacije u `AGENTS.md` ima prioritet nad drugim tehničkim pravilima projekta. Na zajedničkom serveru koristi samo naše resurse: Compose project `kliper-engine-staging`, root `/srv/kliper-engine-staging/`, sopstvene kontejnere, mreže, volumene i bazu. UDP 11020–11029 koristi samo ako su slobodni; prvi testovi ostaju na loopback ili kontrolisanoj privatnoj mreži.

Ne menjaj i ne restartuj tuđe servise, kontejnere, mreže, volumene, baze, konfiguracije ili podatke. Ne menjaj globalni Docker, daemon, OS, NVIDIA driver/Toolkit, RAID, particije, mount lokacije ili firewall; ne radi globalni prune i ne preuzimaj zauzet port. Biblioteke instaliraj samo u naše image-e. Test, update i rollback ograniči na naš projekt. Kod konflikta prilagodi naš projekt ili zaustavi rad i prijavi blokadu.

## Trajni standard kvaliteta koda

- Održavaj jednostavne, čitljive i modularne komponente sa jasnim odgovornostima, doslednim imenima i preglednom strukturom direktorijuma.
- Ponovo koristi postojeću logiku kada ugovor ostaje isti. Uvedi zavisnost ili apstrakciju kada rešava konkretan problem. Dokumentuj javne funkcije i interfejse.
- Koristi standardizovane logove bez tajni, predvidivu obradu grešaka, automatizovane provere kvaliteta u CI-ju i regresione testove za kritična ponašanja.
- Uz svaki relevantan novi izvorni fajl ažuriraj Source Code Reference i navigacioni indeks. Zabeleži putanju, namenu, odgovornosti, glavne funkcije ili javne interfejse, zavisnosti i pripadajuće testove.
- Očuvaj prihvaćeno streaming jezgro. Svaka optimizacija zahteva obrazloženje, relevantne testove, uporediva merenja pre i posle i dokaz očuvanog ponašanja. Stilske promene same ne opravdavaju refactoring prihvaćenog jezgra.

Održavaj [Source Code Reference](docs/source-code-reference.md) i [navigacioni indeks](docs/repository-index.md) u istom commitu ili PR-u kao implementaciju. [Roadmap](docs/roadmap.md) beleži završnu reviziju i optimizaciju.
