# Navigacioni indeks repozitorijuma

| Gde | Šta se nalazi | Početna tačka |
|---|---|---|
| Koren | Kontekst, status i naredni zadatak | [Kontekst](../PROJECT_CONTEXT.md) · [Status](../PROJECT_STATUS.md) · [NEXT_TASK](../NEXT_TASK.md) |
| `control_plane/` | FastAPI, PostgreSQL migracije, autentikacija i API testovi | [Source Code Reference](source-code-reference.md) |
| `gateway/` | Prihvaćeni native SRT gateway i njegove regresije | [Gateway](../gateway/) · [Lokalni pipeline](local-media-pipeline.md) |
| `dev/` | Zaštite lokalnog Docker-a i soak harness | [Operativni vodič 1A.3](phase1a3.md) |
| `docs/` | API ugovor, arhitektura, odluke, vodiči i roadmap | [API ugovor](api-contract.md) · [Razvojni plan](roadmap.md) |
| `docs/reviews/`, `docs/evidence/` | Originalne revizije i objavljivi dokazi | [Revizija 1A.3](reviews/phase1a3-final-acceptance-2026-12-14.md) · [Rezultati 1A.3](phase1a3-final-results.md) |
| `.github/workflows/` | Automatizovane provere gateway-a i kontrolnog servisa | [Gateway CI](../.github/workflows/gateway-ci.yml) · [Channel Manager CI](../.github/workflows/control-plane-ci.yml) |
| `staging/`, `poc/` | Posebni server i istorijski PoC materijali | [Odluke i ograničenja](decisions.md) |

Uz izmenu organizacije repozitorijuma ažuriraj ovaj indeks i [referencu izvornog koda](source-code-reference.md).

Za kontrolni servis pogledaj [hardening rezultate](phase1b1.1-results.md) i [ADR-022 za supervisor](adr-phase1b2-supervisor.md).
