# GATEWAY-SEC-1 — rezultati lokalnih provera

Osnova: `265d0fd` (`feature/local-media-pipeline`). Lokalni image-i nose tag `kliper-sec1:*`; identitet je u `logs/artifact-identity.txt`.

## Identitet testiranih artefakata

- libsrt 1.5.7, commit `899348d8318eb9a3c5a5b6ec43c4a1114288773a`, tree `95b14102…`, manifest `b9f02b8c…99ea1` (proveren u build-u).
- Alpine image: 3.24.4, `sha256:f59abe65…c71bf`. Release image `sha256:a903e204…`, SHA-256 `libsrt.so.1.5.7` u njemu `4b437334…8043` (isti u dva izgradnje bez keša, `logs/reproducibility2.txt`).
- Ubuntu sanitizer image po digest-u iz Dockerfile-a; libsrt iz istog izvora, SHA-256 `ae490643…a13c` (drugi kompajler, zato drugačiji hash).

## Dve serije

1. **Prva serija** je pokrenuta na image-ima izgrađenim pre izmene za reproducibilnost build-a (libsrt SHA-256 `da2802ff…`). Izvor, verzija i opcije su iste; razlika je samo putanja u debug informacijama i build-id.
2. **Završna serija** (`run-regressions.sh`, `logs/final-summary.txt`) je pokrenuta na konačnim image-ima iz `logs/artifact-identity.txt`. Rezultat: sve grupe `rc=0` osim pune serije, gde je jedini pad `test_pilot_isolation`. Hooks 19/19, ASan/UBSan 37/37, integritet 60 s 2/2 identičan (67.523.960 i 67.524.148 B, decode rc 0/0).

## Ispravka posle prvog CI-ja

Prvi GitHub CI je pao u koraku „Stop the real gateway under real systemd" (4 testa, `gateway did not reach the expected state`). Uzrok je moja izmena: `test_systemd_stop.py` kopira iz image-a samo `lib`, `usr/lib` i binarni fajl, a libsrt je sada u `/usr/local/lib`, pa loader nije mogao da ga nađe. Test je ispravljen (kopira `usr/local/lib` i dodaje ga u putanju biblioteka). **Moje lokalne serije ovaj test nisu izvršavale** (traži `KLIPER_TEST_SYSTEMD`); to je bila rupa u mojoj proveri. Sada: `logs/systemd-stop.log`, 4/4 OK sa `KLIPER_TEST_SYSTEMD=user`.

## Prva serija

| Grupa | Rezultat |
|---|---|
| `test_libsrt_version.py` (Gateway, peer, sanitizer) | 6/6 OK |
| Pun paket na release image-u (Listener, Caller, oporavak, 100 handshake-ova, `test_broadcast` 60 s `-xerror`, itd.) | 107 testova, 17 preskočeno (zahtevaju test-only image), **1 pad: `test_pilot_isolation`** |
| Hooks image: partial_disk_writes, peer_gone + fatal_option, writer_lock, remediation | 1 + 2 + 8 + 8 OK |
| ASan/UBSan hooks: writer_lock, remediation, peer_gone | 8 + 8 + 2 OK |
| ASan/UBSan: r4, r5, shutdown, acceptance, caller_attempt_limit | 1 + 1 + 1 + 11 + 6 OK, bez sanitizer nalaza |
| 60 s tok, SHA-256 poslato = primljeno, `-xerror` dekodiranje | 2/2 identično, 67.523.960 B, decode rc 0/0 |
| Negativna kontrola: `test_libsrt_version.py` na starom image-u (1.5.3) | pada: `1.5.3 != 1.5.7` |

## Lokalni pad koji nije prikriven

`test_pilot_isolation.test_pilot_operations_preserve_staging_fixture` pada lokalno sa porukom `isolation test requires local Docker Desktop or GitHub runner`. Test se samostalno odbija da radi na Docker engine-u ove mašine (nije `docker-desktop`, a `GITHUB_ACTIONS` nije postavljen). To nije potvrda ni opovrgavanje: **test mora uspešno proći na GitHub runneru (CI) pre prihvatanja.** Isti pad postoji na osnovi bez ove izmene.

## Šta nije proveravano

- Produkciono ponašanje na stvarnim kanalima, VM i radni server (zabranjeno).
- Reproducibilnost Ubuntu sanitizer image-a (nije tražena).
- Poznati otvoreni rizik iz ranijih faza: uzrok `decode_rc=183` i dalje nije potvrđen.
