# 4. Tačan redosled LAB-0A testa, prihvatanje, prekid i čišćenje

Plan, nije izvršen. Svaka kapija traži posebno odobrenje vlasnika. Slot 01 je `stopped` tokom celog testa: **bez REST Start-a, bez izvora, bez markera.**

## Kapije pre testa (sve moraju biti zadovoljene)

- G1 nezavisna revizija ovog PR-a i potvrda šest endpointa sa Clipper strane.
- G2 SEC-INC-LAB-1: lozinka gosta rotirana lokalno preko konzole (nikad preko mreže).
- G3 odobren mrežni paket ([02](02-mreza-i-identiteti.md#1-izolovana-laboratorijska-mreza)) sa `check/apply/rollback`, rollback kopijom diska i hashovima.
- G4 odobren boot VM-a za LAB-0A.
- G5 Clipper strana poslala SHA-256 digest tokena kanalom koji vlasnik odredi.

## Redosled

| Korak | Radnja | Prihvatanje |
|---|---|---|
| P1 | Host: provera slobodnih portova (TCP 18181, UDP 11020–11029), `qemu-img check`, kopija `lab01.qcow2`, hash pre | portovi slobodni, kopija i hash zapisani |
| P2 | Boot gosta sa mrežnim argv-om. Preflight 60 s: 13 očitavanja na 5 s | hashovi iz [01](01-build-i-artefakti.md) jednaki, `AUTO_RECOVERY=False`, šest servisa active bez restarta, `ready`, `stopped`, zakup 0, 0 operacija, UDP 12020 slobodan, bez novog `evidence_unavailable` |
| P3 | Konzola gosta: dodati `clipper-lab0` (monitor) u `tokens.json`, restart samo `kliper-api` | API `ready`, unos ima ulogu `monitor`, nijedan drugi unos nije menjan |
| P4 | Mrežne provere: gost ne vidi domaćina, 18181 sluša samo na 127.0.0.1, ostali portovi gosta zatvoreni | sve tačno |
| 1 | Identifikovati UUID slota 01 ([02 §3](02-mreza-i-identiteti.md#3-identifikacija-stvarnog-uuid-a-slota-01)) | UUID isti sa konzole i preko mreže |
| 2 | Probe: šest GET + negativne ([03](03-api-ugovor.md)), jednom | sve provere OK, nijedna mutacija ne prolazi |
| 3 | Polling 5 min na 5 s sa `monitor` tokenom | svih ~60 očitavanja 200, pouzdani `stopped`, `age_seconds` ≤ 15, `telemetry.available=false` |
| 4 | Namerno zastarevanje: zaustaviti **samo** `kliper-supervisor` (jedinica koju smo mi pokrenuli) na ≥ 20 s | `reliable=false` i `observed_state=unknown`, Clipper prikazuje UNKNOWN/STALE, pa posle ponovnog pokretanja ponovo OK |
| 5 | Namerno 401: pogrešan token | 401, Clipper prikazuje grešku čitanja, ne stanje kanala |
| 6 | Posle testa: konzola gosta, provera da nije nastala operacija, zakup 0, `schema_migrations` isti, markeri odsutni | tačno |
| 7 | Čišćenje (ispod) | tačno |

Korak 4 je jedina radnja koja menja nešto u gostu i radi se tek ako vlasnik izričito odobri. Bez nje zastarelost se dokazuje samo jediničnim testom pravila.

## Kriterijumi prekida (odmah, bez ponavljanja)

- bilo koji hash ne odgovara, ili `AUTO_RECOVERY` nije `False`;
- bilo koja mutacija prođe, ili se pojavi nova operacija, snimak ili zakup;
- `monitor` dobije 403 na GET, ili dobije 200 na mutaciju;
- token ili digest se pojavi u izlazu, logu ili poruci;
- Gateway nije `stopped`, UDP 12020 zauzet, ili nastane `evidence_unavailable` koji traje preko dva prolaza;
- bilo kakav pokušaj mreže izvan 127.0.0.1:18181.

Posle prekida: ništa se ne ponavlja bez novog odobrenja. VM se gasi, izlaz se čuva.

## Čišćenje

1. Ukloniti unos `clipper-lab0` iz `tokens.json`, restart samo `kliper-api`, ponoviti zahtev starim tokenom: 401.
2. Clipper strana uništava svoj token fajl.
3. Ugasiti VM; izmeriti hash diska posle. Mrežni argv se ne ostavlja u podrazumevanom pokretanju (`-nic none` se vraća).
4. Obrisati radne direktorijume probe. Sačuvati samo redigovan izlaz.
5. Zapisnik: sve vrednosti izmerene, šta je izvršeno, šta nije.

## Izvršeno ovde i planirano

Izvršeno lokalno (bez VM-a): `test_clipper_lab0a.py` (matrica 36, pravila pouzdanosti, tajne, 503). Planirano, nije izvršeno: P1 do 7.
