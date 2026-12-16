# Lokalna instalacija · kontrolni servis 1B.1

Koristi čist checkout, Linux, Python 3.12 i lokalni Docker Engine. API sluša samo na loopback-u. UDP opseg za razvoj je 12020–12029. Pokretanje API-ja ne otvara UDP sokete. Podrazumevani produkcioni opseg 10020–10029 je konfiguracioni profil i nije dozvola za korišćenje tog opsega na zajedničkom serveru.

Iz korena repozitorijuma napravi virtualno okruženje van repozitorijuma.

```bash
umask 077
export KLIPER_CONTROL_DIR="$(mktemp -d "${XDG_STATE_HOME:-$HOME/.local/state}/kliper-control.XXXXXXXX")"
python3 -m venv "$KLIPER_CONTROL_DIR/venv"
source "$KLIPER_CONTROL_DIR/venv/bin/activate"
python -m pip install --require-hashes -r control_plane/requirements-runtime.lock
export KLIPER_PROFILE=local
```

Roditeljski `XDG_STATE_HOME` ili `$HOME/.local/state` mora postojati. Proveri da su TCP 15432 i 18081 slobodni. Ako su zauzeti, izaberi slobodne loopback portove i uskladi donje komande i DSN. Koristi postojeći lokalni guard. Ako moraš da napraviš opt-in, opozovi samo svoj marker kada završiš sa sopstvenim resursima.

```bash
PYTHONPATH=dev python -c 'import local_docker; local_docker.require_local()'
export KLIPER_DATABASE_FILE="$KLIPER_CONTROL_DIR/database"
export KLIPER_FERNET_FILE="$KLIPER_CONTROL_DIR/fernet"
export KLIPER_CREDENTIALS_FILE="$KLIPER_CONTROL_DIR/credentials.json"
python - <<'PY'
from hashlib import sha256
import json, os
from pathlib import Path
from secrets import token_hex, token_urlsafe
from cryptography.fernet import Fernet

root = Path(os.environ["KLIPER_CONTROL_DIR"])
def store(name, data):
    with (root / name).open("x") as file:
        file.write(data + "\n")

password = token_hex(24)
store("postgres-password", password)
store("admin", f"postgresql://postgres:{password}@127.0.0.1:15432/kliper")
store("fernet", Fernet.generate_key().decode())
credentials = []
for role in ("monitor", "manage"):
    token = token_urlsafe(32)
    store(role + ".curl", 'header = "Authorization: Bearer ' + token + '"')
    credentials.append(dict(actor="local-" + role, role=role, digest=sha256(token.encode()).hexdigest()))
store("credentials.json", json.dumps(credentials))
PY
```

Lokalna baza koristi odvojeni kontejner, automatski generisano ime i imenovani volumen. Ovaj primer koristi administratorsku ulogu samo za namensku lokalnu bazu. Za stvarno okruženje pripremiti odvojene runtime i migration naloge, backup i TLS.

```bash
pgimage=postgres:18.7@sha256:64c8b0d31e4ab6ea665e8426ea406a94bf52de3c05b3a4a8bf713704eefa9328
docker --host unix:///var/run/docker.sock pull "$pgimage"
pgvolume="$(docker --host unix:///var/run/docker.sock volume create --label io.kliper.control-local=true)"
docker --host unix:///var/run/docker.sock run -d --pull never \
  --label io.kliper.control-local=true --memory 512m \
  -p 127.0.0.1:15432:5432 \
  -v "$pgvolume:/var/lib/postgresql" \
  -v "$KLIPER_CONTROL_DIR/postgres-password:/run/secrets/pg-password:ro" \
  -e POSTGRES_PASSWORD_FILE=/run/secrets/pg-password -e POSTGRES_DB=kliper \
  "$pgimage" >"$KLIPER_CONTROL_DIR/container-id"
```

Sačekaj da je PostgreSQL spreman, zatim primeni migracije i pokreni API. Ako image ne može da pročita bind-mounted secret, proveri podršku lokalnog Docker-a za vlasništvo bind mount-a. Zadrži host fajl u privatnom direktorijumu.

```bash
# Samo jednom u novom namenskom klasteru, iz korena checkout-a.
python - <<'PYBOOT'
from pathlib import Path
from secrets import token_hex
import os, psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo
root = Path(os.environ["KLIPER_CONTROL_DIR"])
admin = (root / "admin").read_text().strip()
with psycopg.connect(admin) as db:
    db.execute(Path("control_plane/bootstrap.sql").read_text())
    db.execute(Path("control_plane/database_acl.sql").read_text())
    for role, name in [("kl_migrator","migrator"),("kl_api","database")]:
        password = token_hex(24)
        db.execute(sql.SQL("ALTER ROLE {} PASSWORD {}").format(sql.Identifier(role),sql.Literal(password)))
        with (root / name).open("x") as target:
            target.write(make_conninfo(admin,user=role,password=password))
PYBOOT
KLIPER_DATABASE_FILE="$KLIPER_CONTROL_DIR/migrator" python -m control_plane.database migrate
python -m uvicorn control_plane.app:create_app --factory --host 127.0.0.1 --port 18081 --no-access-log
```

