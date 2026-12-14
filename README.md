# Kliper Media Engine

Kliper Media Engine je samostalni servis za prijem, upravljanje, monitoring, snimanje i distribuciju streamova.

## Ko je za šta odgovoran

| Oblast | Odgovornost Media Engine-a |
|---|---|
| Streamovi | Kanali i portovi, ulazni i izlazni protokoli, SRT Caller i Listener, upravljanje procesima, monitoring i statistika signala. |
| Reprodukcija | Live preview i generisanje Live HLS URL-a po kanalu i DVR HLS URL-a po sesiji snimanja. |
| Snimanje | Pokretanje i zaustavljanje DVR-a, izolacija sesija, upravljanje lokacijama snimanja, čuvanjem i arhivom. |
| Upravljanje | REST API i samostalni administrativni panel koji radi i bez glavne Kliper aplikacije. |

**Glavna Kliper aplikacija** koristi REST API i HLS URL-ove koje izdaje Engine. Ona je jedino mesto za izdvajanje klipova, sečenje videa, video editor, montažu, eksport klipova i korisničke video projekte.

Gledalac može da prati prenos preko Live plejliste. Cilj DVR-a je da tokom istog prenosa može da se vrati na ranije snimljen deo preko plejliste te sesije. Prelazak na drugi događaj na istom kanalu ne sme promeniti sadržaj prethodne DVR sesije.

## Trenutno stanje

[Phase 1A.2](docs/phase1a2-results.md) donosi lokalni SRT gateway, nezavisni testni File Sink i MediaMTX Sink, statistiku i Live HLS preview. Testni MPEG-TS fajl služi proveri prenosa. Sesijski DVR, generisanje URL-ova kroz REST API i samostalni panel su planirani. Phase 1A.2 je prihvaćena zaključno sa 1A.2.3. Lokalni test deset kanala čeka preflight.

Za nastavak rada pročitaj [kontekst](PROJECT_CONTEXT.md), [status](PROJECT_STATUS.md), [sledeći zadatak](NEXT_TASK.md) i [plan dokumentacije](docs/documentation-plan.md).

- [Lokalni pipeline](docs/local-media-pipeline.md) i [Zorin okruženje](docs/zorin-development-setup.md)
- [Arhitektura](docs/architecture.md), [predloženi API ugovor](docs/api-contract.md) i [razvojni plan](docs/roadmap.md)

## Lokalni PoC

Zahteva Python 3.11+ i FFmpeg/ffprobe sa `--enable-libsrt` u `PATH`. Test je proveravan na FFmpeg 9.0.2. Pokretanje:

```text
python -m unittest discover -s tests -v
```

PoC koristi isključivo `127.0.0.1`, privremeni UDP port i sintetički MPEG-TS signal. Matrica i ograničenja su u [docs/poc.md](docs/poc.md).

## INFRA-2.1 staging

Na zajedničkom serveru rade isključivo izolovani Kliper MediaMTX i PostgreSQL iz `staging/compose.smoke.yaml`. Aktuelni status, provereni testovi i ograničenja su u [docs/infra2.1-results.md](docs/infra2.1-results.md). Korenski Phase 0 Compose primer je uklonjen da se izbegne slučajno pokretanje drugačijih MediaMTX/PostgreSQL verzija. `staging/compose.yaml` je istorijski INFRA-1 plan sa DVR/GPU profilom i **ne koristi se za deployment**. Svim aktivnim staging operacijama upravlja `staging/kliper-ctl.sh`.
