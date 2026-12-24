# Sledeća faza: instalacioni paketi i offline distribucija (predlog)

Status: priprema. Ništa odavde nije implementirano. Osnova: `b7667e4` (merge PR #38).
Redosled prati roadmap: build i offline ulazi (RE-1.3) prethode instalaciji (RE-2).

## Šta danas postoji

| Modul | Isporučivo | Šta nedostaje za paket |
|---|---|---|
| gateway | image iz `gateway/Dockerfile`, inventar u `installed.json` | PR #37 menja izvor libsrt-a; alat ga još ne prihvata; atestacija je zastarela i neodobrena |
| control_plane | Python kod, `requirements-runtime.lock`, migracije | wheel-ovi arhivirani po ABI; sistemski paket za `gi`; produkcioni unit-i |
| dvr | Python kod, uvozi `control_plane` | sopstveni lock (`fastapi`, `pydantic`); ugovor o servisu |
| proxy | Python kod, uvozi `dvr` i `jsonschema` | sopstveni lock; DVR adapter i NVIDIA grana nisu završeni |
| frontend | `package-lock.json`, `npm run build` | build zapis i heševi `dist` |

Unit fajlovi u `lab/` pripadaju laboratoriji i ne isporučuju se kao produkcioni.
Ime `kliper-admin` već nosi frontend paket; alat za instalaciju treba potvrditi pod tim imenom ili preimenovati.

## Koraci

Svaki korak je zaseban draft PR s nezavisnom revizijom.

| Korak | Izlaz | NO-GO ako | Zavisi od |
|---|---|---|---|
| P0 | pravila alata za izvorno građen libsrt (faze, fajlovi van apk paketa, poreklo izvora) | fajl u image-u bez porekla; release CI na PR #37 i dalje crven | konačan SHA PR #37 (opis već primljen) |
| P1 | build zapis i arhiva offline ulaza za frontend i control_plane: wheel-ovi, npm tarball-ovi, osnovni image po digestu, apk fajlovi | gradnja s ugašenom mrežom ne uspe; dve čiste gradnje se neobjašnjivo razlikuju | ništa |
| P2 | verzionisani `.deb` paketi samo s podacima (R5): bez maintainer skripti, unit-a i conffiles; SHA-256 svakog fajla | paket nešto pokreće ili dira podatke; fajl koji nije u manifestu | P1; O1 i O2 za sve što izlazi iz laboratorije |
| P3 | offline APT repozitorijum i provera u jednokratnom Ubuntu 24.04 kontejneru s `--network none` | ijedna spoljna veza; nezatvorene zavisnosti; izmenjen bajt prolazi | P2 |
| P4 | `kliper-admin preflight` i `verify` (samo čitanje) i instalacioni zapis (R6) | provera menja sistem; nepoznata osnova prolazi | P3 |
| P5 | provera na odobrenoj VM: instalacija, ponovljena instalacija, uklanjanje | druga instalacija menja podatke ili tajne; kanal krene sam | P4; posebno odobrenje za VM; R5 i R6 prihvaćeni; O5 |

SBOM i lista licenci (roadmap RE-1.2) rade se uz P1 i P2 i obavezni su pre objave.
Potpisivanje (RE-1.4, odluka O3) nije u ovim koracima: paketi iz P2–P4 su nepotpisani, razvojni i nose Git SHA u verziji.

Prvi korak za odobrenje: **P0** (ulazni opis je dostavljen), uporedo s **P1** za frontend i control_plane.

### Ulaz za P0 (opis Gateway agenta, PR #37 se još menja)

- Faze `libsrt`, `build` i krajnja, na `alpine:3.24.4` po digestu.
- libsrt 1.5.7 nije apk paket: gradi se iz izvora pinovanog u `gateway/libsrt/pin.env` (tag, commit, tree, SHA-256 manifesta).
- Fajlovi van apk paketa u krajnjoj slici: `/usr/local/lib/libsrt.so.1.5.7`, link `libsrt.so.1.5`, `/usr/local/share/kliper/libsrt-build.txt`, `/usr/local/bin/kliper-gateway`.
- Alat treba da potvrdi: nema apk libsrt-a, izvor odgovara `pin.env`, SHA-256 biblioteke odgovara zapisu gradnje.
- OpenSSL je po tom opisu usklađen u PR #37 (3.5.10-r0 u gradnji i izvršavanju). Na integraciji razlika ostaje do njegovog merge-a.

Primer zašto je P1 prvi: post-merge CI na `b7667e4` pao je samo zato što je Ubuntu arhiva zamenila `libc6-dev 8.13` sa `8.14`. Gradnja koja zavisi od javnog repozitorijuma ne može se ponoviti kasnije; ulazi izdanja moraju biti arhivirani.

## Šta offline provera u kontejneru ne dokazuje

systemd, reboot, AppArmor, stvarnu VM osnovu, hardver ni potpis. To ostaje za P5 i kasnije.

## Odluke vlasnika

- **O1** licenca proizvoda i vidljivost repozitorijuma.
- **O2** release grana i šema verzija; do tada se `release/VERSION` ne pravi.
- **O3** čuvanje ključa i alat za potpis.
- **O5** reverse proxy i mrežni pristup administraciji.

## Blokade koje ostaju

`stale_attestation` i `attestation_not_approved` za gateway. `--strict` vraća 5 dok vlasnik atestacije ne izda i ne odobri novu; nijedan korak ih ne uklanja niti zaobilazi. Deployment i radni server nisu u obimu.
