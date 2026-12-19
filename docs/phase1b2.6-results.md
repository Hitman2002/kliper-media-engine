# Phase 1B.2.6 · završna čista instalacija · 17.12.2026.

**Instalacija je prošla bez ijedne korekcije u gostu. Prvi stvarni Start ostaje NO-GO do posebne odluke vlasnika.** Gateway, SRT izvor, REST Start i lifecycle markeri nisu korišćeni.

## Git i mediji

[PR #12](https://github.com/Hitman2002/kliper-media-engine/pull/12) spojen je merge commitom `ab09fc3a6e9c2ae08ab6112091992a49f382217c` (stablo `f8df7d95354ef323546decfd1725b3280a22df6f`, identično [odobrenom](reviews/phase1b2.6-pr12-codex-2026-12-17.md)). Oba workflow-a su prošla iz prvog pokušaja: [Channel Manager](https://github.com/Hitman2002/kliper-media-engine/actions/runs/49999563100), [Gateway](https://github.com/Hitman2002/kliper-media-engine/actions/runs/49999563104).

APP `5a6f6ae0…` (147/147 fajlova, manifest `36c72b8d…`, SOURCE_SHA `67536ff`) i DEPS `b28473be…`. Prethodni APP je sačuvan kao `offline/KLIPER_APP.029bfeb.iso`. kliper-lab-01: 2 vCPU, 4096 MiB, 20 GiB, bez mrežne kartice, čist overlay nad nepromenjenom bazom `ba9fbd80…`, dva CD-a samo za čitanje. Trećeg CD-a nije bilo. Gost se vodi preko ranije odobrenog lokalnog QMP socket-a i serijskog dnevnika.

## Etape

| Etapa | Rezultat |
|---|---|
| Provera medijuma i netaknutog gosta | PASS (475 paketa, samo `lo`) |
| `packages.sh` simulacija i instalacija | PASS · 4 ispravna potpisa, 243 paketa (43 nadogradnje, 0 uklanjanja), bez PG klastera |
| `application.sh --stage-only` | PASS |
| `runtime.sh` (R-1, R-2) | PASS · SquashFS `ro,nosuid,nodev`, tri izolovana namespace-a |
| `database.sh`, dvaput | PASS · migracije 001–006, 8 uloga, bez TCP-a |
| Pet kontrolnih servisa (R-3) | PASS · aktivni, 0 restarta, `health/live` ok, `ready` |
| Kanal slota 01 | 201 · `stopped`, pouzdan, `exit_confirmed`, `MainPID=0` |
| Reader bez stream-a (R-4) | ispravno pada: 404 i `ExecMainStatus=22`; pogrešna lozinka 401 |

## Uslovi nezavisne revizije za R-3

U gostu su `/`, `/run`, `/run/credentials` i direktorijum svakog unit-a `root`; montiranje je tmpfs `ro`; fajlovi su `root:root 0440`, jedan link, ACL: vlasnik r, tačno UID tog servisa r, grupa i ostali ništa. `/etc/kliper-lab` i unit-i su `root`. Nema drop-in fajlova ni omogućenih jedinica.

## Negativne provere

82 PASS. Šest redova je u prvom prolazu dalo FAIL zbog greške u sondi (petlja i funkcija `t` delile su promenljivu `n`, pa je ime namespace-a bilo pokvareno). Iste stavke su zatim proverene i prošle: za sva tri namespace-a nema spoljne rute, `ip_forward=0`, IPv6 isključen. Pokriveni su API 401/403/501 i samo loopback; D-Bus, broker i authority socketi; tajne i kredencijali za osam korisnika i između servisa; DB uloge i socket; polkit; mreža i HLS odbijanja; prazan slot, bez posla, cgroup-a, bind-a, zakupa i markera. Provera runtime-a bez markera prolazi kao API, broker i authority.

Druga greška sonde: ACL skripta je prvi put pokrenuta iz `/root`, koji servisi zbog `ProtectHome` ne vide. Ponovljena je iz `/run`.

## Freshness, restart, reboot, recovery

- Status: 30 uzoraka, medijana 26 ms, najviše 32 ms. Potvrda se obnavlja na 5 s, starost oko 3 s.
- Ugašen supervisor daje `unknown`, `reliable:false`; posle pokretanja se oporavlja. Restarti brokera, authority-ja, API-ja, MediaMTX-a i baze prolaze.
- Posle reboot-a ništa ne kreće samo. Komanda iz vodiča vraća stanje. `polkit` je `static`, aktivira se preko D-Bus-a na prvi upit; odluke su iste kao pre reboot-a.
- Backup i hladni restore po tački 6 prolaze.

## Resursi

| Servis | CPU u mirovanju, % jezgra | Memorija, MiB |
|---|---|---|
| db | 0,14 | 29 |
| api | 0,23 | 39 |
| mtx | <0,1 | 11 |
| authority | 0,27 | 29 |
| broker | 0,1 | 28 |
| supervisor | 0,2 | 26 |

Sistem: 536 od 3915 MiB, 3379 dostupno, swap 0, disk 6,7 od 20 GiB. MPV sa lokalnim fajlom 640×360: oko 32 % jednog jezgra, vrh 53 MiB. Potrošnja pod Live opterećenjem nije merena.

## DRM, ALSA, MPV

bochs DRM `connected`, HDA Intel, mpv 0.37.0 pod identitetom i ograničenjima Live unit-a (transient unit sa lokalnim fajlom). Instalirani `Master` je 73 % i uključen. Zvuk je potvrđen [snimkom samo zvuka gosta](evidence/phase1b2.6-final-install/audio-analysis.txt): 39 s neprekidnog tona 880 Hz. Tokom testa `Master` 59 %, posle vraćen na 73 %. ALSA `default` je pri prvom otvaranju napravio softversku kontrolu `PCM` (100 %), koja ostaje. Čujnost na zvučniku operater nije posebno potvrdio.

![MPV na DRM ekranu](evidence/phase1b2.6-final-install/screenshots/02-mpv-drm-lokalni-fajl.png)

![Završno stanje](evidence/phase1b2.6-final-install/screenshots/01-zavrsno-stanje.png)

## Novi nalaz N-1 · gašenje baze pri reboot-u

Jednom, pri reboot-u, `kliper-db.service` je završio sa `abnormal database system shutdown` i `Failed with result 'exit-code'`. Verovatan uzrok: unit ima podrazumevani `KillMode=control-group`, pa `SIGINT` stiže i logical replication launcher-u, koji izlazi sa kodom 1. Shutdown checkpoint je pre toga završen, a sledeći start nije prijavio oporavak. Ručni stop (backup) i restart bili su uredni. Predlog: `KillMode=mixed`, uz regresiju; uzrok i ispravka nisu još provereni. Nije popravljano u gostu i ne blokira instalaciju.

## Dokazi i stanje

[Dnevnik instalacije](evidence/phase1b2.6-final-install/install-transcript.log), [dnevnik servisa](evidence/phase1b2.6-final-install/guest-journal.log), [sonde](evidence/phase1b2.6-final-install/probes) (`negative.sh` je sačuvan sa ispravljenom petljom; dnevnik prikazuje prvobitni izlaz i ponovljenu proveru). Gost je ugašen. `lab01.qcow2` sadrži ovu instalaciju i privatne tajne gosta; zadržan je za prvi test.

## Preostali rizici i preporuka

| Rizik | Stanje |
|---|---|
| PR11-GW-1 | Otvoren, neprihvaćen |
| Gateway provenance, GW-SRT-1 | Prihvaćeni samo za izolovani jednokanalni lab |
| Ostatak R-4 | HTTP uspeh ne dokazuje sadržaj; [procedura](first-live-procedure.md) traži listu, segment, dekodiranje, zvuk i odbijanja |
| Start putanja | Gateway, SRT, JobRemoved i vezivanje invokacije nisu izvršeni na stvarnom OS-u |
| N-1 | Otvoren, nizak |

**NO-GO za prvi Start sada**: nije odobren i PR11-GW-1 nije odlučen. Tehnička prepreka u instalaciji nije nađena. Preporuka: GO za jedan pokušaj kada vlasnik pisano prihvati PR11-GW-1 uz uslove revizije (jedan slot, jedan izvor, bez reconnect-a) i odobri Start i markere.

# Phase 1B.2.6 · dijagnostička instalacija · 17.12.2026.

**Ovo nije prihvaćena instalacija.** Izvršena je na potrošnom overlay-u, uz privremene korekcije. Trajne ispravke čekaju nezavisnu potvrdu i ponovljenu instalaciju od čistog overlay-a. **Prvi stvarni Start ostaje NO-GO.** Gateway, SRT izvor, REST Start i lifecycle markeri nisu korišćeni.

## Nalazi

| Oznaka | Nalaz | Posledica | Trajna ispravka i regresija |
|---|---|---|---|
| R-2 | `reader.nft`: poslednje pravilo u jednorednom lancu bez `;` | `runtime.sh` pada | Dve `;`. Ceo mrežni plan se primenjuje stvarnim `ip` i `nft` u privatnom namespace-u i proverava paketima (`test_network_plan.py`). |
| R-3 | systemd 255 predaje kredencijal kao `root:root 0440` sa ACL-om, a `private_file` traži vlasništvo servisa | API, authority i supervisor ne mogu da se pokrenu | `secret_file.py`. `test_secret_file.py`, u CI-ju i stvarni `systemd-run` sa `LoadCredential`. |
| R-4 | `kliper-reader.service`: `curl --fail` bez `--location`, a MediaMTX prvo vraća 302 | Reader „uspeva“ i sa pogrešnom lozinkom | `--location --max-redirs 3`. `test_reader_unit.py` pokreće komandu iz unit-a. |

### R-3 menja bezbednosnu proveru

Ovo posebno pregledati. Pravilo „samo vlasnik“ ostaje. Dodat je jedan drugi oblik, i svi uslovi moraju važiti: `CREDENTIALS_DIRECTORY` je neposredno pod `/run/credentials`, fajl je u njemu, običan je, sa jednim linkom, vlasnik root, mod 0440, montiranje samo za čitanje, a POSIX ACL daje čitanje vlasniku i tačno UID-u ovog servisa, bez grupe i ostalih. U gostu je primenjena ista trajna ispravka, a ne olabavljena varijanta.

## Privremene korekcije u gostu

| Oznaka | Izmena |
|---|---|
| C-1 | `;` u instaliranoj kopiji `/opt/kliper-lab/slot/reader.nft`, pre `runtime.sh`. |
| C-2 | `secret_file.py` i `settings.py` kopirani u instalirani `control_plane` (venv i `/opt`). |

R-4 je dokazan na neizmenjenom unit-u. Ispravljena komanda je u gostu proverena prolaznim `systemd-run` pozivom.

Odstupanje od profila: treći CD samo za čitanje sa dijagnostičkim [skriptama](evidence/phase1b2.6-diagnostics/scripts). Gost je i dalje bez mrežne kartice i host share-a.

## Rezultati po etapama

| Etapa | Rezultat |
|---|---|
| Paketi, `application.sh` | prošlo |
| `runtime.sh`: SquashFS 531, `systemd-analyze verify`, netns, nftables, rute | prošlo posle C-1. Rootfs odbija upis. |
| `database.sh`, dva poziva | prošlo. Migracije 001–006, osam uloga, isti identitet klastera, bez TCP-a. |
| PostgreSQL, API, MediaMTX, authority, broker, supervisor | aktivni posle C-2. `health/live` i `health/ready` prolaze. |
| Slot 01 | `stopped`, `reliable`, `exit_confirmed`, bez zakupa, `MainPID=0`, bez poslova, UDP 12020 slobodan |
| Freshness | osvežavanje 5 s. Posle zaustavljanja supervisora `unknown` i `reliable:false`, zatim oporavak. API 9–27 ms. |
| Restart broker, authority, API, MediaMTX, baze | oporavak bez intervencije |
| Reboot gosta | ništa se ne pokreće samo. `runtime.sh`, `database.sh`, pa start servisa vraćaju stanje. |
| Backup i hladni restore (odeljak 6 vodiča) | prošlo kako je napisano |

## Negativne OS provere

API: bez tokena i sa pogrešnim 401, monitor pri pisanju 403, Stop bez markera 501, operacije 501. API unit ne otvara D-Bus, broker ni authority socket. Broker i authority zatvaraju vezu pogrešnom UID-u, a ispravnom odgovaraju `refused` na neispravan zahtev. Osam servisnih korisnika ne čita `/etc/kliper-lab`. DB uloge nemaju pristup baznim tabelama niti advisory lock. Polkit dozvoljava brokeru samo start i stop za slot 01 (provereno bez slanja). Nema default rute ni prosleđivanja. HLS bez lozinke 401 posle preusmerenja, sa lozinkom 404 bez izvora.

U prvom prolazu 9 provera je dalo FAIL. Osam su bile greške same probe (dopunske grupe, prepisana promenljiva, view umesto tabele, redosled preusmerenja). Deveta je otkrila R-4. Ispravljene probe su [ponovljene](evidence/phase1b2.6-diagnostics/scripts/recheck.sh).

## Delovi Start putanje provereni bez Start-a

- Sandbox gateway unit-a sa busybox ljuskom umesto gateway-a: identitet, namespace, `/config` samo za čitanje, `/output` upisiv, lozinka čitljiva.
- `verify_runtime`, `trusted` i `virtualised` kao API, broker i authority, sa pregledanim vrednostima samo u memoriji. U prvom pozivu sam prosledio praznu referentnu vrednost, pa dnevnik sadrži tri `runtime FAILED`. Sa vrednošću iz evidencije sva tri prolaze.
- `SystemdSlot.inspect` preko D-Bus-a i upis zapisa brokera i authority-ja.
- `publish()` iz supervisora: `channel.json` 0640, 24102:24201, zatim uklonjen.

## Live preduslovi i resursi

`bochs` DRM, `snd-hda-intel`, ALSA kartica, MPV 0.37.0. Pod postavkama Live unit-a MPV prikazuje lokalni `source.ts` preko DRM-a i otvara ALSA ([snimak](evidence/phase1b2.6-diagnostics/screenshots/01-mpv-drm-lokalni-fajl.png)). Ton je bio utišan, pa **čujnost nije potvrđena**. MPV: oko 30 % jednog jezgra i 42 MiB za 640x360.

U mirovanju: kontrolni servisi ukupno oko 165 MiB i manje od 0,3 % jezgra svaki. Sistem koristi 582 od 3915 MiB, slobodno 3333 MiB, disk 6,6 od 20 GiB. To pokriva limite gateway-a (320 MiB), izvora (192) i plejera (320). Opterećenje pod stvarnim stream-om nije izmereno.

## Nije moguće proveriti bez Start-a

Izvršavanje gateway binarnog fajla u sandbox-u, SRT prijem i slanje uz `RestrictAddressFamilies`, `JobRemoved` i vezivanje invocation-a, stvarni HLS i MPV prijem, ton, potrošnja pod opterećenjem, sami markeri. PR11-GW-1 ostaje otvoren.

## Povratak i dokazi

Overlay `diag.qcow2` je izbačen iz upotrebe i sačuvan privatno kao `diag.20261217.qcow2.old` (sadrži tajne gosta). Bazni hash je nepromenjen, `lab01.qcow2` je prazan. [Dnevnik](evidence/phase1b2.6-diagnostics/diagnostic-transcript.log).

---

# Phase 1B.2.6 · nastavak 17.12.2026. · zaustavljeno na R-2

**Ishod: instalacija nije završena. NO-GO za prvi stvarni Start.** `runtime.sh` je prošao proveru SquashFS-a, a zatim pao na `reader.nft`. Nijedna sledeća etapa nije pokrenuta. Gateway, SRT izvor, REST Start i lifecycle markeri nisu korišćeni.

## Git i CI

[PR #11](https://github.com/Hitman2002/kliper-media-engine/pull/11) je posle [nezavisne revizije](reviews/phase1b2.6-pr11-codex-2026-12-16.md) i odobrenja vlasnika spojen običnim merge commitom `02e4bbfbbf8b814558ea08434755af3ef93ed572`. Stablo je identično prihvaćenom `029bfeb`. Grane su sačuvane. Oba workflow-a su prošla iz prvog pokušaja: [Channel Manager](https://github.com/Hitman2002/kliper-media-engine/actions/runs/49927249339) i [Gateway](https://github.com/Hitman2002/kliper-media-engine/actions/runs/49927249157).

## Preflight i mediji

Baza `ba9fbd80…`, lanac i prazan overlay, DEPS `b28473be…`, APP `500c957f…`, APP manifest `db1afabf…` i `SOURCE_SHA=029bfeb…` su potvrđeni. Stari APP ISO je sačuvan kao `offline/KLIPER_APP.4d3bfe4.iso`.

## Etape u gostu

| Etapa | Status | Potvrđeno stanje |
|---|---|---|
| Boot, read-only mount, kontrolne sume | prošlo | QEMU, odobren UUID, samo `lo`, 475 paketa |
| `packages.sh` | prošlo | četiri dobra potpisa |
| `packages.sh --install-dependencies` | prošlo | 675 paketa, PostgreSQL 18.7 bez klastera, `running`, 0 palih |
| `application.sh --stage-only` | prošlo | identiteti, 10 unit-a, tajne `root 600`, bez markera, sve neaktivno |
| SquashFS inventar u `runtime.sh` | **prošao** | 531 stavka, `7aff1ed1…`, `ro,nosuid,nodev` |
| `systemd-analyze verify` u `runtime.sh` | prošao | bez izlaza, `set -e` |
| Network namespaces i nftables | **palo**, rc=1 | vidi R-2 |
| `database.sh`, migracije, ACL | nije pokrenuto | `/var/lib/kl-pg` ne postoji |
| Kontrolni servisi, API health | nisu pokretani | svih sedam `inactive`, 0 poslova, UDP 12020 slobodan |
| Negativne OS provere, latencija, freshness, DRM/ALSA/MPV | nisu izvršene | |

Dve moje pomoćne provere vratile su `rc=1` zbog greške u samoj proveri (`grep -c` sa nula pogodaka i `findmnt` sa dva cilja). Stanje je zatim potvrđeno ispravnom komandom pre prve instalacione etape.

## Nalaz R-2 · blokira instalaciju

`lab/review/reader.nft`, redovi 2 i 3: poslednje pravilo u lancu napisanom u jednom redu nema `;` pre `}`. nftables 1.0.9 to odbija kao sintaksnu grešku.

Stanje posle pada: `gateway.nft` i `mtx.nft` su učitani, `reader.nft` nije. Svi veth krajevi su `DOWN` i nema ruta.

`nft -c` u gostu, bez učitavanja: `gateway.nft` rc=0, `mtx.nft` rc=0, `reader.nft` rc=1. Kopija sa `accept; }` u redovima 2 i 3 daje rc=0. Preostale komande iz `network.sh` (podizanje veza i ruta) nikad nisu izvršene.

Uzrok propusta: nijedan test ni CI ne proverava nftables fajlove pravim `nft`.

Predlog, nije primenjen: dodati `;` u dva reda, u CI dodati `nft -c -f` nad svim generisanim pravilima u privremenom namespace-u, napraviti novi APP ISO i dobiti nezavisnu potvrdu.

## Otvoreni rizici

- **PR11-GW-1:** timeout drugog sender-a u Gateway CI. Uzrok nije utvrđen. Nije prihvaćen. Pre prvog Start-a potrebno je tehničko zatvaranje ili posebna pisana odluka vlasnika.
- GW-SRT-1 i provenance: prihvaćeni samo za izolovani jednokanalni lab.
- Instalacija paketa nadograđuje `dbus` i traži restart. Restart nije deo vodiča. Proveriti pre negativnih D-Bus i polkit proba.

## Resursi i povratak

Posle pada, bez servisa: 404 MiB od 3915 MiB RAM-a, disk 6,5 od 20 GiB. Potrošnja kontrolnih servisa nije izmerena. Gost je ugašen, `40-rollback.sh` je napravio čist overlay, stari je sačuvan kao `lab01.20261216T233155Z.qcow2.old` (sadrži privatne tajne). Bazni hash je nepromenjen.

## Dokazi

[Dnevnik komandi](evidence/phase1b2.6-continuation/install-transcript.log), snimci [greške](evidence/phase1b2.6-continuation/screenshots/02-reader-nft-greska.png) i [stanja pre gašenja](evidence/phase1b2.6-continuation/screenshots/03-pre-gasenja.png).

Procedura REST Start → Live → Stop nije potvrđena u gostu. Nacrt ostaje u [vodiču](lab-installation.md), odeljci 4 i 5.

---

# Phase 1B.2.6 · praktična instalacija · 16.12.2026.

**Ishod: instalacija nije završena. NO-GO za prvi stvarni Start.** `runtime.sh` je pao u gostu. Gateway nije pokretan, REST Start nije poslat, lifecycle markeri nisu pravljeni.

## Git i CI

[PR #10](https://github.com/Hitman2002/kliper-media-engine/pull/10) je spojen običnim merge commitom `962e7be996438e5d434bbc1d629ee5593899c7cc`. Stablo je identično prihvaćenom `4d3bfe4` ([odluka](reviews/phase1b2.5-pr10-final-codex-2026-12-16.md), [odobrenje vlasnika](reviews/phase1b2.6-owner-risk-acceptance-2026-12-16.md)).

| Workflow na 962e7be | Rezultat |
|---|---|
| [Gateway](https://github.com/Hitman2002/kliper-media-engine/actions/runs/49866042353) | success, pokušaj 1 |
| [Channel Manager](https://github.com/Hitman2002/kliper-media-engine/actions/runs/49866042266) | pokušaj 1 failure (139/140), pokušaj 2 success |

Pao je `test_systemd.SlotTests.test_fence`. Test očekuje da ovlašćenje supervisora nestane odmah posle `worker.close()`. Ono nestaje tek kada PostgreSQL završi sesiju i otpusti advisory lock. Kada se to kašnjenje namerno izazove, test pada na istom redu ([izlaz](evidence/phase1b2.6/ci-fence-repro.log)). Test nije menjan.

## Preflight i mediji

Zamrznuta baza, lanac i prazan overlay, hash oba ISO-a i APP manifesta, `SOURCE_SHA` i oba manifesta su potvrđeni. Host: KVM, 8 niti, 15 GiB slobodne memorije, 830 GiB prostora. Gost: QEMU sa odobrenim UUID, samo `lo`, Ubuntu 24.04.5, 475 paketa, bez Kliper jedinica.

## Koraci u gostu

| Korak | Status |
|---|---|
| Boot, read-only mount oba medijuma, kontrolne sume | prošlo |
| Offline APT simulacija | prošlo, 43 nadogradnje, 200 novih, 0 uklanjanja |
| Instalacija zavisnosti, PostgreSQL 18.7 bez main klastera | prošlo |
| `application.sh --stage-only`: venv, identiteti (B1), jedinice, polkit, tajne | prošlo |
| `runtime.sh --prepare-empty-slot` | **palo**, rc=1 na proveri inventara |
| `database.sh` (prvi poziv) | prošao, ali je pokrenut posle pada, vidi ispod |
| `database.sh` (drugi poziv), ACL i uloge | nije izvršeno |
| netns, nftables, `systemd-analyze verify` | nije izvršeno |
| API, MediaMTX, authority, broker, supervisor | nisu pokretani |
| Negativne OS provere, latencija, freshness, DRM/ALSA/MPV | nisu izvršene |

**Odstupanje izvršioca:** pomoćna skripta nije prenosila neuspeh komande, pa je `database.sh` pokrenut posle pada `runtime.sh`, suprotno pravilu o zaustavljanju. Izvršen je samo u overlay-u koji je zatim odbačen. Skripta je ispravljena.

Jedan dug red je pri kucanju preko QMP-a izobličen (zadržan Shift) i Bash ga je odbio kao sintaksnu grešku. Kucanje je usporeno, a prenos proveren sumom.

## Nalaz R-1 · blokira instalaciju

`lab/review/artifact_check.py`, `disk_records`: `os.listxattr` na montiranom SquashFS-u bez xattr tabele za direktorijume vraća `ENOTSUP`, a izuzetak se ne obrađuje.

Dijagnostika samo za čitanje ([skripta](evidence/phase1b2.6/diag_xattr.py.txt)): kada se `ENOTSUP` tumači kao prazna lista, inventar je `7aff1ed1fb11a1802b41e4ea153d5405de92e805ff3340e8d05db0b32e5fa956`, tačno očekivan. Rootfs je ispravan, greška je u proveri.

Testovi je nisu uhvatili jer instalacioni testovi koriste dvojnike umesto Python-a, a inventar nije proveravan nad montiranim SquashFS-om.

Predlog, nije primenjen: u `disk_records` samo `errno.ENOTSUP` iz `listxattr` tumačiti kao „nema atributa", ostale greške propustiti, dodati regresiju i proveru nad stvarno montiranim SquashFS-om. Potrebni su novi APP ISO i nezavisna potvrda.

## Ispravke posle pada · čekaju nezavisnu potvrdu

- **R-1:** `disk_attrs` u `artifact_check.py` samo `ENOTSUP` iz `listxattr` tumači kao „nema atributa". Druge greške i dalje prekidaju proveru. Regresije: simuliran `ENOTSUP`, `EIO`/`EACCES`/`ENODATA`, i u CI-ju poređenje stvarno montiranog SquashFS-a sa izvornim stablom.
- **test_fence:** testovi posle `close()` čekaju da PostgreSQL otpusti advisory lock (`DatabaseFixture.close_worker`). Produkcioni kod radnika nije menjan.
- Lokalno: 143 testa kontrolnog sloja (1 preskočen jer traži montiran SquashFS) i 79 razvojnih. Namerno zakašnjeno gašenje sesije više ne obara `test_fence`.
- Koraci posle `runtime.sh` još nikad nisu izvršeni u gostu, pa mogu postojati dalji nalazi.

Pre ponovljene instalacije stari `offline/KLIPER_APP.iso` preimenovati, ne prepisivati.

## Resursi

Samo PostgreSQL, posle instalacije: 448 MiB od 3915 MiB RAM-a, swap 0, disk 6,5 od 20 GiB. Potrošnja kontrolnih servisa i margina za gateway, izvor i MPV nisu izmereni.

## Povratak

Gost je ugašen, `40-rollback.sh` je napravio čist overlay, stari je sačuvan kao `lab01.20261216T183534Z.qcow2.old` (sadrži privatne tajne). Bazni hash je nepromenjen.

## Dokazi

[Dnevnik komandi](evidence/phase1b2.6/install-transcript.log) i snimci konzole: [zavisnosti](evidence/phase1b2.6/screenshots/01-zavisnosti.png), [pad runtime.sh](evidence/phase1b2.6/screenshots/02-runtime-pad.png), [dijagnoza](evidence/phase1b2.6/screenshots/03-dijagnoza.png), [resursi](evidence/phase1b2.6/screenshots/04-resursi-pre-gasenja.png). Snimci API readiness-a, aktivnih servisa i praznog slota ne postoje jer se do njih nije stiglo.

Komande za REST Start i Live proceduru nisu pripremljene kao proverene. Daju se posle potpune instalacije.
