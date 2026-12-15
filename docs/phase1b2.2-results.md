# Phase 1B.2.2 · Testni worker

Prva kontrolna tačka je [8599ac8](https://github.com/Hitman2002/kliper-media-engine/commit/8599ac832ba406214eec9fdf2caf28575867ecbe). [Channel Manager](https://github.com/Hitman2002/kliper-media-engine/actions/runs/49441575350) i [Gateway](https://github.com/Hitman2002/kliper-media-engine/actions/runs/49441575344) prošli su pre početka druge faze. [DB remediation](phase1b2.1-remediation-results.md) čuva rezultate pre i posle korekcija.

Na izolovanom PostgreSQL 18.7 prošlo je 53/53 kontrolnih testova, među njima 17 testova worker-a, i 79/79 razvojnih. Ruff check i format su prošli. Za ponavljanje koristiti čist označen klaster iz [CI](../.github/workflows/control-plane-ci.yml) i unittest discover iz korena sa argumentima -s control_plane/tests -v, zatim -s dev -v. Testovi restartuju samo svoj označeni testni PostgreSQL. Ne koristiti postojeće baze.

## Devet uslova [nezavisne revizije](reviews/phase1b2.1-acceptance-2026-12-15.md)

Imena su iz [WorkerTests](../control_plane/tests/test_worker.py) i [LifecycleTests](../control_plane/tests/test_lifecycle.py).

| Br. | Mehanizam | Izvršena provera |
|---|---|---|
| 1 | Jedna sesija kl_supervisor, READ COMMITTED, autocommit, /proc boot ID pri registraciji, zatvaranje pri grešci | test_boot_change_and_wrong_role, test_session_loss_prevents_launch, test_repeatable_read_cannot_use_stale_snapshot |
| 2 | check_action neposredno pre mutacije proverava trenutnu operaciju, epoch, lock i fencing | test_lock_loss_between_inspection_and_start, test_stop_preempts_restart_between_actions |
| 3 | IDLE pre akcije, lock_timeout 250 ms, retry po slotu pri narednom poll-u | test_real_lock_timeout_and_retry, test_stop_preempts_restart_between_actions |
| 4 | Kompletna šema, slot iz oba pogleda, port, lokalni profil, efektivna unija CIDR, Caller i dešifrovanje bez logovanja vrednosti | test_snapshot_policy, test_reject_before_stop_and_redact, test_unconfirmed_stop_and_slot |
| 5 | prepare_launch pre Start-a, odvojeni trajni koraci | test_crash_after_claim, test_crash_after_prepare |
| 6 | Sveže opažanje uz epoch pre potvrde | test_takeover_after_patch_needs_new_observation, test_crash_after_launch_patch_and_adoption |
| 7 | Identitet iz manifesta i prazan simulirani slot uslov su za exited i potvrdu gašenja generacije | test_stale_orphan_and_unconfirmed_stop, test_recovery_limit |
| 8 | Usklađivanje namere, lease-a, generacije i InvocationID pre adoption-a | test_worker_restart_with_foreign_invocation, test_crash_after_launch_patch_and_adoption |
| 9 | Greška jednog kanala ostaje lokalna. Provera svih deset slotova i zauzetog porta | test_backend_failure_is_local, test_ten_slots_busy_port_and_timeout_retry |

test_concurrent_replay_after_api_exit proverava osam konkurentnih ponavljanja istog ključa, zatvoren API i četiri konkurentna poziva poll-a. test_restart_patch_stop_disable proverava odloženu primenu revizije, Restart, Stop i Disable. Javne operacije ostaju 501.

## Granica dokaza

[Worker](../control_plane/worker.py) se poziva iz testova. Jedan poll obrađuje slotove redom, bez pozadinskog servisa. [Simulacija](../control_plane/simulation.py) čuva manifest u memoriji između instanci worker-a. Prekid je ubrizgan na granicama koraka. Stale telemetrija, bind i cgroup su modelovani. U karantinu bez adoption-a poslednje DB opažanje može ostati zastarelo. Nije dokazano ponašanje posle stvarnog nestanka napajanja, realni bind, trajni manifest, mrežna izolacija ili ponašanje systemd-a. Nema javne aktivacije niti dokaza streaming kapaciteta iz ovih testova.

[Arhitektura](diagrams/phase1b22-worker.mmd) · [SVG](diagrams/phase1b22-worker.svg) · [Sekvenca](diagrams/phase1b22-sequence.mmd) · [Naredni korak](../NEXT_TASK.md)

## Nezavisno prihvatanje i zabrana provisioninga

[Revizija 15.12.2026.](reviews/phase1b2.2-acceptance-2026-12-15.md) prihvata fazu uz uslove. Pre provisioninga VM-a obavezni su pregled i potvrda R-1 (trajni manifest), R-2 (trajni karantin) i R-3 (pouzdanost, izvor i starost opažanja). Sve tri stavke su otvorene na 35479e7. Dodatni uslovi su pregled P-1 do P-4, inventar, potvrda OCI porekla, uninstall i rollback, početni snapshot i posebno odobrenje vlasnika. Stvarni Start i shared-server pilot ostaju blokirani.
