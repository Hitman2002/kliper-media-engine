# DVR-TAIL-1.1: paket za nezavisnu reviziju

Kandidat: PR #45 (draft). Okruženje dokaza: Ubuntu 24.04, ffmpeg/ffprobe 6.1.1-3ubuntu5, Python 3.12.3 (venv sa `fastapi`, `httpx`, `jsonschema`, `pydantic`, `uvicorn`). Svi skriptovi se pokreću iz korena repozitorijuma sa `PYTHONPATH=.`, pišu samo u privremene direktorijume i ne dotiču mrežu. **Opseg: H.264 + AAC, ffmpeg mpegts muksor** (vidi `docs/dvr-tail-1.md`).

| Zahtev | Dokaz | Komanda | Rezultat (log) |
|---|---|---|---|
| T1/T2 (1.3): 160 kontrola, per-stream dekodiranje | `controls_160.py` | `... controls_160.py continue` / `gone` | oba 0/160 oštećenih, 0 izgubljenih jedinica; pre ispravke 12 u `v1_1/controls-gone.t1-before-fix.log` |
| Granica PES-a odgovara validnom dekodiranom sadržaju | `proof_boundary.py` | `python3 docs/evidence/dvr-tail-1/proof_boundary.py 8 320x240 60` (i `12 640x360 60`) | 0 lažno „celih” na svakom rezu; 60/60 čisto, 60/60 nepotpunih oštećeno (`proof_boundary-*.log`) |
| 160 ciljnih kontrola | `controls_160.py` | `... controls_160.py continue` / `gone` / `legacy` | 0/160, 0/160, 150/160 oštećeno (`controls-*.log`) |
| Stop latencija | `latency_stop.py` | `... latency_stop.py 20 14` | p50/max: staro 0,15/0,22 s; 0,29/0,39 s; 0,36/0,47 s (`latency.log`) |
| Performanse | `bench_packet.py` | `... bench_packet.py 7` | u šumu, najgore 1,6 µs/paket (`bench.log`) |
| Ostali putevi zatvaranja | `dvr/tests/test_tail.py` | `python3 -m unittest dvr.tests.test_tail` | 10/10 |
| Contract v2.0 150/150 bez izmene tvrdnji | `dvr/tests/test_contract_v2.py::WrapTest` | `python3 -m unittest discover -s dvr/tests -t .` | 283/283 |
| Raniji dokazi i prva verzija | `v1/` | — | sačuvano nepromenjeno |
| CI pad Gateway koraka | `ci-gateway-apt-pin.md` | `gh workflow run dvr-ci.yml --ref feature/local-media-pipeline` | reprodukovano na osnovi |

`SHA256SUMS` sadrži heševe svih skriptova i logova u ovom direktorijumu (osim `v1/`, koji ima svoj `SHA256SUMS`). Dizajn-nezavisno: PR #30 (F2) nije dirnut.
