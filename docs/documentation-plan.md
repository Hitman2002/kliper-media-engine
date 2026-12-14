# Plan dokumentacije i kriterijumi isporuke

Ovo je plan izrade vodiča. Postojeći tehnički izvori su [arhitektura](architecture.md), [odluke](decisions.md), [lokalni pipeline](local-media-pipeline.md) i [Zorin setup](zorin-development-setup.md). [Status](../PROJECT_STATUS.md) određuje šta danas radi. Uputstva za planirane funkcije označavaju se kao nacrt.

## Šta treba objaviti

| Dokument | Publika i sadržaj | Provera pre objave |
|---|---|---|
| User Guide | Operater prati signal, pokreće kanal i proverava Live i DVR reprodukciju. | Ponoviti postupak u stvarnoj podržanoj verziji. |
| Technical Documentation | Inženjer prati tok podataka, granice procesa, konfiguraciju, stanja i oporavak. | Uskladiti dijagrame sa kodom i odlukama. |
| Installation Guide | Preduslovi, instalacija, validacija, nadogradnja i uklanjanje za svako podržano okruženje. | Ponoviti na čistom sistemu. WSL označiti neproverenim do runtime testa. |
| Server Administration Guide | Identiteti, dozvole, mreže, izolacija, kvote, monitoring, backup i obnova. | Dokumentovati proveru granica pristupa i vraćanja podataka u izolovanom okruženju. |
| Streaming Protocols Guide | Za svaki smer navesti podržane protokole, portove, Caller/Listener, Stream ID, kašnjenje i reconnect. | Povezati svaki podržani slučaj sa [matricom](protocol-matrix.md) i testom. |
| DVR and Storage Guide | Životni ciklus sesije, lokacije, kvote, retencija, arhiva i HLS tokom upisa. | Proveriti izolaciju dve sesije, pun disk i oporavak. |
| REST API / OpenAPI | Verzije, autentikacija, šeme, primeri, greške i idempotentnost. | Pri implementaciji validirati OpenAPI i primere ugovornim testovima prema [predlogu API-ja](api-contract.md). |
| Troubleshooting | Simptom, bezbedna dijagnostika, očekivani rezultat, oporavak i eskalacija. | Reprodukovati kvar i dokazati oporavak bez uticaja na druge projekte. |
| Deployment i rollback | Preduslovi, provera verzije, granice izmene, health, prekid, povratak i provera podataka. | Testirati postupak u izolaciji. [Postojeći rollback](rollback.md) proveriti za konkretnu verziju. |

## Formati i održavanje

1. Čuvati izvor dijagrama u Mermaid formatu i verzionisani SVG uz njega. Prikazati kontekst, tok streama, procese i životni ciklus DVR sesije. Razlikovati trenutnu i ciljnu arhitekturu, regenerisati SVG i proveriti čitljivost.
2. Kada panel postoji, koristiti screenshotove stvarne verzije sa testnim podacima i opisnim alternativnim tekstom. Ukloniti identifikatore, privatne URL-ove i tajne.
3. Budući Help Center u panelu treba da koristi iste verzionisane vodiče, pretragu i veze iz odgovarajućih ekrana. Panel i Help Center su planirani.
4. Za podržane verzije generisati PDF priručnike iz istih izvora sa sadržajem, verzijom i datumom. Proveriti fontove, prelome, dijagrame i linkove.

## Uslov za svaki funkcionalni PR

Autor uz implementaciju menja pogođene vodiče, primere, konfiguraciju, dijagrame, ugovor i testove. Navodi verziju, ograničenja, bezbedan oporavak i izvršene provere. Ažurira status, roadmap i sledeći zadatak. Recenzent proverava relativne linkove, ponovljivost koraka, odsustvo tajni i usklađenost sa stvarnim ponašanjem. Ako neki dokument nije pogođen, dovoljno je objasniti zašto u PR-u. Funkcija je završena tek kada su pripadajuće izmene dokumentacije prihvaćene.

## Trajni standard kvaliteta koda

- Održavaj jednostavne, čitljive i modularne komponente sa jasnim odgovornostima, doslednim imenima i preglednom strukturom direktorijuma.
- Ponovo koristi postojeću logiku kada ugovor ostaje isti. Uvedi zavisnost ili apstrakciju kada rešava konkretan problem. Dokumentuj javne funkcije i interfejse.
- Koristi standardizovane logove bez tajni, predvidivu obradu grešaka, automatizovane provere kvaliteta u CI-ju i regresione testove za kritična ponašanja.
- Uz svaki relevantan novi izvorni fajl ažuriraj Source Code Reference i navigacioni indeks. Zabeleži putanju, namenu, odgovornosti, glavne funkcije ili javne interfejse, zavisnosti i pripadajuće testove.
- Očuvaj prihvaćeno streaming jezgro. Svaka optimizacija zahteva obrazloženje, relevantne testove, uporediva merenja pre i posle i dokaz očuvanog ponašanja. Stilske promene same ne opravdavaju refactoring prihvaćenog jezgra.

Održavaj [Source Code Reference](source-code-reference.md) i [navigacioni indeks](repository-index.md) u istom commitu ili PR-u kao implementaciju. [Roadmap](roadmap.md) beleži završnu reviziju i optimizaciju.
