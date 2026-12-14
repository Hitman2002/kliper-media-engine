# Kliper Media Engine — razvojna pravila

Pre rada pročitaj redom [kontekst](PROJECT_CONTEXT.md), [trenutno stanje](PROJECT_STATUS.md), [sledeći zadatak](NEXT_TASK.md) i [razvojni plan](docs/roadmap.md). Proveri granu i SHA pre primene uputstava. Uz svaku funkcionalnost u istom PR-u ažuriraj [odgovarajuće vodiče](docs/documentation-plan.md), testove i status. Razdvoji implementirano, provereno i planirano.

Pročitaj `docs/architecture.md`, `docs/protocol-matrix.md`, `docs/api-contract.md` i `docs/decisions.md` pre promene ponašanja servisa. Ovaj repozitorijum je novi, samostalni Engine; ne menjaj Laravel produkciju.

- Radi na zasebnoj Git grani. Ne koristi produkcione pristupne podatke, privatne snimke ili produkcione portove u testovima.
- Svaka funkcija mora raditi bez Laravel aplikacije. Laravel je opcioni API klijent.
- Konfiguriši input, output i DVR odvojeno. Ne spajaj identitet kanala, eventa, assignment-a i recording session-a.
- Za SRT razlikuj lokalni bind port od udaljenog porta. Stream ID je odluka Caller strane; prazna vrednost nije putanja niti autentikacija.
- Aktivna konfiguracija prolazi validaciju konflikta portova, adresa i udaljenih destinacija. Tajne se ne loguju i ne ubacuju u shell komande.
- DVR segmenti moraju biti izolovani po session ID-u. Reconnect je prekid unutar sesije, ne nova sesija. Nikad ne preuzimaj segmente iz druge dodele.
- Pozivi za aktivaciju i snimanje moraju biti idempotentni. Razdvoji desired i observed state i dokumentuj ponašanje nakon restarta.
- Zavisnosti i kontejnerske slike pinuj na proverene verzije; digest zaključaj pre produkcionog deploy-a. Svaku pretpostavku o backend-u proveri dokumentacijom ili testom.
- Napiši samo ciljane testove koji potvrđuju ponašanje. U izveštaju jasno odvoji izvršene testove od planiranih i navedi ograničenja merenja.
- Ne dodaj frontend, cloud infrastrukturu ili nove servise dok ih konkretna faza ne zahteva.

## Granice proizvoda

- Engine samostalno upravlja kanalima, portovima, procesima i ulaznim i izlaznim protokolima, uključujući SRT Caller i Listener. Prati signal, statistiku i dostupnost Live preview-a.
- Engine upravlja DVR snimanjem, lokacijama snimanja i arhivom. Generiše Live HLS URL za kanal i DVR HLS URL za sesiju. Tokom aktivnog prenosa mora omogućiti reprodukciju ranije snimljenog sadržaja iste sesije.
- REST API i samostalni administrativni panel pripadaju Engine-u. Glavna Kliper aplikacija koristi API i dobijene HLS URL-ove. Engine mora raditi i kada ta aplikacija nije dostupna.
- Izdvajanje klipova (clipping), sečenje videa (cutting), video editor, montaža, eksport klipova i upravljanje korisničkim video projektima pripadaju isključivo glavnoj Kliper aplikaciji. Ne uvodi ih u Engine, njegove API rute, model baze, pozadinske poslove ili panel.
- Razlikuj ciljni obim od implementiranih mogućnosti prema [razvojnom planu](docs/roadmap.md). Za DVR proveri čitanje tokom upisa, oporavak posle prekida i izolaciju uzastopnih sesija na istom kanalu.

## Obavezna politika izolacije zajedničkog servera

Kliper Media Engine radi na zajedničkom serveru sa drugim aktivnim projektima. Ova korisnička politika ima prioritet nad drugim tehničkim instrukcijama projekta. Svi novi resursi moraju pripadati samo Compose projektu `kliper-engine-staging` pod `/srv/kliper-engine-staging/`. Testni UDP opseg je 11020–11029 samo kada su portovi slobodni; prvi testovi ostaju na loopback ili kontrolisanoj privatnoj mreži.

Dozvoljeno je kreirati i upravljati samo našim kontejnerima, mrežama, volumenima, bazom i direktorijumima; koristiti slobodne portove i postojeći GPU runtime kontrolisano; instalirati biblioteke samo u našim Docker image-ima; testirati, restartovati i ažurirati samo naše servise.

Zabranjeno je menjati, zaustavljati ili restartovati tuđe servise, aplikacije, konfiguracije, kontejnere, mreže, volumene, baze i podatke; menjati globalnu Docker konfiguraciju ili restartovati Docker daemon; ažurirati OS, NVIDIA driver ili CUDA Toolkit; menjati RAID, particije, mount lokacije ili globalni firewall; brisati postojeće fajlove, raditi globalni Docker prune ili preuzimati zauzete portove. Instalacija, ažuriranje i rollback moraju biti ograničeni na naš projekat. Postojeće resurse posmatraj samo radi konflikata i kapaciteta. Pri konfliktu prilagodi naš projekat; ako zadatak nije izvodljiv bez uticaja na druge, zaustavi operaciju i prijavi blokadu.

## Trajni standard kvaliteta koda

- Održavaj jednostavne, čitljive i modularne komponente sa jasnim odgovornostima, doslednim imenima i preglednom strukturom direktorijuma.
- Ponovo koristi postojeću logiku kada ugovor ostaje isti. Uvedi zavisnost ili apstrakciju kada rešava konkretan problem. Dokumentuj javne funkcije i interfejse.
- Koristi standardizovane logove bez tajni, predvidivu obradu grešaka, automatizovane provere kvaliteta u CI-ju i regresione testove za kritična ponašanja.
- Uz svaki relevantan novi izvorni fajl ažuriraj Source Code Reference i navigacioni indeks. Zabeleži putanju, namenu, odgovornosti, glavne funkcije ili javne interfejse, zavisnosti i pripadajuće testove.
- Očuvaj prihvaćeno streaming jezgro. Svaka optimizacija zahteva obrazloženje, relevantne testove, uporediva merenja pre i posle i dokaz očuvanog ponašanja. Stilske promene same ne opravdavaju refactoring prihvaćenog jezgra.

Održavaj [Source Code Reference](docs/source-code-reference.md) i [navigacioni indeks](docs/repository-index.md) u istom commitu ili PR-u kao implementaciju. [Roadmap](docs/roadmap.md) beleži završnu reviziju i optimizaciju.
