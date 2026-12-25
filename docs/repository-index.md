# Navigacioni indeks repozitorijuma

| Gde | Šta se nalazi | Početna tačka |
|---|---|---|
| Koren | Kontekst, status i naredni zadatak | [Kontekst](../PROJECT_CONTEXT.md) · [Status](../PROJECT_STATUS.md) · [NEXT_TASK](../NEXT_TASK.md) |
| `control_plane/` | FastAPI, PostgreSQL migracije, autentikacija i API testovi | [Source Code Reference](source-code-reference.md) |
| `frontend/` | Administratorski web panel | [Dokumentacija panela](admin-frontend.md), [API ugovor](admin-frontend-api-contract.md) · [Playback pouzdanost 2D.2](admin-frontend.md#phase-2d2--pouzdanost-playbacka) |
| `gateway/` | Prihvaćeni native SRT gateway i njegove regresije | [Gateway](../gateway/) · [Lokalni pipeline](local-media-pipeline.md) |
| `gateway/tests/` | SRT trke, oporavak i izbor adrese | [GW-FLAKE-1](source-code-reference.md#gw-flake-1--adresa-testnog-peer-a) · [Dijagnostika CI pada](gateway-ci-diagnostics.md) · [Ispravke D1/D2](evidence/gateway-ci-diagnostics-corrections/after-fixed-module.txt) · [Oporavak Listener-a](gateway-listener-recovery.md) · [Stabilnost testa peer_gone](gateway-peer-gone-test-stability.md) · [Linger sintetičkog pošiljaoca](gateway-sender-linger.md) · [Konačno stanje Gateway Reliability faze](gateway-reliability-final-state.md) · [GATEWAY-SEC-1 libsrt](gateway-sec-1-libsrt.md) |
| `dev/` | Zaštite lokalnog Docker-a i soak harness | [Operativni vodič 1A.3](phase1a3.md) |
| `docs/` | API ugovor, arhitektura, odluke, vodiči i roadmap | [API ugovor](api-contract.md) · [Razvojni plan](roadmap.md) |
| `docs/reviews/`, `docs/evidence/` | Originalne revizije i objavljivi dokazi | [Revizija 1A.3](reviews/phase1a3-final-acceptance-2026-12-14.md) · [Rezultati 1A.3](phase1a3-final-results.md) |
| `.github/workflows/` | Automatizovane provere gateway-a i kontrolnog servisa | [Gateway CI](../.github/workflows/gateway-ci.yml) · [Channel Manager CI](../.github/workflows/control-plane-ci.yml) |
| `staging/`, `poc/` | Posebni server i istorijski PoC materijali | [Odluke i ograničenja](decisions.md) |

Uz izmenu organizacije repozitorijuma ažuriraj ovaj indeks i [referencu izvornog koda](source-code-reference.md).

Za kontrolni servis pogledaj [hardening rezultate](phase1b1.1-results.md) i [ADR-022 za supervisor](adr-phase1b2-supervisor.md).

## Dizajn Phase 1B.2

- [ADR-022](adr-phase1b2-supervisor.md) · [Mermaid arhitektura](diagrams/phase1b2-supervisor.mmd) · [SVG arhitektura](diagrams/phase1b2-supervisor.svg)
- [Matrica stanja i sekvence](phase1b2-lifecycle.md) · [DB privilegije](phase1b2-db-permissions.md)
- [Lokalni provisioning i artefakt](phase1b2-local-provisioning.md) · [Threat model i acceptance plan](phase1b2-acceptance-plan.md)

## Lifecycle DB

[Rezultati](phase1b2.1-results.md) · [Bootstrap](../control_plane/bootstrap.sql) · [003](../control_plane/migrations/003_operations.sql) · [Testovi](../control_plane/tests/test_lifecycle.py) · [Matrica privilegija](phase1b2-db-permissions.md) · [ER](diagrams/phase1b-database.mmd) · [Izvorni kod](source-code-reference.md)

[DB remediation](phase1b2.1-remediation-results.md) · [ACL posle obnove](../control_plane/database_acl.sql) · [Nezavisna revizija DB](reviews/phase1b2.1-acceptance-2026-12-15.md)

## Testni worker

[Rezultati i mapa testova](phase1b2.2-results.md) · [Radna petlja](../control_plane/worker.py) · [Politika](../control_plane/policy.py) · [Interfejs](../control_plane/process_backend.py) · [Simulacija](../control_plane/simulation.py) · [Testovi](../control_plane/tests/test_worker.py) · [Dijagram](diagrams/phase1b22-worker.svg) · [Sekvenca](diagrams/phase1b22-sequence.mmd)

## Phase 1B.2.3

[Rezultati](phase1b2.3-results.md) · [004](../control_plane/migrations/004_runtime.sql) · [Privatni zapisi](../control_plane/manifest.py) · [Trajna simulacija](../control_plane/persistent_simulation.py) · [Testovi](../control_plane/tests/test_runtime.py) · [Laboratorijski paket](../lab/review/README.md) · [Statičke provere](../control_plane/tests/test_lab_review.py) · [Arhitektura](diagrams/phase1b23-runtime.mmd) · [Sekvenca](diagrams/phase1b23-adoption.mmd)

## Slot 01 · 1B.2.4

[Rezultati i otvoreni uslovi](phase1b2.4-results.md) · [Kod i testovi](source-code-reference.md#phase-1b24--slot-01) · [Agent](../control_plane/systemd_backend.py) · [Broker](../control_plane/unit_broker.py) · [Authority](../control_plane/slot_authority.py) · [D-Bus](../control_plane/systemd_slot.py) · [IPC](../control_plane/lab_service.py) · [SQL 005](../control_plane/migrations/005_authority.sql) · [VM i artefakti](../lab/review/README.md).

## Phase 1B.2.5

[Rezultati](phase1b2.5-results.md) · [006](../control_plane/migrations/006_vacant_proof.sql) · [LabGate](../control_plane/lab_gate.py) · [OpenAPI](openapi.json) · [Artefakti](../lab/review/artifact_check.py) · [VM skripte](../lab/vm) · [Dijagram](diagrams/phase1b25.mmd) · [Dokazi](evidence/phase1b2.5)

## Phase 1B.2.12 · Caller lab profil

[Opis i plan primene](phase1b2.12-caller-lab-profile.md) · [Listener test](phase1b2.11-listener-test.md) · [Dijagnostika evidence_unavailable](evidence-unavailable-diagnostics-plan.md) · [007](../control_plane/migrations/007_caller_profile.sql) · [Caller profil](../lab/review/caller/) · [Dokazi](evidence/phase1b2.12/)

### Instalacija slota 01

[Vodič](lab-installation.md) · [alat za medije](../lab/media/) · [skripte gosta](../lab/install/) · [profil](../lab/review/) · [autorska provera](reviews/phase1b2.5-acceptance-2026-12-16.md) · [ponavljanje](phase1b2.5-results.md#nezavisno-ponavljanje) · [dokazi](evidence/phase1b2.5/remediation/).

## Phase 2B · DVR

[Arhitektura i ugovor](dvr-architecture.md) · [Rezultati](dvr-results.md) · [OpenAPI](dvr-openapi.json) · [Kod](../dvr/) · [Lab harness](../dev/dvr_lab.py) · [CI](../.github/workflows/dvr-ci.yml)

### Phase 2B.1

[Ugovor DVR / Proxy / Clipper](dvr-proxy-contract.md) · [Proxy skladište](../dvr/proxy_store.py) · [Prijemni testovi](../dvr/tests/test_proxy_store.py) · [Proxy lab](../dev/dvr_proxy_lab.py) · [PTS proba](../dev/dvr_pts_probe.py) · [Dokazi](evidence/phase2b1)

### ADAPTER-1 · F1

[Trajni dnevnik feed događaja](adapter1-f1.md) · [Prihvaćeni dizajn](adapter1-corrected-design.md) · [Raniji dokument](adapter1-nonblocking-feed.md) · [Dokazi dizajna](evidence/adapter1/) · [Dnevnik](../dvr/feed_journal.py) · [Testovi](../dvr/tests/test_feed_journal.py) · [Brave i opterećenje](../dvr/tests/test_feed_locks.py) · [Dokazi](evidence/adapter1-f1/) · dizajn: SHA `dcbdd78835ba586badf10eb14c3aab677bb8f953`

### Phase 2B.2

[Contract v2.0](dvr-contract-v2.md) · [Vremenska osnova](../dvr/timebase.py) · [Proxy skladište i generacije](../dvr/proxy_store.py) · [Red za upis](../dvr/proxy_ingest.py) · [Prijemni testovi](../dvr/tests/test_contract_v2.py) · [Zajednički fixtures](../dvr/tests/fixtures/dvr-2c1/fixtures.json) · [Generator](../dev/dvr_v2_fixtures.py) · [Dokazi](evidence/phase2b2)

### Phase 2B.3

[Ispravke D1–D5](dvr-contract-v2.md#14-phase-2b3--ispravke-nezavisne-revizije-d1d5) · [Regresioni testovi](../dvr/tests/test_reliability.py) · [Merenje memorije i `submit`](../dev/dvr_reliability_probe.py) · [Dokazi](evidence/phase2b3)

### Phase 2B.3.2

[B1–B3 i usklađivanje](dvr-contract-v2.md#16-phase-2b32--b1b3-i-usklađivanje-sa-integracionom-osnovom) · [Testovi](../dvr/tests/test_phase232.py) · [Dokazi](evidence/phase2b32/README.md)

### Phase 2B.3.3

[Identitet završnog izveštaja](dvr-contract-v2.md#17-phase-2b33--identitet-završnog-izveštaja-b3) · [Testovi](../dvr/tests/test_phase233.py) · [Dokazi](evidence/phase2b33/README.md)

### Phase 2B.3.4

[Digest bez gubitka](dvr-contract-v2.md#18-phase-2b34--digest-bez-gubitka-ispravka-odeljka-17) · [Testovi](../dvr/tests/test_phase233.py) · [Dokazi](evidence/phase2b34/README.md)

## Phase 2C

[Proxy Video](proxy-video.md) · [Alternativni audio renditioni](proxy-audio-renditions.md) · [Python modul i testovi](../proxy/) · lokalno proverena CPU grana, DVR adapter i NVIDIA merenja ostaju otvoreni.

## Phase 2C.2

[Proxy ugovor](proxy-contract-v2.md) · [šema](../proxy/contract-v2.schema.json) · [primeri i TS](../proxy/fixtures/) · [sat](../proxy/contract.py) · [predaja](../proxy/delivery.py) · [koordinator](../proxy/coordinator.py) · [regresije](../proxy/test_v2.py)

[Zajednički P1 test završnog statusa](../proxy/dvr_loss_probe.py) · [Semantika losses](proxy-contract-v2.md)

## Phase 2C.3

[Plan i dijagram](proxy-integration.md) · [Benchmark](proxy-benchmark.md) · [CLI](../proxy/bench.py) · [Monitoring, interfejsi i šeme](../proxy/prep/) · [Testovi](../proxy/test_bench.py)

## Phase 3A.1 · Clipper LAB-0A

[Pregled](integration/clipper-lab0/README.md) · [Build i hashovi](integration/clipper-lab0/01-build-i-artefakti.md) · [Mreža i identiteti](integration/clipper-lab0/02-mreza-i-identiteti.md) · [API ugovor](integration/clipper-lab0/03-api-ugovor.md) · [Plan testa](integration/clipper-lab0/04-lab0a-test-plan.md) · [LAB-0B predlog](integration/clipper-lab0/05-lab0b-playback-grant.md) · [Probe](integration/clipper-lab0/probe/clipper_lab0a_probe.py) · [Test](../control_plane/tests/test_clipper_lab0a.py)

## QA-1.1

[Medijski fixture-i i nezavisni oracle](qa-1.1-media-fixtures.md) · [Manifest](../dev/qa_media/sources.json) · [Dokazni paket](evidence/qa-1.1/) · [Testovi](../dev/test_qa_media.py).

## DVR-TAIL-1

[Kraj poslednjeg segmenta na Stop-u](dvr-tail-1.md) · [Kod](../dvr/segmenter.py) · [Testovi](../dvr/tests/test_tail.py) · [Provera](../dvr/tests/tailcheck.py) · [Dokazi](evidence/dvr-tail-1/).

## RE-1.1 · Release manifest

[Ugovor i upotreba](release/manifest.md) · [Alat](../release/manifest.py) · [Stvarni inventar](../release/inventory.py) · [Build iz izvora](release/manifest.md#source-builds) · [Pravila komponenti](../release/components.json) · [Šema](../release/schema/manifest-v1.schema.json) · [Testovi](../release/tests/) · [CI](../.github/workflows/release-ci.yml) · [Izvorni kod](source-code-reference.md#re-11--release-manifest)

## QA-1.2 · Proxy referentni sadržaj

[QA vodič i rezultati](qa-1.2-proxy-content.md) · [Harness](../dev/qa_proxy.py) · [Testovi](../dev/test_qa_proxy.py) · [Dokazi](evidence/qa-1.2/).
