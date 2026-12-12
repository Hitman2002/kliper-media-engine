# H2 — PostgreSQL named-volume perzistencija

Izvršeno 2026-12-12 nad jedinim Kliper PostgreSQL kontejnerom. `staging/smoke-db-recreate.sh` je proverio labelu projekta, mount `kliper-engine-staging_db_data::volume` na `/var/lib/postgresql` i `device=/srv/kliper-engine-staging/db`. Jedinstveni marker `infra21-b90c7891-4e69-4c6d-9e6b-4766655e029e` je upisan i pročitan pre zamene.

Wrapper `kliper-ctl.sh recreate-postgres` pozvao je `docker compose ... up -d --no-deps --no-build --force-recreate postgres`. **Nije** korišćen `down -v`. Novi kontejner je postao `healthy`, isti marker je pročitan, a mount/volume su ostali isti.

| Stanje | Kliper PostgreSQL container ID |
| --- | --- |
| Pre | `90e21e02ffa74698c892976e0ee9b44daa4539ba5ce7d3d51d12774eac7e550e` |
| Posle | `03746a7d88e5a67f9f5443de26ca1d42bb6bc972ccdc43b0f8d6821c8f620019` |

Host direktorijum `db/` je pre i posle imao numeričko vlasništvo `999:999`, mode `1777`; na hostu UID 999 odgovara postojećem nalogu, ali spoljašnji pristup blokira roditeljski `/srv/kliper-engine-staging` (`root:root`, `0750`). PostgreSQL data direktorijum ispod `db/18/docker` ima mode `0700`. Nismo menjali tuđe korisnike ili globalne dozvole. Ovo dokazuje named-volume persistence kroz novi kontejner, ali nije backup/restore test.

Posle završnog deploy sync-a ista proba je ponovljena da novi PostgreSQL kontejner preuzme `memswap_limit=2g`: ID `03746a7d88e5a67f9f5443de26ca1d42bb6bc972ccdc43b0f8d6821c8f620019` zamenjen je ID-om `4afd17c80bbe93825a0bf4cd19c711517e1fb5926cd65ab835a0f2d744f063a2`; jedinstveni marker `infra21-30f51382-cb5e-4f74-8726-11693d855539` je preživeo. Runtime Docker inspect zatim potvrđuje `Memory=2147483648` i `MemorySwap=2147483648` bajtova za PostgreSQL.
