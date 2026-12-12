# Kliper Media Engine — Phase 0

Tehnička osnova za samostalni streaming, ingest i DVR servis. Ova faza sadrži arhitektonski predlog, API i model podataka, minimalni Compose primer i lokalni SRT PoC. Kompletan Engine, panel i produkcioni deploy nisu implementirani.

## Lokalni PoC

Zahteva Python 3.11+ i FFmpeg/ffprobe sa `--enable-libsrt` u `PATH`. Test je proveravan na FFmpeg 9.0.2. Pokretanje:

```text
python -m unittest discover -s tests -v
```

PoC koristi isključivo `127.0.0.1`, privremeni UDP port i sintetički MPEG-TS signal. Matrica i ograničenja su u [docs/poc.md](docs/poc.md).

## INFRA-1 staging foundation

Read-only nalazi i predlog izolovanog staging-a su u [docs/staging-deployment.md](docs/staging-deployment.md), [docs/resource-limits.md](docs/resource-limits.md), [docs/staging-smoke-tests.md](docs/staging-smoke-tests.md) i [docs/rollback.md](docs/rollback.md). `staging/compose.yaml` je statički proveren; na serveru ništa nije deployovano.
