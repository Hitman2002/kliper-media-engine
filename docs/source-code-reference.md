# Source Code Reference

Referenca opisuje nove relevantne izvorne fajlove od Phase 1B.1. Uz svaki konkretan modul dodaj putanju, namenu, odgovornosti, glavne funkcije ili javni interfejs, zavisnosti i pripadajuće testove. Indeks starijih komponenata omogućava navigaciju do postojeće dokumentacije. [Navigacioni indeks](repository-index.md)

| Datoteka | Namena i odgovornosti | Glavni interfejsi | Zavisnosti i provera |
|---|---|---|---|
| [control_plane/app.py](../control_plane/app.py) | HTTP rute, kontrola prava, redakcija grešaka, OpenAPI i health | `create_app`, rute i modeli odgovora | FastAPI, settings, database, models. PostgreSQL API testovi za prava, bezbedne greške i odložene operacije. |
| [control_plane/models.py](../control_plane/models.py) | Tipovi konfiguracije i invarijante SRT režima | `Config`, `ConfigWrite`, `ChannelCreate`, `Channel`, `Status`, `Telemetry` | Pydantic i standardna biblioteka. API testovi za Caller/Listener, Stream ID, port i rollback. |
| [control_plane/settings.py](../control_plane/settings.py) | Čitanje privatnih fajlova, konfiguracija i provera hashovanih tokena | `private_file`, `Settings.load`, `Settings.authenticate` | Fernet i standardna biblioteka. API test prava, tajni i pokretanja novog procesa. |
| [control_plane/database.py](../control_plane/database.py) | Migracije sa checksumom, redakcija reprezentacije baze, transakcije za konfiguraciju i audit | `connect`, `migrate`, `get_channel`, `list_channels`, `save_channel`, CLI `migrate` | psycopg, PostgreSQL, modeli i settings. Testovi konkurentnosti, šifrovanja, ponovljive migracije i restartovanja. |
| [control_plane/migrations/001_channels.sql](../control_plane/migrations/001_channels.sql) | Slotovi, jedinstvena aktivna UDP rezervacija i audit istorija | `channels`, `channels_enabled_udp_port`, `channel_audit` | PostgreSQL migrator. Testovi ograničenja, konflikta i audita. |
| [control_plane/tests/test_api.py](../control_plane/tests/test_api.py) | Integracija sa namenskim PostgreSQL kontejnerom i stvarnim restartom API i DB procesa | `ChannelApiTests` | unittest, httpx, FastAPI TestClient i Docker isključivo u testu. Izvršava se lokalno i u CI-ju. |
| [control-plane-ci.yml](../.github/workflows/control-plane-ci.yml) | Pokreće lint, format, izolovanu PostgreSQL integraciju i postojeće razvojne testove | GitHub Actions posao `postgres` | Zaključana PG slika i Python 3.12. Provera na novoj grani i PR-u. |

[Runtime zavisnosti](../control_plane/requirements.txt) i [test zavisnosti](../control_plane/requirements-test.txt) drže direktne verzije. Prioritet je mali broj zavisnosti, jasna odgovornost i proverljiv razlog za uvođenje novog paketa.
