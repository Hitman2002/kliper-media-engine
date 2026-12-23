# 2. Mreža, identiteti i razmena kredencijala

**Status: predlog za zaseban mrežni plan. Ništa nije realizovano, gostu se ne pristupa.** Gostujući API ostaje na `127.0.0.1:18081` u gostu (`kliper-api.service`, `IPAddressDeny=any`, `IPAddressAllow=localhost`) i VM ostaje na `-nic none` **dok zaseban mrežni plan (ovaj odeljak, posle revizije) ne bude prihvaćen**. Do tada Clipper ne može da stigne do API-ja i LAB-0A se ne izvršava.

## 1. Izolovana laboratorijska mreža

### 1.1 Topologija

```
Clipper backend (isti domaćin) ──TCP──> 127.0.0.1:18181 (domaćin, samo loopback)
        │ QEMU -netdev user,restrict=on,hostfwd=tcp:127.0.0.1:18181-:18082
        ▼
   gost 10.0.2.15:18082  (systemd-socket-proxyd, jedini slušalac na NIC-u)
        │ prosleđuje samo na
        ▼
   gost 127.0.0.1:18081  (API, nepromenjen)
```

- QEMU korisnička mreža sa `restrict=on`: gost ne može da ide ka domaćinu ni ka spoljnom svetu. Nema mosta, tap-a, deljenja, DNS-a ni podrazumevane rute. Jedina veza ka gostu je jedan prosleđen TCP port vezan za **127.0.0.1 domaćina** (nikad `0.0.0.0`).
- Nova su samo dva elementa gosta: proxy jedinica i nft pravila. **API jedinica, `IPAddressDeny`, `IPAddressAllow` i API kod se ne menjaju.**
- Port 18181 (TCP) je slobodan pri poslednjoj proveri i van UDP 11020–11029. Ponovo se proverava u preflight-u.
- Samo Clipper backend na **istom domaćinu**. Clipper na drugoj mašini nije pokriven ovim planom i traži nov plan sa TLS-om.

### 1.2 Ograničenja pristupa

- Gost nft (input): dozvoljen samo TCP 18082 sa `10.0.2.2` (slirp domaćin). Sve ostalo se odbacuje. Izlaz: dozvoljeni samo odgovori na uspostavljene veze ka `10.0.2.2`. Ni jedna druga adresa se ne inicira.
- SSH i svaka druga usluga ne slušaju na `10.0.2.15`. Provera: `ss -ltn` u gostu mora pokazati samo `10.0.2.15:18082` i `127.0.0.1` slušaoce.
- **Preostali rizik, izričito:** bilo koji lokalni proces na domaćinu može da otvori vezu ka `127.0.0.1:18181`. Zaštita je samo bearer token `monitor` uloge (i da je domaćin jednokorisnički radni računar). Zato prozor LAB-0A traje koliko je potrebno, a token je privremen.

### 1.3 Transport (L-1)

Običan HTTP, dozvoljen **samo** zato što saobraćaj ne napušta loopback domaćina i ne prolazi kroz mrežu. Token ide u `Authorization` zaglavlju, ne u URL-u, ne u logu. Bilo koji drugi put (drugi domaćin, LAN, bridge) isključuje ovaj plan. Probe to sprovodi kodom, ne samo dokumentom (`http_call`):

