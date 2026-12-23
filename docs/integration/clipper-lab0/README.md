# Clipper LAB-0A: priprema integracije (Phase 3A.1)

Status: **priprema, ništa nije izvršeno u laboratoriji.** Nema boot-a VM-a, ISO-a, paketa, REST Start-a, zajedničkog testa ni pristupa radnom serveru. Paket 3 i Caller test ostaju NO-GO i **LAB-0A od njih ne zavisi**: svih šest endpointa postoji u kodu koji je već instaliran u VM-u (paket 2, `aed40df`), a gateway ostaje `stopped`.

LAB-0A je samo čitanje: Clipper backend sa `monitor` identitetom čita stanje slota 01 i dokazuje da ne može da menja ništa. LAB-0B (playback grant i HLS lanac) je ovde samo predlog ugovora.

| Dokument | Sadržaj (tačke zadatka) |
|---|---|
| [01-build-i-artefakti.md](01-build-i-artefakti.md) | Potvrđen Engine build, SHA i hashovi (1) |
| [02-mreza-i-identiteti.md](02-mreza-i-identiteti.md) | Izolovana mreža, adresa i port (2), UUID slota 01 (3), `monitor` identitet i njegova granica (4), razmena kredencijala (10) |
| [03-api-ugovor.md](03-api-ugovor.md) | Šest GET endpointa i odgovori (5), pouzdanost i zastarelost (6), stabilno i dinamičko (6a), matrica HTTP odgovora (7), negativne probe (8) |
| [evidence/phase3a14/README.md](evidence/phase3a14/README.md) | Originalne nezavisne reprodukcije L-1, L-2, L-3 pre i posle (3A.1.4); starije: [l1-l3-before-after.txt](evidence/l1-l3-before-after.txt) |
| [manifest.template.json](manifest.template.json) | Zajednički manifest verzija i hasheva |
| [04-lab0a-test-plan.md](04-lab0a-test-plan.md) | Izvršni plan, blokade, prekid, čišćenje (9) |
| [05-lab0b-playback-grant.md](05-lab0b-playback-grant.md) | Predlog minimalnog ugovora i zaštite HLS lanca (11) |
| [examples/](examples/) | Izlaz probe: samo dozvoljena polja i redigovani rezultati ([šta jesu i šta nisu](03-api-ugovor.md#5-odgovori-i-šta-se-beleži)) |
| [probe/clipper_lab0a_probe.py](probe/clipper_lab0a_probe.py) | Isti alat za lokalni test i za LAB-0A. Tokeni se čitaju iz fajla i nikad se ne ispisuju |
| [evidence/](evidence/) | Izlaz testova |

## Potvrđen ugovor i preostale blokade

Potvrđen je skup od šest GET endpointa (`/health/live`, `/health/ready`, `/api/v1/channels`, `/api/v1/channels/{channel_id}`, `.../status`, `.../telemetry`). Ne dodaju se REST rute. Mrežni put do gosta ne postoji (`-nic none`, API na loopback-u gosta): predlog je u [02](02-mreza-i-identiteti.md) i traži zaseban plan, rotaciju lozinke (SEC-INC-LAB-1) i odobrenje. Sve blokade su u [04](04-lab0a-test-plan.md#preostale-blokade-sve-moraju-biti-zatvorene-svaka-posebnim-odobrenjem).

## Šta ostaje zabranjeno do novog odobrenja

Merge ovog PR-a, boot VM-a, ISO, primena paketa, REST Start, stvarni zajednički test, bilo kakav mrežni pristup gostu pre rotacije lozinke (SEC-INC-LAB-1), radni server. PR11-GW-1, B2-LAB-1, N-1 i PR #18 ostaju otvoreni i odvojeni.
