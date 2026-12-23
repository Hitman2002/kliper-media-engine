# Dokazi dizajna ADAPTER-1 F2 v4 (nije produkcioni kod)

Svi fajlovi su **privremeni nezavisni modeli i lokalne probe** za reviziju dizajna `docs/adapter1-f2-design.md` (v4). Nijedan ne implementira F2.1–F2.5. Pišu samo u privatne privremene direktorijume; ne diraju radni server, Docker, mrežu ni produkcione resurse.

Priprema (izolovan venv): `python3 -m venv v && v/bin/pip install fastapi httpx jsonschema pydantic uvicorn`.

| Naredba (iz korena repoa) | Datoteka rezultata |
|---|---|
| `python3 docs/evidence/adapter1-f2-v4/f2_quota_model.py` | `f2_quota_model.log` (bez uvoza `dvr/`; nekoliko minuta) |
| `python3 docs/evidence/adapter1-f2-v4/f2_migration_model.py` | `f2_migration_model.log` |
| `PYTHONPATH=. python3 docs/evidence/adapter1-f2-v4/f2_space_probe.py` | `f2_space_probe.log` |
| `PYTHONPATH=. python3 docs/evidence/adapter1-f2-v4/f2_trigger_probe.py` | `f2_trigger_probe.log` |
| `PYTHONPATH=. python3 docs/evidence/adapter1-f2-v4/f2_include_unlisted_probe.py` | `f2_include_unlisted_probe.log` (prototip tela playliste, O-4; nije kod rute) |
| `python3 docs/evidence/adapter1-f2-v4/f2_quota_model_v5.py` | `f2_quota_model_v5.log` (stvarna mehanika upisa; ~7 min) |
| `PYTHONPATH=. python3 docs/evidence/adapter1-f2-v4/f2_segment_cap_probe.py 400` | `f2_segment_cap_probe.log` (pravi `SessionWriter`, 87 B) |
| `python3 docs/evidence/adapter1-f2-v4/f2_migration_model_v5.py` | `f2_migration_model_v5.log` (abort i merge sa podacima, negativne kontrole) |
| `PYTHONPATH=. python3 docs/evidence/adapter1-f2-v4/f2_hls_revision_probe.py` | `f2_hls_revision_probe.log` (prototip nepromenljivih revizija) |
| `python3 docs/evidence/adapter1-f2-v4/f2_capability_probe.py` | `f2_capability_probe.log` (samo lokalni fajl-sistem; nije dokaz A3) |

`reviewer_*.reproduced.*` su izlazi recenzentovih skripti (`reviewer_scripts.sha256`) pokrenutih nad našim `dvr/`; `existing_code_facts.log` su reference `file:line` u zatečenom kodu. Ograničenja svake provere su u odeljku 12 dizajna.

Izvršeni modeli v4 (`f2_quota_model.py`, `f2_migration_model.py`) su zadržani radi poređenja; **v5 modeli ih zamenjuju kao dokaz** (v4 nametao granicu segmenta i ne pamtio istoriju kopija).