- **Adresa (L-1):** stvarni LAB-0A režim (`http_call`, jedini koji komandna linija dostiže) prihvata **tačno `http://127.0.0.1:18181`** i ništa drugo. Odbijaju se `127.0.0.1:18282`, `127.0.0.2:18181`, `localhost`, `[::1]`, `https`, drugi host ili IP, korisničko ime ili lozinka, putanja, upit i fragment u osnovi. Odbijanje je izlaz 2 pre ijednog zahteva (`REFUSED`).
- **Lokalni fixture testovi** koriste druge portove isključivo kroz `fixture_call`, koji radi samo kad je u okruženju proglašeno izolovano testno okruženje (`KLIPER_LAB0A_FIXTURE_ENV=isolated-local`, postavlja ga samo test modul) i koji komandna linija ne može da pozove. Stvarna transportna klasa je ipak ispitana i na tačnom `127.0.0.1:18181` (`test_the_real_transport_against_the_exact_agreed_endpoint`).
- **Zahtevi:** samo `GET` i samo putanje šest potvrđenih ruta (`/health/live`, `/health/ready`, `/api/v1/channels`, `.../{id}`, `.../{id}/status`, `.../{id}/telemetry`). Svako drugo (metod, putanja, `//host`, apsolutni URL, upit, `..`) baca `TransportRefused` pre slanja.
- **Nema automatskih preusmerenja:** 30x se vraća kao neočekivan odgovor i **ne prati se**, pa token ne može da stigne na drugi host. Run staje i pada.
- **Nema proksija:** promenljive okruženja (`http_proxy` i slične) se ignorišu, da token ne ode posrednicima.
- **Ograničenja:** odgovor najviše 1 MiB, vremensko ograničenje po zahtevu 10 s; bez odgovora, prekoračenje ili greška veze daju kod 0, što nikad nije prolaz.

### 1.4 Preflight pre otvaranja pristupa (samo čitanje)

Domaćin: TCP 18181 slobodan i UDP 11020–11029 slobodni; `qemu-img check`; hash i kopija `lab01.qcow2`; potvrda da nijedan drugi VM ne koristi isti port. Gost (konzola, ne mreža): hashevi iz [01](01-build-i-artefakti.md); `AUTO_RECOVERY=False`; šest servisa active bez restarta; `kliper-api` `ready`; slot `stopped`, zakup 0; `nft list ruleset` sačuvan; `ss -ltn` pre promene.

### 1.5 Rollback

Povratak na `-nic none` argv; uklanjanje proxy jedinice i nft pravila paketom `rollback`; vraćanje diska iz kopije napravljene pre promene ako ispis `nft` ili `ss` ne odgovara sačuvanom; provera da `ss -ltn` u gostu ponovo pokazuje samo loopback. Kopije diskova i stare overlay kopije se ne brišu.

### 1.6 Kriterijumi zatvaranja laboratorijskog pristupa

Pristup je zatvoren tek kad su **svi** ispunjeni: (a) unos `clipper-lab0` uklonjen iz `tokens.json` i `kliper-api` restartovan, a zahtev starim tokenom daje 401; (b) QEMU ponovo sa `-nic none`, na domaćinu `ss -ltn` ne pokazuje 18181; (c) proxy jedinica i nft pravila uklonjena, `nft list ruleset` jednak sačuvanom; (d) Clipper strana potvrdila uništavanje token fajla; (e) disk hash posle zabeležen; (f) zapisnik sa vremenom zatvaranja.

### 1.7 Šta je čisto čitanje, a šta menja stanje gosta

| Vrsta | Radnje | Odobrenje |
|---|---|---|
| **A. Čisto čitanje, bez gosta** | lokalni testovi probe; provera slobodnih portova i `qemu-img check` na domaćinu; poređenje heševa dokumenata | nije potrebno posebno, ali nema pristupa gostu |
| **B. Čitanje u gostu (konzola)** | hashevi, `ss -ltn`, `nft list ruleset`, status servisa, upit sa `monitor.curl` na `127.0.0.1:18081` | boot VM-a mora biti odobren, rotirana lozinka (SEC-INC-LAB-1) |
| **C. Menjaju stanje gosta** | proxy jedinica, nft pravila, nov QEMU argv sa NIC-om, dodavanje unosa u `tokens.json`, restart `kliper-api`, zaustavljanje `kliper-supervisor` (stale proba) | **svaka stavka posebno odobrenje**, kopija diska pre, rollback spreman |

Rotacija laboratorijske lozinke (SEC-INC-LAB-1) ostaje **obavezan preduslov pre omogućavanja mrežnog pristupa**, izvedena lokalno preko konzole, nikad preko mreže.

