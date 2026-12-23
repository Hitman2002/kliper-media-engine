# 6. Preflight, verifikacija builda, rollback

Kategorije su iz [02, 1.7](../02-mreza-i-identiteti.md#17-šta-je-čisto-čitanje-a-šta-menja-stanje-gosta). **Redosled (N1–N5) važi za ceo paket i zamenjuje ranije formulacije u 06–08 i u README.** `lab0a.py check ...` je samo čitanje nad datotekama koje vlasnik sakupi komandama iz kolone "Komanda".

## 1. Preflight kontrolna lista

| # | Kat. | Šta | Komanda (samo čitanje) | Provera |
|---|---|---|---|---|
| P0 | A | Hash paketa | `cd rendered && sha256sum -c SHA256SUMS` | sve OK |
| P1 | A | TCP 18181 slobodan, UDP 11020–11029 slobodni | `ss -ltn > host-tcp.txt; ss -lun > host-udp.txt` | `check host-ports host-tcp.txt host-udp.txt --phase before` |
| P2 | A | Disk | `qemu-img check lab01.qcow2`; kopija; `sha256sum` | čist; hash zapisan u manifest (`disk_sha256_before`) |
| P3 | A | Nijedan drugi VM ne koristi isti port | `ss -ltnp` (samo naš) | nema drugog |
| P4 | A | QEMU argumenti | `qemu-net-apply.args` iz paketa | `check qemu qemu-net-apply.args` |
| P5 | A | Token digest stigao (B5) i unos ispravan | digest iz kanala vlasnika | `check token-entry entry.json tokens-existing.json`; Clipper dokazuje fajl tokena (vlasnik fajla na svom domaćinu): `check token-file PUTANJA` (običan fajl, ne link, mod 0600, njegov vlasnik) |
| P6 | B | Adapter konfiguracija Clipper strane i pun identitet slota 01 | njihov fajl (bez tokena); UUID sa konzole (`monitor.curl` na 127.0.0.1:18081) | `check identity manifest.json adapter.json uuid.txt` = 0 (puni UUID jednak, `id8`, `uuid_sha256`) |
| P7 | B | Boot gosta (B4) i rotirana lozinka (B2); konzola | hashevi iz [01](../01-build-i-artefakti.md) | svi jednaki; `AUTO_RECOVERY=False`; šest servisa active bez restarta; `ready`; slot 01 `stopped`; zakup 0; 0 operacija |
| P8 | B | Slušaoci gosta pre | `ss -ltn > guest-ss.before` | `check guest-listeners guest-ss.before --phase before` |
| P9 | B | nft pre | `nft list ruleset > guest-nft.before` | sačuvan |
| P10 | B | Dostupnost proxy binarija | `test -x /usr/lib/systemd/systemd-socket-proxyd` | postoji |

Bilo koji neuspeh = ne primenjuje se, izlaz se čuva.

## 2. Verifikacija builda, manifest u tri faze (N1, N2)

Manifest se ne potpisuje „na kraju“ i ne sadrži budući događaj kao stvaran. Tri faze, svaka se proverava `check manifest --stage …` prema onome što u tom trenutku stvarno postoji:

| Faza | Šta mora da postoji | Šta ne sme | Kad |
|---|---|---|---|
| `draft` | sve što strane znaju pre potpisa: pinovani identitet paketa 2 (šest hasheva `installed` jednakih pinovanim, paket `6f9b74ff…`, izvorni commit `aed40df…`, migracije 001–006, `AUTO_RECOVERY=false`), hash diska, Clipper verzija i puni 40-znakovni commit, **jedan** hash sonde jednak na obe strane (`probe.sha256 = clipper.probe_sha256`) i njen commit, `slot01.id8` i `slot01.uuid_sha256` (UUID pročitan sa konzole gosta), tačne faze 15/15/20/10 i prozor tačno 60 min, rotacija (B2) **završena** pre početka prozora, vezivanje za pregledani paket (`package.git_commit`, `package.inventory_sha256`, `package.rendered_sha256` = SHA-256 `rendered/SHA256SUMS`, `package.approval_ref`); `clipper.client_config_sha256` = `lab0a.config_digest` adaptera (kanonski JSON, sortirani ključevi, bez razmaka), što `check identity` poredi sa pravim adapterom | potpisi, `rotation.network_enabled_at_utc`, `record` | posle B2 i B4, boot **bez mreže** (`-nic none`), čitanje sa konzole |
| `consent` | draft + oba potpisa: svaki `{signer, signed_at_utc, statement_sha256}`, gde `statement_sha256` je SHA-256 celog sadržaja manifesta (bez potpisa i izvršenja), potpisano posle rotacije i pre početka prozora; `identity_confirmed_by.<strana>` = druga osoba od potpisnika | upis mreže, bilo koji budući ili izvršen događaj | **ovo je zatvaranje B6**; tek posle njega sme da se primeni paket |
| `record` | consent + `rotation.network_enabled_at_utc` (posle poslednjeg potpisa, unutar prozora) i `record.closed_at_utc` (posle uključenja, unutar prozora), nijedan u budućnosti | izmena potpisanog sadržaja (potpis tada ne važi) | posle izvršenja, uz dokaz zatvaranja |

Provera vremena koristi stvarni sat (`--now` samo za testove): događaj upisan kao stvaran a još nije nastao je neuspeh. UUID i konfiguracija se vezuju u `draft`: `check identity manifest.json adapter.json uuid.txt` mora dati 0 (puni UUID sa konzole, isti u adapteru, `id8` i `uuid_sha256` u manifestu). Nijedna sledeća faza ne počinje bez izlaza 0 prethodne provere. Vrednost za `statement_sha256` daje `lab0a.py digest manifest.json` (obe strane je upisuju; prazan obrazac je [manifest.template.json](manifest.template.json)).

Merenje instaliranog builda: hashevi iz [01](../01-build-i-artefakti.md) čitaju se u gostu (konzola). Nezavisna provera istog izvora: tri Python fajla jednaka su `git show aed40df…:control_plane/<fajl>`; ELF, rootfs i MediaMTX nisu merljivi iz repozitorijuma, pa ih meri vlasnik na konzoli. Hash probe: oba tima računaju nezavisno i porede.

## 3. Rollback i zatvaranje pristupa: dogovoreni redosled i dokazi (N4)

Dva odvojena prava: **otvaranje** (`apply`, `identity-add`) traži `--apply`, `LAB0A_ATTEMPT_ID`, `LAB0A_APPROVAL_REF`, `LAB0A_REVIEWED_COMMIT` (odobreni git commit), `LAB0A_INVENTORY_SHA` (SHA-256 `PACKAGE-SHA256SUMS`) i `LAB0A_PACKAGE_SHA` (SHA-256 `rendered/SHA256SUMS`); sve četiri vrednosti su u potpisanom manifestu (`package.*`) i vezuju se za pokušaj pre bilo koje izmene (3a); **zatvaranje** (`rollback`, `identity-remove`) traži samo `--apply` i root. Hitno zatvaranje nikad ne zavisi od odobrenja. Svaka strana može da zatraži prekid u bilo kom trenutku i on ima prednost nad svim ostalim.

Redosled (token se nikad ne prenosi):

1. **identity_removed**: vlasnik uklanja unos `clipper-lab0` (`guest-identity-remove.sh --apply`, atomična zamena fajla, restart samo `kliper-api`).
2. **api_reloaded**: potvrda da je `kliper-api` ponovo `ready` posle restarta.
3. **revocation_proof**: Clipper (jedini ima token) šalje **jedan** `GET /api/v1/channels` starim tokenom **dok put još postoji** i javlja samo ishod: `{requested_at_utc, route, status, body}`. Mora biti **HTTP 401** sa telom `{"detail":"Authentication required"}`; odbijena TCP veza nije 401. Ako se 401 ne može dokazati, status je **nepotvrđen** i otvara se incident.
4. **token_file_destroyed**: Clipper uništava fajl tokena i potvrđuje (sa vremenom).
5. **units_and_rules_removed**: `guest-rollback.sh --apply` (uklanja samo jedinice sa markerom i tabelu `kliper_lab0a`; ispisuje poređenje sa početnim ruleset-om, izlaz 0 sam nije dokaz).
6. **vm_stopped**, 7. **nic_none_restarted** (`qemu-net-rollback.args`), 8. **host_port_closed** (`check host-ports --phase after`), 9. **guest_listeners_loopback_only**, 10. **ruleset_equals_baseline** (`check nft … --phase after`), 11. **disk_hash_after**.

Vremenski i uzročni lanac je **strog**: svaki korak je strogo posle prethodnog (jednaka vremena se odbijaju); zahtev `revocation.requested_at_utc` je strogo posle `api_reloaded`, najkasnije u trenutku upisa `revocation_proof`, i strogo pre `token_file_destroyed`; `rotation_reconfirmed_at_utc` (posle `disk_hash_after`, ne u budućnosti) je obavezno ako je `disk_restored_from_copy` tačno, a zabranjeno ako nije; `disk_restored_from_copy` je uvek logička vrednost. Svaki korak se dokazuje **vremenom i SHA-256 uhvaćenog izlaza** (`closure.json`: `steps.<ime>.{at_utc, evidence_sha256}`), u gornjem redosledu; `check closure closure.json` odbija pogrešan redosled, nedostajući korak, dokaz bez hasha, budući trenutak, revokaciju izvan 401 i revokaciju posle zatvaranja puta. Izlaz skripte nije korak.

Ako je disk vraćen iz kopije, status B2 (rotacija) **ne prelazi**: pre svake buduće mreže traži se nova potvrda rotacije (`rotation_reconfirmed_at_utc`). Kopije se ne brišu.

## 3a. Prekid, delimična primena i ponavljanje (N3)

Pravila koja `guest_ops.py` sprovodi i koje testovi dokazuju na stvarnim efektima nad fajlovima (privremeni koren, lažni `nft`/`ss`/`systemctl`):

- **Nepromenljiv početni zapis po pokušaju** (`/var/lib/kliper-lab0a/attempts/<LAB0A_ATTEMPT_ID>/baseline/`): ruleset, slušaoci, `tokens.json` pre izmene; upisuju se jednom (`O_EXCL`) i **nikad ne prepisuju**; ponovljeni pokušaj ih ne dira, novi pokušaj ima svoj direktorijum. Naknadni snimci imaju brojeve (`….1`, `….2`).
- **Vlasništvo se dokazuje, ne pretpostavlja se:** pre nego što napravi jedinicu, nft tabelu ili unos identiteta, pokušaj u žurnal upiše nameru (tek pošto je video da objekat ne postoji): `unit:intent:<ime>:<sha256 sadržaja>`, `rules:intent`, `identity:intent:<sha256 digesta>`. `rollback` i `identity-remove` brišu **samo** ono što žurnal dokazuje da je taj pokušaj napravio (jedinica i samo dok joj je sadržaj jednak napisanom). Sve ostalo, uključujući tuđ objekat istog imena zbog kog je `apply` odbijen (izlaz 4, pre ijedne izmene), ostaje netaknuto, eksplicitno se prijavljuje (`left alone`, izlaz 6) i `rollback` ga ne onemogućava (`systemctl disable` samo za naše jedinice). Bez `LAB0A_ATTEMPT_ID` (hitno zatvaranje) dokaz dolaze iz svih pokušaja koji nisu vraćeni; tabela koja se pojavi kasnije je tuđa.
- **Jedan pokušaj, jedno odobrenje (N5):** `attempts/<id>/approval.json` (jednom upisan) i `approvals/<ref>` (ime pokušaja) vezuju referencu, commit i oba digesta; ista vrednost nastavlja, bilo koja druga (druga referenca, drugi commit ili inventar, ista referenca iz drugog pokušaja) = STOP izlaz 5 pre izmene; vraćen pokušaj je zatvoren i ne može ponovo u `apply`. Referenca se upisuje u žurnal (`approval:<ref>`). `lab0a.py check approval manifest.json approval.json` poredi zapis sa potpisanim manifestom.
- **Ponavljanje je bezbedno:** svaki korak proverava stvarno stanje i idempotentan je. Posle prekida na **bilo kojoj** granici izmene, ili se isti pokušaj ponovi do kraja (stanje jednako čistoj primeni), ili se pokrene `rollback` (stanje jednako početnom); ponovljen `rollback` ne menja ništa. Prekinut `rollback` se završava ponavljanjem.
- **Atomičnost:** fajlovi se menjaju privremenim fajlom u istom direktorijumu, `fsync`, `rename`, `fsync` direktorijuma; `tokens.json` ima mod 0600. Unos identiteta je zaseban korak; isti unos ponovo je no-op, unos istog aktera sa drugim digestom ili digest drugog aktera = STOP.
- **Šta posle svake granice** (nastavak ili odustajanje) odlučuje vlasnik; oba puta su dokazana testom `test_every_interruption_of_apply_and_identity_recovers_by_repeating_or_by_rolling_back` za svaku tačku izmene (`LAB0A_INTERRUPT_AFTER=n`).
- Ograničenje: ovo je dokazano nad fajlovima i lažnim komandama; trajnost posle gubitka struje i stvarno ponašanje `nft` i `systemd` na gostu potvrđuju se tek u odobrenom preflight-u B.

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
