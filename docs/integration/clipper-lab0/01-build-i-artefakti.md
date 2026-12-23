# 1. Potvrđen Engine build, SHA i hashovi artefakata

Izvor: izveštaji prvog Listener testa i primene paketa 2 (20.12.2026). Vrednosti ispod su **izmerene tada**. LAB-0A ih ponovo meri u preflight-u (korak P2 plana) i svako neslaganje je prekid.

## Šta je instalirano u laboratorijskom VM-u

| Stavka | Vrednost |
|---|---|
| Repozitorijum | https://github.com/Hitman2002/kliper-media-engine (javni) |
| Kod u gostu | paket 2 nad `3581146`: `TARGET/SOURCE_SHA` = `aed40df84f1843a43cdf5f1ad66e026eb4e4eaf0` (spojen kao PR #19, `39c73a1`) |
| `PACKAGE_SHA256` paketa 2 | `6f9b74ff9ea9e2cc1e7c9e1587e00bf125c6bbab35369298f2c0b95a833e7738` |
| Prvi paket | `PACKAGE_SHA256` `46bbd7f6…4b04843`, nepromenjen |
| Migracije u bazi | 001 do 006. **Migracija 007 (Caller) nije instalirana i nije potrebna** |
| Čitani endpointi | nepromenjeni od `3581146` (model `Status`, `Telemetry`, `Channel`) |

Najnovija osnova repozitorijuma (`feature/local-media-pipeline`) je `927b284` (spojen PR #24, Caller profil). Ta osnova **nije** u VM-u i ne treba da bude za LAB-0A.

## Hashovi ciljeva paketa 2 (instalirano, `MANIFEST`)

| Fajl u gostu | SHA-256 |
|---|---|
| `worker.py` | `48ea206635dc975a137131fe940355804b92b02e3c2242ff6b14399558915112` |
| `slot_authority.py` | `ce109c5a9081ea18467ad5b97474f383b9c7eb0db7b5ba6d1297e51f4a944677` |
| `lab_service.py` | `add68ed583d491391e30231bdf4cc1eac430ef961e50be4ef796002e52b039b6` |

(isti hash za kopiju u `venv/.../control_plane/` i u `/opt/kliper-lab/control_plane/`).

## Gateway i runtime artefakt (nepromenjeni od prvog paketa, stopped u LAB-0A)

| Artefakt | SHA-256 |
|---|---|
| Gateway ELF | `fe7287f8e27ce9397f692afc011268b8f9e0aac22422b04767c9a9129e016d8b` |
| Runtime rootfs | `7aff1ed1fb11a1802b41e4ea153d5405de92e805ff3340e8d05db0b32e5fa956` |
| `runtime.sqfs` | `b514f5fdcac0af9b3ffc1e911073c182e30c426562d317dc62d24c9c0f47e500` |
| MediaMTX binarni fajl | `0ffb7f18210d08ee38cb16668c4f3a2c96622e69d401119c0026d078a2b89523` |
| `kliper-gw@01.service` | `4a3a65a0d828e6a743f141472bf6bef46cac44cf31d4ad080ad1dded34751491` |
| polkit pravilo | `989f732f39d4e01ba72a2be429df33812663a3702245ccf5e1c9441b7b763f0d` |

## Medijumi i diskovi (host, izmereno pre Listener testa)

`lab01.qcow2` `0720acc3341042ac1acdf950c0008a3cc54b317457b315b34a91beb535ef5c67` · `base.qcow2` `ba9fbd800b49c53291fe488d40f8e26e4901b79a798be55d0e9545104a2c7043` · `KLIPER_APP.iso` `5a6f6ae0e047685ca604cabb98e731618664c2e3d48ce41480e2622a96d5bce0` · `KLIPER_DEPS.iso` `b28473be54b3d56acf4ff167ec9edbd4831c7e7183e271b0182e198677328262` · `aed40df-update/KLIPER_UPDATE.iso` `0963c877caf370fb6d5cc95741e22df7a83fe7c57df966b69d6587232dc9956e`. Diskovi menjaju hash posle svakog pokretanja, pa LAB-0A beleži nov `lab01.qcow2` hash **pre** i **posle** i pravi kopiju pre testa.

## Potvrda pre LAB-0A (korak P2 plana)

Uz svaku vrednost iznad: nov izmeren hash u gostu = vrednost u ovom dokumentu = `MANIFEST`. Pored toga: `AUTO_RECOVERY=False`, `LIMIT=0.1`, `jit=off` i `statement_timeout=80ms`, šest servisa active bez restarta, `/health/ready` ready, slot `stopped`, zakup 0.

Ništa u ovom dokumentu nije izmereno u ovoj fazi; sve je preuzeto iz prihvaćenih izveštaja.
