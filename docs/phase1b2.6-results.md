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
