# Izolovani CI dokaz — run #7

Izvor: [GitHub Actions run #7](https://github.com/Hitman2002/kliper-media-engine/actions/runs/49041467833), commit `85c1ea9c1fa742ac5f5bafe72edb31fb5a9b7065`. Runner: `ubuntu-24.04`; zajednički radni server nije korišćen.

| Provera | Ishod |
|---|---|
| Gateway image build (`-Werror`, Alpine 3.20.3, libsrt 1.5.3-r0) | uspešno; lokalni CI image ID `sha256:b661760078e895d2d53189c9c9728aa456b5a3e5d3c13d79a8e3704bc3179ac7` |
| Testni SRT peer image build | uspešno; lokalni CI image ID `sha256:be45c9b59acd22a9e447f867e098c2820565e22276c8b79dd6e9831eb8eb3c4b` |
| Pinovani FFmpeg image, SRT protokol | uspešno |
| `test_caller_with_and_without_id` | uspešno, oba režima i Caller reconnect |
| `test_listener_id_matrix` | uspešno, 11 podslučajeva |
| `test_cidr_denial` | uspešno |
| `test_wrong_passphrase_and_secret_redaction` | uspešno |
| `test_second_caller_rejected` | uspešno |
| `test_reconnect_port_and_shutdown` | uspešno |
| `test_invalid_config` | uspešno |

Ukupno: `Ran 7 tests in 28.946s — OK`. Test koristi `ffprobe` da potvrdi audio i video tok u primljenom MPEG-TS fajlu. Odbijanje se proverava neuspešnim SRT sender izlazom; testovi ne štampaju tajne ni pune ID vrednosti u evidenciju. Image ID je rezultat lokalnog CI build-a, nije registry digest spreman za deployment.