## 2. API adresa i port

| Strana | Adresa | Status |
|---|---|---|
| Gost, API | `127.0.0.1:18081` | postojeće, nepromenjeno |
| Gost, proxy | `10.0.2.15:18082` | samo u predlogu |
| Domaćin, Clipper klijent | `http://127.0.0.1:18181` | samo u predlogu |

## 3. Identifikacija stvarnog UUID-a slota 01

UUID se **čita iz odgovora Engine-a**, nikad ne izmišlja i ne pogađa. Probe to radi sama (`GET /api/v1/channels`, tačno jedan element sa `slot == 1`, ispravan UUID, jedinstven među kanalima). Neuspeh ili neslaganje je neuspeh probe:

1. nedostaje slot 01, ima ih više, ili `id` nije ispravan UUID → neuspeh;
2. identitet kanala mora odgovarati planu (`mode=listener`, `bind_host=127.0.0.1`, `bind_port=12020`, podesivo parametrima `--expect-*`) → inače neuspeh;
3. opcioni `--channel-id` (UUID dobijen sa konzole gosta) mora biti jednak → inače neuspeh;
4. nezavisna kontrola iz gosta (konzola): isti upit na `127.0.0.1:18081` sa `monitor.curl` daje isti `id`;
5. u zapisnik ide samo prvih 8 znakova UUID-a.

## 4. Namenski `monitor` identitet

Engine ima samo dve uloge: `monitor` (čita) i `manage` (menja). U gostu već postoje `lab-monitor` i `lab-manage`. **Clipper ne dobija ni jedan od njih.** Pravi se novi unos: `actor` `clipper-lab0`, `role` `monitor`, jedan unos po korisniku, digest SHA-256 tokena.

- `monitor` ne može da kreira, menja konfiguraciju, startuje, zaustavlja ni restartuje (403, [matrica](03-api-ugovor.md#7-matrica-http-odgovora)).
- **`monitor` NIJE ograničen na jedan kanal.** Server to ne sprovodi: svaki `monitor` token čita sve kanale (`GET /api/v1/channels` vraća sve slotove) i njihovu **punu konfiguraciju** (`remote_host`, portove, `allowed_cidrs`, `stream_id` polja, ime), nikad passphrase (samo `passphrase_configured`). Ograničenje na slot 01 je samo ponašanje Clipper klijenta i probe: nije bezbednosna granica. Clipper ne loguje i ne prosleđuje konfiguraciju dalje, i ne sme se pretpostaviti da token ne vidi druge slotove.

## 10. Bezbedna razmena privremenih kredencijala

Token **ne putuje ka nama**. Obrnut tok:

1. Clipper strana sama generiše token (`python3 -c 'import secrets;print(secrets.token_hex(32))'`) i čuva ga u fajlu sa pravima 0600 na svom domaćinu.
2. Nama šalje samo **SHA-256 digest** (64 heksadecimalna znaka). Digest nije tajna, ali se ne objavljuje u repozitorijumu, PR-u ni komentaru, nego kanalom koji vlasnik odredi.
3. Vlasnik u gostu (konzola) dodaje unos u `tokens.json`: `{"actor":"clipper-lab0","role":"monitor","digest":"<digest>"}`, proverava jedinstvenost digesta i restartuje samo `kliper-api` pod odobrenjem (kategorija C).
4. Rok: token važi samo u prozoru LAB-0A. Posle testa: unos se briše, `kliper-api` se restartuje, Clipper strana uništava svoj fajl. Zapisnik beleži vreme.
5. Probe se pokreće sa `--monitor-token-file` i ne ispisuje ni ne čuva token. Test dokazuje da token nije u izlazu. Pre objave se izlaz ipak pretražuje.
6. Ako se token pojavi u logu, poruci ili izlazu: odmah opoziv (korak 4) i poseban incident, kao SEC-INC-LAB-1.
