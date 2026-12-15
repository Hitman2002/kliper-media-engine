# Phase 1B.2.3 · Trajni identitet u simulaciji

Osnova je [PR #7](https://github.com/Hitman2002/kliper-media-engine/pull/7), merge f43f324d59abe53842a4bac929e84cb2af7b562e. [Nezavisna revizija prethodne faze](reviews/phase1b2.2-acceptance-2026-12-15.md) prihvatila je B-1 do B-4. Ova isporuka čeka zasebnu reviziju.

[Mermaid](diagrams/phase1b23-runtime.mmd) · [SVG](diagrams/phase1b23-runtime.svg) · [Preuzimanje](diagrams/phase1b23-adoption.mmd) · [ER](diagrams/phase1b-database.mmd) · [REST](api-contract.md) · [Granice poverenja](adr-phase1b2-supervisor.md)

## Lokalni rezultati

Na zasebnom PostgreSQL 18.7 uz Python 3.12 prošlo je 67 kontrolnih i 79 razvojnih testova. Kontrolni skup sadrži 53 regresije, 12 [runtime provera](../control_plane/tests/test_runtime.py) i dve [statičke provere laboratorijskog paketa](../control_plane/tests/test_lab_review.py). Prvi prolaz je otkrio pogrešan boot identitet cilja pri Stop-u i gubitak orphaned pri ponovnom upisu. Ispravljeno uz očuvanje prethodnih testova. Ponoviti na novom označenom loopback klasteru po [CI postupku](../.github/workflows/control-plane-ci.yml). API komande i dalje vraćaju 501.

| Rizik | Dokaz i ograničenje |
|---|---|
| R-1 | Implementiran u simulaciji. test_new_interpreter_after_patch pokreće nov Python interpreter bez starih objekata i proverava identičan zapis slota. test_crash_after_manifest i test_crash_after_activation_then_patch pokrivaju obe granice pada. test_invalid_manifests_isolate_ten, test_parent_link_rejected i test_boot_and_stale_generation pokrivaju oštećenja, dozvole, linkove, generaciju, artefakt, boot i strani ID. test_recovery_uses_authorized_port potvrđuje staru konfiguraciju. |
| R-2 | Implementiran u 004. test_quarantine_restart_and_safe_stop proverava nestao manifest, novi worker i API, odbijene Start, Restart i recovery, zadržan port i siguran Stop tek uz povratak dokaza. test_upgrade_003_keeps_audit potvrđuje očuvanje audita i ponovljenu migraciju. |
| R-3 | Implementiran u statusu. test_stale_and_permissions, test_telemetry_ages_out i test_confirmed_stop_in_new_epoch proveravaju starost, redosled, prava i potvrđen izlazak. Poslednji uspeh i trenutno poverenje su odvojeni. Prag 15 s je lokalna pretpostavka. |
| R-4 | Otvoreno. [Ugovor](adr-phase1b2-supervisor.md#r-4) zahteva svežu odluku u brokeru. TOCTOU ostaje. |
| R-5 | Otvoreno. Stvarni sistemski backend i zajednički ugovorni testovi, dokaz cgroup-a i polkit ograničenja tek slede. |
| R-6 | Otvoreno pre pilota. Potrebno je izmeriti i ograničiti broj konekcija i trajanje upita i neaktivnih transakcija po ulozi. |

## Odluka

[Laboratorijski manifesti](../lab/review/README.md) su za pregled. [Plan jednog Listener-a](../NEXT_TASK.md) je uslovan. Testovi sa disk zapisima ne dokazuju ponašanje pri nestanku napajanja, stvarni bind, stvarni InvocationID, zaštitu od kompromitovanog servisnog UID-a ili OS izolaciju. OCI identitet konačne slike, ELF i rootfs hash i nezavisno odobrenje još nedostaju. VM, prvo paljenje i shared-server pilot ostaju NO-GO.
