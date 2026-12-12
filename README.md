# Kliper Media Engine — Phase 0

Tehnička osnova za samostalni streaming, ingest i DVR servis. Repozitorijum sadrži arhitektonski predlog, API i model podataka, lokalni SRT PoC i izolovani staging Compose. Kompletan Engine, panel i produkcioni deploy nisu implementirani.

## Lokalni PoC

Zahteva Python 3.11+ i FFmpeg/ffprobe sa `--enable-libsrt` u `PATH`. Test je proveravan na FFmpeg 9.0.2. Pokretanje:

```text
python -m unittest discover -s tests -v
```

PoC koristi isključivo `127.0.0.1`, privremeni UDP port i sintetički MPEG-TS signal. Matrica i ograničenja su u [docs/poc.md](docs/poc.md).

## INFRA-2.1 staging

Na zajedničkom serveru rade isključivo izolovani Kliper MediaMTX i PostgreSQL iz `staging/compose.smoke.yaml`. Aktuelni status, provereni testovi i ograničenja su u [docs/infra2.1-results.md](docs/infra2.1-results.md). Korenski Phase 0 Compose primer je uklonjen da se izbegne slučajno pokretanje drugačijih MediaMTX/PostgreSQL verzija. `staging/compose.yaml` je istorijski INFRA-1 plan sa DVR/GPU profilom i **ne koristi se za deployment**. Svim aktivnim staging operacijama upravlja `staging/kliper-ctl.sh`.
