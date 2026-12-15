# Kontrolna tačka 1B.2.1 · DB remediation

Na f42d9d7 lokalno su ponovljene probe P1–P7b iz [nezavisne revizije](reviews/phase1b2.1-acceptance-2026-12-15.md) i restore na zasebnom PostgreSQL 18.7. Posle korekcija na novoj bazi prošlo je 36 kontrolnih i 79 razvojnih testova.

| Pre | Posle i regresioni test u test_lifecycle.py |
|---|---|
| B-1 · Odbijen Restart ukida nadzor | test_rejected_restart_preserves_owner prati prethodni lease, adopt i recovery sa revizijom 1 |
| B-2 · Stop zadržava listening | test_unconfirmed_stop_and_slot proverava unknown i orphaned, zadržan port i odbijen Start |
| B-3 · PATCH blokira preuzimanje, staro opažanje prolazi | test_takeover_after_patch_needs_new_observation potvrđuje reviziju 1 samo uz sveže opažanje |
| B-4 · Nema slota | test_unconfirmed_stop_and_slot poredi slot i UUID u queue i status i potvrđuje runtime_generation |
| Greška otkriva 31 od 120 bajtova šifrata | test_no_ciphertext_detail odbija oba nepotpuna zahteva i pogrešan port bez DETAIL |
| Auditor blokira registraciju i izaziva 503 | test_auditor_cannot_block_worker_or_writer odbija zauzimanje brava 2 i 3 dok ista prijava ostaje otvorena, registracija, PATCH i Start prolaze. Ovo pokriva konkretni mehanizam, ne sve oblike iscrpljivanja baze. |
| Staro opažanje pod REPEATABLE READ | test_repeatable_read_cannot_use_stale_snapshot odbija sesiju |
| Restore vraća TEMP | test_restore_runtime_acl poredi grantove četiri uloge posle pg_dump, pg_restore i ponovne primene ACL |

Razvojna 003 pre integracije menja SHA-256 sa 2d7919ba02f0da25b1889adbfe05548f115c0b174579918ed126286209ecabbe na 5bf268c2704ece740ee661060ca12cdd5de5acfb91e38e13d864b42377aad387. 001 i 002 su iste. [Obnova i ponovno kreiranje](phase1b1-installation.md#obnova-003) čuvaju checksum proveru. Ovo su DB simulacije. Stvarni procesi i shared-server pilot ostaju blokirani.
