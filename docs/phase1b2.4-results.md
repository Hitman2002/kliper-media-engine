# Phase 1B.2.4 · Real Process Backend & Laboratory Readiness

## Integrisana osnova

[PR #8](https://github.com/Hitman2002/kliper-media-engine/pull/8) · odobren a1d6f662e53840eaf80210dac81bf2fd795487e5, dijagnostika a03c64d, arhiva 5392a19f57939118903d7d3de80c42c0f00349da. Četiri uspešna workflow-a pre merge-a — [push Channel Manager](https://github.com/Hitman2002/kliper-media-engine/actions/runs/49685104883), [push Gateway](https://github.com/Hitman2002/kliper-media-engine/actions/runs/49685104841), [PR Channel Manager](https://github.com/Hitman2002/kliper-media-engine/actions/runs/49685111112), [PR Gateway](https://github.com/Hitman2002/kliper-media-engine/actions/runs/49685111117).

Običan merge 1076155a853146be7f18a7ecb6097f2535b5a428 ima roditelje f43f324 i 5392a19 i identično stablo sa drugim roditeljem. Prošli su [Channel Manager](https://github.com/Hitman2002/kliper-media-engine/actions/runs/49688365241) i [Gateway](https://github.com/Hitman2002/kliper-media-engine/actions/runs/49688365336) na stvarnom SHA-u. [GW-SRT-1](reviews/gwflake1-acceptance-2026-12-16.md) ostaje otvoren, 34/35 lokalno, bez dokazanog uzroka. Zatvaranje ili posebna formalna odluka o riziku obavezna je pre izgradnje artefakta za prvo paljenje.

## Rezultati za nezavisnu proveru

| Nalaz | Provera u kodu | Granica dokaza |
|---|---|---|
| G-1 | test_boot_reconciliation čuva karantin uz pending job, potvrđuje Stop po promeni boot-a, audit, stopped i bez novog Start-a | Dvojnik, bez stvarnog reboot-a. Nedostajući trajni identitet ostavlja karantin |
| G-2 | test_independent_exit_and_replay i test_restart_cannot_release_without_proof koriste prave DB uloge. Stale, replay, direktni finish i zamena generacije bez dokaza odbijeni | 005 veruje nezavisnom authority servisu. OS izolaciju tek dokazati |
| G-3 | test_stopped_freshness i test_stop_after_patch_and_loss_of_session pokrivaju epoch, istek 15 s, ponovnu potvrdu i gubitak brave | Poll 5 s je ciljni period, ne garantovana latencija. Last confirmed nije tekuće stanje |
| R-4 | test_fence, test_job_change_at_fence, test_stop_during_start, test_drain_does_not_free_port, test_stale_start_and_wire, test_timeout, test_peer_and_duplicate | Jedan slot. Posle fsync nova provera pre D-Bus-a. Preostali TOCTOU i nepoznati ishodi zahtevaju VM test |
| R-5 | test_contract pokriva prazan slot, Start, dupli Start, pogrešan identitet, Stop i izlaz na tri backend-a. test_adopt_restart_disable i test_fixed_bus_methods proveravaju dodatne tranzicije i mapiranje | Gio adapter postoji. Kernel bind, JobRemoved, identitet unit-a, bind mount, PID reuse i realni pad procesa nisu provereni uživo |
| P-2 | test_publish, test_offline_slot_one, test_privilege_bits i statička provera slotova. Novi unit-i bez automatske aktivacije | Renderovano sedam jedinica. systemd-analyze verify --man=no je završio sa greškom zbog nedostupne venv putanje za tri servisa, gateway ELF-a i MediaMTX-a. Nema instalacije ili zamenskih binara |

Lokalni testovi pre push-a na grani feature/phase1b2-systemd-backend, PostgreSQL 18.7 u privremenom označenom kontejneru na posebnom loopback portu. Unittest discover control_plane/tests 86/86 za API, DB, worker, runtime i laboratoriju. Development 79/79. Ruff check i format. Lokalne fixture potvrde služe samo simulatorima. Supervisor ne dobija kl_authority DSN. Migracije 001–004 i gateway stablo nepromenjeni. Vlasnikov važeći opt-in je sačuvan. Testni PG uklonjen, dev kontejneri i dalje zaustavljeni.

## Laboratorijska odluka

Samo za pregled. Host ima 8 dostupnih niti, vmx i pristupačan KVM, u trenutku provere 13898 MiB MemAvailable i 840 GiB diska. QEMU, qemu-img, virsh i virt-install nisu pronađeni. Procena 3520 od 4096 MiB za jedan kanal. Nema merenja u gostu. [Postupak i odobrenja](../lab/review/README.md) opisuju resurse, proveru artefakta, gostujuće promene, rollback i prvi REST zahtev. Nema potpisanog OCI manifesta, proverenih slojeva i porekla, nezavisnih inventara rootfs-a, potvrđenog ELF-a bez hook-ova ili odobrenog MediaMTX binara. Nije izgrađen artefakt za prvo paljenje.

[ADR-022](adr-phase1b2-supervisor.md) · [DB](phase1b2-db-permissions.md) · [Stanja](phase1b2-lifecycle.md) · [Arhitektura](diagrams/phase1b24.svg) · [Izvorni kod](source-code-reference.md). Ne spajati ovu granu pre nezavisnog prihvatanja. VM, stvarni Start, javni lifecycle i shared-server pilot ostaju blokirani.

## Nezavisna revizija i odluka (2026-12-16)

Phase 1B.2.4 je **APPROVED WITH CONDITIONS** za SHA 059a4a7. [Izveštaj](reviews/phase1b2.4-acceptance-2026-12-16.md). Git integracija nema tehničke blokade. Gio/D-Bus, polkit, JobRemoved i kernel bind nisu provereni uživo, pa OS garancije nisu dokazane.

Otvoreni nalazi, svi zatvaraju se u Phase 1B.2.5 pre prvog stvarnog Start-a:

| Nalaz | Opis |
|---|---|
| D-1 | Neuspeo StartUnit job ostavlja trajan karantin. Stop ostaje claimed, novi Start daje invalid transition, jer inspect praznog slota traži fence.phase=stop |
| D-1b | Pad između dispatch-a i upisa evidencije ostavlja aktivan unit bez zapisa. Isto važi za izgubljene zapise posle reboot-a |
| D-2 | serve() ne hvata psycopg QueryCanceled, OperationalError, RuntimeError i GLib.GError. Jedna greška gasi servis, a unit-i imaju Restart=no |
| D-3 | Jedna spora razmena od 120 ms ili pad authority-ja stavlja zdrav kanal u karantin. Oporavak ide samo preko Stop-a |
| A-1 | artifact_check.candidate() ne obrađuje docker save raspored sa ugneždenim indeksom bez platform polja |
| A-2 | artifact_check.inventory() razrešava apsolutne symlink-ove Alpine rootfs-a na hostu (310 linkova) |
| A-3 | Rootfs nema /config ni /output, a unit ih montira u read-only RootDirectory |
| PG | PostgreSQL 18.7 nije u Ubuntu 24.04, offline paket nije opisan |

GW-SRT-1: vlasnik je formalno prihvatio preostali rizik samo za izolovani jednokanalni laboratorijski test. Dijagnostika ostaje. Ponovni pad zaustavlja lab i pokreće instrumentisanu kampanju.

Artefakti ostaju neverifikovani: artifact.json je prazan, nema proveravanog porekla, ELF, rootfs i MediaMTX hash-eva. Javni Start/Stop/Restart ostaju HTTP 501. Shared-server pilot je blokiran.
