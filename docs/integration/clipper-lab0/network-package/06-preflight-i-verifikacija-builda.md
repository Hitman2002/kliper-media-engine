# 6. Preflight, verifikacija builda, rollback

Kategorije su iz [02, 1.7](../02-mreza-i-identiteti.md#17-šta-je-čisto-čitanje-a-šta-menja-stanje-gosta). `lab0a.py check ...` je samo čitanje nad datotekama koje vlasnik sakupi komandama iz kolone "Komanda".

## 1. Preflight kontrolna lista

| # | Kat. | Šta | Komanda (samo čitanje) | Provera |
|---|---|---|---|---|
| P0 | A | Hash paketa | `cd rendered && sha256sum -c SHA256SUMS` | sve OK |
| P1 | A | TCP 18181 slobodan, UDP 11020–11029 slobodni | `ss -ltn > host-tcp.txt; ss -lun > host-udp.txt` | `check host-ports host-tcp.txt host-udp.txt --phase before` |
| P2 | A | Disk | `qemu-img check lab01.qcow2`; kopija; `sha256sum` | čist; hash zapisan u manifest (`disk_sha256_before`) |
| P3 | A | Nijedan drugi VM ne koristi isti port | `ss -ltnp` (samo naš) | nema drugog |
| P4 | A | QEMU argumenti | `qemu-net-apply.args` iz paketa | `check qemu qemu-net-apply.args` |
| P5 | A | Token digest stigao (B5) i unos ispravan | digest iz kanala vlasnika | `check token-entry entry.json tokens-existing.json` |
| P6 | A | Adapter konfiguracija Clipper strane | njihov fajl (bez tokena) | `check adapter adapter.json` |
| P7 | B | Boot gosta (B4) i rotirana lozinka (B2); konzola | hashevi iz [01](../01-build-i-artefakti.md) | svi jednaki; `AUTO_RECOVERY=False`; šest servisa active bez restarta; `ready`; slot 01 `stopped`; zakup 0; 0 operacija |
| P8 | B | Slušaoci gosta pre | `ss -ltn > guest-ss.before` | `check guest-listeners guest-ss.before --phase before` |
| P9 | B | nft pre | `nft list ruleset > guest-nft.before` | sačuvan |
| P10 | B | Dostupnost proxy binarija | `test -x /usr/lib/systemd/systemd-socket-proxyd` | postoji |

Bilo koji neuspeh = ne primenjuje se, izlaz se čuva.

## 2. Verifikacija instaliranog builda i hashova

1. Hashevi 6 datoteka paketa 2 iz [01](../01-build-i-artefakti.md) i hash paketa `6f9b74ff…7738` čitaju se **u gostu** (konzola) i upisuju u `engine.files_installed.*.installed` i `engine.package_sha256_installed` manifesta; ništa se ne prepisuje iz šablona.
2. Clipper strana upisuje u `clipper.*` verziju, commit (očekivano `09af1933ed328f8c716594c390ae41b442605a69` ili novi, objasniti), hash build artefakta, hash probe i hash klijentske konfiguracije.
3. `probe.sha256` = hash `probe/clipper_lab0a_probe.py` na zajedničkom commit-u; oba tima računaju nezavisno i porede.
4. `python3 -I lab/network/lab0a/lab0a.py check manifest manifest.json` mora dati 0 pre potpisa. Proverava: hashevi jednaki očekivanim, `auto_recovery=false`, rotacija završena **pre** omogućavanja mreže, prozor tačno 60 min (15/15/20/10), oba potpisa, nijedno polje koje bi moglo nositi kredencijal.

## 3. Rollback i potpuno zatvaranje pristupa

Redosled (svaka stavka kat. C, odobrena unapred, kopija diska sačuvana):

1. Gost: `guest-rollback.sh --apply` (uklanja socket i proxy jedinice, briše nft tabelu `kliper_lab0a`; sa `LAB0A_TOKENS_JSON` uklanja samo unos `clipper-lab0`, restartuje samo `kliper-api`).
2. Domaćin: zaustaviti VM, pokrenuti sa `qemu-net-rollback.args` (`-nic none`).
3. Dokazi: `ss -ltn` domaćina (18181 slobodan), `ss -ltn` gosta (samo loopback), `nft list ruleset` jednak sačuvanom, zahtev starim tokenom daje 401, Clipper potvrđuje uništen fajl tokena, hash diska posle, vreme zatvaranja.
4. `check host-ports ... --phase after`, `check guest-listeners ... --phase after`, `check nft guest-nft.before guest-nft.after --phase after`, `check closure closure.json` (šest kriterijuma a–f iz [02, 1.6](../02-mreza-i-identiteti.md#16-kriterijumi-zatvaranja-laboratorijskog-pristupa)) moraju dati 0.
5. Ako nešto ne odgovara: vratiti disk iz kopije, ništa se ne briše, incident se otvara posebno.

## 4. Negativni mrežni i autorizacioni scenariji

| Scenario | Gde se dokazuje | Očekivano |
|---|---|---|
| QEMU bez `restrict=on`, forward na `0.0.0.0` ili `:18181`, drugi port, drugi forward, UDP forward, `guestfwd`, `smb`, tap, bridge, `-nic user`, dva netdev-a | `test_every_wider_or_different_network_is_refused` | odbijeno |
| Rollback argumenti različiti od `-nic none` | `test_the_rollback_arguments_must_be_exactly_nic_none` | odbijeno |
| 18181 zauzet pre, otvoren posle, na svim adresama, IPv6, strani UDP 11020–11029 | `test_host_ports_in_each_phase` | odbijeno |
| Dodatni slušalac gosta (22, 0.0.0.0, drugi port NIC-a, IPv6), proxy ne sluša, ostaje posle | `test_guest_listeners_in_each_phase` | odbijeno |
| nft: tabela ostala posle, pravila oslabljena, drugačiji skup, druga `policy drop` tabela | `test_nft_before_during_after` | odbijeno / `REVIEW` |
| Unos `manage`, drugi actor, digest kraći/velika slova/nije hex/token umesto digesta, dodatno polje, duplikat digesta, drugi `clipper-lab0` | `test_a_valid_monitor_entry_and_every_invalid_one`, `test_duplicates_are_refused` | odbijeno |
| Adapter: dva UUID-a, nema, wildcard, drugi base URL ili port, POST, sedma ruta, brzi polling, druga svežina, token u konfiguraciji | `test_the_adapter_scope_is_one_uuid_get_only_and_exact` | odbijeno |
| Manifest: nepodudaran hash, `auto_recovery`, rotacija posle mreže, prozor ≠ 60 min, bez potpisa, polje kredencijala, URL sa kredencijalima | `test_a_complete_manifest_passes_and_each_gap_is_found` | odbijeno |
| Zatvaranje bez bilo kog od kriterijuma a–f | `test_closure_needs_all_six_criteria` | odbijeno |
| Autorizacija u Engine-u (monitor 403 na izmene, 401 bez/loš token, ETag, strogost odgovora) | postojeći `test_clipper_lab0a.py` (95 testova, fixture 40/40) | već prihvaćeno u PR #28 |
| Skripte gosta bez `--apply`/odobrenja ne menjaju ništa; ne-root odbijen | `test_the_guest_scripts_default_to_a_plan_and_are_valid_shell` | ispravno |

Na stvarnom prozoru dodatno: zahtev `monitor` tokenom ka ruti izvan šest (probe to nikad ne šalje) i mutacije se **ne** pokušavaju; negativna autorizacija je dokazana lokalno.
