# Kliper Media Engine · Kontekst projekta

Kliper Media Engine je samostalni servis za prijem, upravljanje, monitoring, snimanje i distribuciju streamova. Glavna Kliper aplikacija je klijent. Ona jedina upravlja korisničkim video projektima, sečenjem, montažom i eksportom klipova.

## Granice sistema

- **Danas** lokalni native gateway prima SRT u Caller ili Listener režimu. Odvojeni writer-i hrane ograničeni MPEG-TS File Sink i MediaMTX za Live HLS preview. Statistika i health beleže stanje procesa, transport i bilans bajtova. File Sink služi testiranju prenosa.
- **Cilj** je samostalno upravljanje kanalima, portovima, procesima, ulaznim i izlaznim protokolima, signalom, snimanjem, lokacijama i arhivom. Planirani REST API i administrativni panel izdaće Live HLS URL kanala i DVR HLS URL sesije. Player treba da čita raniji sadržaj i tokom aktivnog snimanja. Reconnect označava prekid unutar sesije. Novi događaj dobija odvojene segmente i plejlistu.
- [Arhitektura](docs/architecture.md), [matrica protokola](docs/protocol-matrix.md), [API ugovor](docs/api-contract.md) i [odluke](docs/decisions.md) opisuju dizajn. Stepen realizacije proveri u [statusu](PROJECT_STATUS.md).

## Granica faza

[Phase 1A.3](docs/phase1a3-final-results.md) je nezavisno prihvaćena za lokalni profil. [Phase 1B](NEXT_TASK.md) ima uslovno odobrenje za Channel Manager i REST API. Osnova za implementaciju biće integrisani commit na `feature/local-media-pipeline` sa uspešnim CI-jem. API će posebno prikazivati nameru operatera, zatečeno stanje kanala i zdravlje procesa. Upravljanje korisničkim video projektima, clipping, montaža i eksport klipova pripadaju glavnoj Kliper aplikaciji.

## Nastavak na drugom računaru

Za svež klon koristi razvojnu granu eksplicitno. Autentikaciju obavi preko svog GitHub naloga, bez kopiranja tokena ili Docker markera.

```sh
git clone --branch feature/local-media-pipeline https://github.com/Hitman2002/kliper-media-engine.git
cd kliper-media-engine
git status --short --branch
git rev-parse HEAD
git worktree list
```

U postojećem klonu prvo pregledaj sve worktree direktorijume i lokalne izmene. Pokreni `git fetch origin`, pa uporedi HEAD sa `origin/feature/local-media-pipeline`. Ne prepisuj tuđi rad. Za novi zadatak koristi zasebnu granu sa proverenog integrisanog commita.

Pročitaj [status](PROJECT_STATUS.md), [sledeći zadatak](NEXT_TASK.md), [roadmap](docs/roadmap.md), [AGENTS.md](AGENTS.md) i [CLAUDE.md](CLAUDE.md). Za lokalni Linux prati [Zorin setup](docs/zorin-development-setup.md) i [lokalni pipeline](docs/local-media-pipeline.md). Pre Docker testova proveri lokalni Unix socket, identitet mašine i odsustvo serverskih resursa. Ne preuzimaj staru mrežu bez oznake vlasnika. Ne koristi zajednički server, staging, GPU ili Storage Box za lokalno merenje.

## Trajni standard kvaliteta koda

- Održavaj jednostavne, čitljive i modularne komponente sa jasnim odgovornostima, doslednim imenima i preglednom strukturom direktorijuma.
- Ponovo koristi postojeću logiku kada ugovor ostaje isti. Uvedi zavisnost ili apstrakciju kada rešava konkretan problem. Dokumentuj javne funkcije i interfejse.
- Koristi standardizovane logove bez tajni, predvidivu obradu grešaka, automatizovane provere kvaliteta u CI-ju i regresione testove za kritična ponašanja.
- Uz svaki relevantan novi izvorni fajl ažuriraj Source Code Reference i navigacioni indeks. Zabeleži putanju, namenu, odgovornosti, glavne funkcije ili javne interfejse, zavisnosti i pripadajuće testove.
- Očuvaj prihvaćeno streaming jezgro. Svaka optimizacija zahteva obrazloženje, relevantne testove, uporediva merenja pre i posle i dokaz očuvanog ponašanja. Stilske promene same ne opravdavaju refactoring prihvaćenog jezgra.

Održavaj [Source Code Reference](docs/source-code-reference.md) i [navigacioni indeks](docs/repository-index.md) u istom commitu ili PR-u kao implementaciju. [Roadmap](docs/roadmap.md) beleži završnu reviziju i optimizaciju.
