# Izolovani CI dokaz — run #6

Izvor: [GitHub Actions run #6](https://github.com/Hitman2002/kliper-media-engine/actions/runs/49041277754), commit `dbbe50367c329e09f80ce8c9e725f779a9659c4c`. Runner: `ubuntu-24.04`; zajednički radni server nije korišćen.

| Provera | Ishod |
|---|---|
| Gateway image build (`-Werror`, Alpine 3.20.3, libsrt 1.5.3-r0) | uspešno; lokalni CI image ID `sha256:a063f39219c357956f27869ac919e63b3e248b869ff193c35868b6051201ce8c` |
| Testni SRT peer image build | uspešno; lokalni CI image ID `sha256:f759eac171d75c6dd954286ea5b7927a603209b6821347f594137d78b67857c3` |
| Pinovani FFmpeg image, SRT protokol | uspešno |
| `test_caller_with_and_without_id` | uspešno, oba režima |
| `test_listener_id_matrix` | uspešno, 11 podslučajeva |
| `test_cidr_denial` | uspešno |
| `test_wrong_passphrase_and_secret_redaction` | uspešno |
| `test_second_caller_rejected` | uspešno |
| `test_reconnect_port_and_shutdown` | uspešno |
| `test_invalid_config` | uspešno |

Ukupno: `Ran 7 tests in 35.125s — OK`. Test koristi `ffprobe` da potvrdi audio i video tok u primljenom MPEG-TS fajlu. Odbijanje se proverava neuspešnim SRT sender izlazom; testovi ne štampaju tajne ni pune ID vrednosti u evidenciju. Image ID je rezultat lokalnog CI build-a, nije registry digest spreman za deployment.