| URL | Namena |
|---|---|
| http://127.0.0.1:18081/health/live | Proces API-ja odgovara |
| http://127.0.0.1:18081/health/ready | Dostupne su tabele kontrolnog servisa |
| http://127.0.0.1:18081/docs | Swagger UI |
| http://127.0.0.1:18081/openapi.json | OpenAPI ugovor |
| http://127.0.0.1:18081/api/v1/channels | Kanali uz Bearer token |

Dvostepeno gašenje čuva perzistenciju. Zaustavi Uvicorn sa Ctrl+C. Proveri ID i oznaku svog PostgreSQL kontejnera pre `docker --host unix:///var/run/docker.sock stop <id>`. Ponovni `start` istog kontejnera koristi isti volumen. Nemoj zamenjivati Fernet ključ dok postoje šifrovane vrednosti. Bazu i ključ bekapuj odvojeno uz kontrolu pristupa. [Troubleshooting](phase1b1-troubleshooting.md)

Hash lock je proveren za Linux x86_64 i CPython 3.12. Testni lock je `control_plane/requirements-test.lock`. Posle nadogradnje primeni migraciju 002 pre pokretanja API-ja. Lokalni Caller koristi kanonsku IPv4 loopback adresu. U budućem produkcionom okruženju operater podešava `KLIPER_CALLER_EGRESS_CIDRS` kao listu odobrenih IPv4 mreža odvojenih zarezom. Postavka ne pokreće gateway. [ADR](adr-phase1b2-supervisor.md)

## Povratak pre migracije 002

Pre nadogradnje zaustavi upise u namensku bazu. Napravi konzistentan PostgreSQL backup i proveri obnovu u odvojenoj lokalnoj bazi. Sačuvaj verzije API-ja i šeme, vreme bekapa, Fernet ključ i kontrolne sume u odvojenim privatnim lokacijama. Za povratak zamrzni upise, bekapuj i trenutno stanje radi analize, obnovi backup pre 002 u novoj izolovanoj bazi i pokreni kompatibilni API iz prethodne verzije. Proveri šemu, readiness, čitanje kanala, audit i mogućnost čitanja šifrovanih vrednosti pre promene DSN-a. Migracija 001 ostaje nepromenjena. Povratak starog API-ja direktno nad bazom sa 002 nije podržan. Restore iz starijeg snapshot-a gubi konfiguraciju i audit unete posle bekapa, pa ih posebno popiši i potvrdi plan ručnog prenosa pre prebacivanja. Produkcioni backup i restore zahtevaju zasebnu probu.

## Nadogradnja 003

Zaustaviti upise u namensku bazu, bekapovati bazu i odvojeno originalni ključ. Proveriti restore i odsustvo prethodnih klasterskih uloga kl_*. Bootstrap prenosi vlasništvo postojećih tabela. Koristiti originalni ključ i zasebne DSN fajlove za migrator i API. Administrator uklanja stara runtime prava i proverava matricu privilegija. Supervisor i auditor ostaju bez lozinki do zasebnog podešavanja. Vraćanje na 002 zahteva obnovu bekapa u odvojenom klasteru uz odgovarajuću verziju API-ja i popis naknadnih promena koje bi bile izgubljene.

### Obnova 003

DBA najpre izoluje cilj od svih aplikacionih veza. Sačuvati privatni dump u custom formatu, manifest verzija, vlasnika i članstava i odvojeni ključ. Na novom namenskom klasteru kreirati uloge sa istim NOLOGIN i članstvima kroz bootstrap.sql pre vraćanja objekata. U istom klasteru proveriti postojeće uloge umesto ponovnog kreiranja. Koristiti pg_restore --exit-on-error uz vlasništvo i grantove. Pre pristupa servisa obavezno izvršiti control_plane/database_acl.sql kao DBA i proveriti efektivne privilegije prema test_restore_runtime_acl, uključujući odsustvo TEMP i prava zauzimanja advisory brava. Obnoviti privatne pristupne podatke i proveriti readiness i checksum. Ne aktivirati stare poslove bez usklađivanja identiteta i boot-a.

Stara razvojna 003 ima drugi checksum. Za testove kreirati nov namenski klaster sa slobodnim loopback portom, bootstrap, ACL i originalne migracije iz istog checkout-a. Ako su podaci potrebni, sačuvati stari klaster i koristiti provereni pre-003 backup u zasebnoj bazi. Ne menjati schema_migrations i ne prepisivati postojeću 003 bazu. Direktna nadogradnja stare razvojne 003 nije podržana.

### Nadogradnja 004 → 005 u izolovanoj bazi

Za nov klaster koristiti bootstrap.sql i database_acl.sql pa migrate. Za postojeću 004 zamrznuti izmene, sačuvati provereni pg_dump i uloge, proveriti checksum 001–004 i odsustvo aktivnih operacija. DBA pre 005 kreira zaseban kl_authority LOGIN bez članstava i privilegija kreiranja i primenjuje database_acl.sql samo na namenskoj bazi. Bez naloga migracija mora propasti. Runtime login koristi privatni DSN za Unix socket kroz LoadCredential. Pokrenuti migrator pa proveru readiness sa istim ključem i verzijom koda. Za rollback obnoviti 004 backup u izdvojenoj bazi, proveriti audit i pravo korišćenja uz odgovarajući 004 kod. Obnova može izgubiti kasnije promene. Ne brisati proof ili lease redove ručno. Ne koristiti staru verziju za upravljanje stvarnim procesom.
