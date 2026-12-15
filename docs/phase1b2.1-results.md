# Phase 1B.2.1 · Lifecycle Database Foundation

Osnova je dizajn 5dc41b2 na integraciji e779128. [Claudeova revizija](reviews/phase1b2-design-acceptance-2026-12-15.md) uslovno prihvata dizajn. Prvobitna odluka je CHANGES REQUIRED. Ovaj istorijski izveštaj i broj testova zamenjuju [rezultati ispravki](phase1b2.1-remediation-results.md). [Nezavisna revizija](reviews/phase1b2.2-acceptance-2026-12-15.md) potvrđuje B-1 do B-4 kao APPROVED i fazu posle ispravki kao APPROVED WITH CONDITIONS. [ADR-022](adr-phase1b2-supervisor.md) · [Grantovi i protokol](phase1b2-db-permissions.md) · [ER](diagrams/phase1b-database.mmd) · [Stanja](phase1b2-lifecycle.md)

| Nalaz | Implementacija i lokalni dokaz |
|---|---|
| DB-1 | finish_operation proverava Disable, generaciju, token i potvrdu izlaska. test_disable_requires_confirmation_and_explicit_enable proverava 409, lease, audit i Enable. |
| DB-2 | begin_recovery proverava nameru, boot, generaciju, ishod, izlazak i vremenski budžet. test_recovery_snapshot_and_budget i test_concurrent_start_stop. |
| DB-3 | Nepromenljivi snapshot po pokušaju. test_recovery_snapshot_and_budget zadržava stari port i šifrat uprkos PATCH-u. test_restart_and_same_boot_adoption primenjuje novu reviziju. |
| DB-4 | Migrator proverava stare šifrate i zaključava poznat probni tekst pod Fernet ključem. Readiness proverava checksum i dešifruje samo probe. test_readiness_migration_and_wrong_key i test_legacy_migration_fences_running_and_appends_audit. Naknadnu korupciju pojedinačnog šifrata otkriva tek provera pri upotrebi. |
| DB-5 | Odvojeni login-i, NOLOGIN vlasnici, zatvoren TEMP i fiksan search_path. test_real_privileges_and_readiness i test_snapshot_scope_and_no_recovery_after_host_restart. Ponovna validacija snapshot-a u worker-u ostaje obavezna. |
| Boot i stale token | test_session_fence_and_boot, test_restart_and_same_boot_adoption i test_stop_supersedes_restart_and_preserves_port. |
| Transakcije | test_duplicate_and_rollback, test_audit_failure_and_stored_state_redaction i konkurentne API izmene. |

Na zasebnom PostgreSQL 18.7 na loopback-u sa fiksnim slobodnim portom prošlo je 29 testova kontrolnog sloja i 79 razvojnih testova. Ruff check i format se proveravaju u CI. Prvi lokalni pokušaj sa automatskim mapiranjem promenio je port pri restartu kontejnera. Test je ponovljen na čistoj bazi uz isti port pre i posle restarta. Reprodukcija koristi [CI fixture](../.github/workflows/control-plane-ci.yml) sa novim praznim klasterom po izvršavanju. Testovi menjaju isključivo označeni testni klaster.

Nema instaliranog brokera, aktivacije procesa ili promene streaming jezgra. 501 ostaje obavezan. Sledeći korak je [testni worker](../NEXT_TASK.md). P-1–P-4, stvarni Start i shared-server pilot ostaju blokirani. Produkcione obaveze uključuju C2, C9, C11, vezivanje šifrata i rotaciju ključeva, mrežnu politiku i verifikaciju izolacije.
