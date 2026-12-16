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
