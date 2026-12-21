# 2. Mreža, identiteti i razmena kredencijala

## 1. Izolovana laboratorijska mreža

Danas VM radi sa `-nic none` i API sluša samo `127.0.0.1:18081` u gostu (`kliper-api.service`, `IPAddressDeny=any`, `IPAddressAllow=localhost`). Clipper backend zato **ne može** da stigne do API-ja bez promene konfiguracije gosta. Ta promena nije deo paketa 3 (Caller) i traži zaseban odobren paket i mrežni nalog.

**Predlog (opcija A, preporučena):** QEMU korisnička mreža sa zabranom izlaza i jednim prosleđenim TCP portom vezanim samo za loopback domaćina.

- QEMU: `-netdev user,id=lab0a,restrict=on,hostfwd=tcp:127.0.0.1:18181-:18082 -device virtio-net-pci,netdev=lab0a`. `restrict=on` zabranjuje gostu da ide ka domaćinu i spoljnom svetu. Nema mosta, nema tap-a, nema dostupnosti sa LAN-a. Host port **TCP 18181** (slobodan pri proveri, van UDP 11020–11029).
- Gost: adresa `10.0.2.15`, bez rute i bez DNS-a. Mali proxy `systemd-socket-proxyd` sluša `10.0.2.15:18082` i prosleđuje na `127.0.0.1:18081`. API ostaje na loopback-u, bez izmene API jedinice i bez izmene `IPAddressDeny`.
- Gost vatrozid (nft, input): dozvoljen samo TCP 18082 sa `10.0.2.2` (slirp domaćin), sve ostalo se odbacuje, izlaz je odbijen. SSH ne sluša ni na jednoj spoljnoj adresi.
- Clipper backend pokrenut na istom domaćinu priključuje se na `http://127.0.0.1:18181`. Plain HTTP je prihvatljiv samo zato što nikad ne napušta loopback domaćina. Pre bilo kakvog drugog puta obavezan je TLS.
- Ovo se ne primenjuje na zajedničkom serveru i ne menja njegov Docker, firewall ni mreže.

**Alternative (nisu preporučene):** vsock (traži učitavanje kernel modula na domaćinu, promena OS-a) i most/tap (L2 prema domaćinu, širi površinu).

**Preduslovi za mrežu:** (a) rotacija lozinke gosta (SEC-INC-LAB-1) lokalno preko konzole **pre** prvog pokretanja sa NIC-om, (b) odobren paket mrežne konfiguracije (proxy jedinica, nft, nov QEMU argv) sa `check/apply/rollback` po obrascu paketa 1 i 2, (c) test da gost ne vidi domaćina (`restrict=on`) i da sa domaćinske strane port 18181 sluša samo na 127.0.0.1.

## 2. API adresa i port

| Strana | Adresa |
|---|---|
| Gost, API | `127.0.0.1:18081` (nepromenjeno) |
| Gost, proxy | `10.0.2.15:18082` |
| Domaćin, Clipper klijent | `http://127.0.0.1:18181` |

## 3. Identifikacija stvarnog UUID-a slota 01

UUID kanala nije u dokumentaciji i ne sme se pogađati. Postupak (samo čitanje, `monitor` identitet):

1. `GET /api/v1/channels` → izabrati element sa `slot == 1`. Njegov `id` je UUID.
2. Kontrola identiteta: `configuration.name`, `mode=listener`, `bind_host=127.0.0.1`, `bind_port=12020`, `desired_state=stopped`, `revision` se upisuju u zapisnik.
3. Nezavisna kontrola iz gosta (konzola, ne mreža): isti upit na `127.0.0.1:18081` sa `monitor.curl` mora dati isti `id`.
4. Clipper konfiguracija čuva taj UUID kao fiksni. Svako čitanje proverava da kanal sa tim UUID-om i dalje ima `slot == 1`. Neslaganje je prekid, ne ponovni pokušaj.

UUID nije tajna, ali se u izveštajima ipak upisuje samo prvih 8 znakova (`xxxxxxxx…`).

## 4. Namenski `monitor` identitet

Engine ima samo dve uloge: `monitor` (čita) i `manage` (menja). U gostu već postoje `lab-monitor` i `lab-manage` (`/etc/kliper-lab/tokens.json`, `*.curl`). **Clipper ne dobija ni jedan od njih.** Pravi se novi unos:

- `actor`: `clipper-lab0`, `role`: `monitor` (nikad `manage`). Skup uloga je zatvoren: ništa drugo ne postoji pa privilegije ne mogu da se prošire greškom konfiguracije.
- Jedan unos po jednom korisniku. Digest je SHA-256 tokena, unos ne sadrži token.
- `monitor` ne može: kreiranje, PUT/PATCH konfiguracije, start, stop, restart (403, dokaz u [matrici](03-api-ugovor.md#7-matrica-http-odgovora)).
- `monitor` **vidi** punu konfiguraciju kanala (`remote_host`, portove, `stream_id`, `allowed_cidrs`), ali nikad passphrase (samo `passphrase_configured`). Clipper ne loguje i ne prosleđuje konfiguraciju dalje.

## 10. Bezbedna razmena privremenih kredencijala

Token **ne putuje ka nama**. Obrnut tok:

1. Clipper strana sama generiše token (npr. `python3 -c 'import secrets;print(secrets.token_hex(32))'`) i čuva ga u fajlu sa pravima 0600 na svom domaćinu.
2. Nama šalje samo **SHA-256 digest** (64 heksadecimalna znaka). Digest nije tajna, ali se ne objavljuje u javnom repozitorijumu, PR-u ni komentaru, nego kanalom koji vlasnik odredi.
3. Vlasnik u gostu (konzola) dodaje unos u `tokens.json`: `{"actor":"clipper-lab0","role":"monitor","digest":"<digest>"}`, proverava jedinstvenost digesta i restartuje samo `kliper-api` pod odobrenjem. Nijedan token ni digest ne ide u commit.
4. Rok: token važi samo u prozoru LAB-0A. Posle testa: unos se briše iz `tokens.json`, `kliper-api` se restartuje, a Clipper strana uništava svoj fajl. Zapisnik beleži vreme brisanja.
5. Probe se pokreće sa `--monitor-token-file` i nikada ne ispisuje token. Izlaz testa se proverava traženjem tokena i digesta pre objave.
6. Ako se token pojavi u logu, poruci ili izlazu: odmah opoziv (korak 4), incident se evidentira posebno, kao SEC-INC-LAB-1.
