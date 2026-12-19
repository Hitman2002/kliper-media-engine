# Phase 1B.2.7.1 · dijagnostika i ispravke lifecycle grešaka · 17.12.2026.

**L-1 i L-2 su reprodukovani i ispravljeni u kodu. Ispravke nisu primenjene u instaliranom VM-u.** Novi Start nije izvršen, markeri nisu pravljeni, VM nije pokretan, ISO nije generisan. Čeka se objedinjena nezavisna revizija.

Originalni dokazi neuspelog testa sačuvani su neizmenjeni u zasebnom commit-u ([rezultati](phase1b2.7-results.md), `evidence/phase1b2.7/`, arhiva `FIRST-LIVE-1B.2.7.zip` sha256 `51ddccd3bd242dce9a7643189933470d044cf991dca8c1d9f40a262ccc7c5bcb`).

## L-1 · Start bez potvrđene invokacije

**Uzrok.** `SystemdSlot.inspect()` sastavlja jedno stanje iz više odvojenih čitanja (svojstva jedinice, lista poslova, cgroup). Tokom starta job se može završiti između `GetAll(Unit)` i `ListJobs`. Provera `jobs == [Job]` tada daje `BackendError`, što se tretira kao trajno neslaganje:

1. `settle()` u brokeru puca posle `StartUnit`, pre upisa invokacije (ostaje samo `fence`).
2. Broker vraća `refused`, supervisor stavlja karantin `backend`.
3. Karantiniran slot prima samo Stop, pa `adopt` putanja nikad ne krene i authority nema zapis. Operacija ostaje `running`.
4. REST Stop radi `inspect`, koji tek tada usvoji invokaciju i uredno zatvori zakup.

To objašnjava sve zabeležene tragove iz VM-a. Timeout nije uzrok.

**Reprodukcija.** Neizmenjeni adapter nad zasebnom testnom jedinicom (`Type=exec`, `sleep`), korisnički systemd 255.4 na razvojnom hostu (ista major verzija kao gost): 63/200, 204/600 i 174/600 startova pada na istoj proveri. [Sonda](evidence/phase1b2.7.1/l1-probe.py), [izlaz](evidence/phase1b2.7.1/l1-before-after.txt).

**Granica dokaza.** Dnevnik iz VM-a ne beleži koja je provera odbila. Uzrok je utvrđen reprodukcijom i poklapanjem svih posledica, a ne zapisom iz samog gosta. Sonda koristi korisnički manager i podmeće samo `User`.

**Ispravka** (`systemd_slot.py`, `unit_broker.py`):

- Uzorak važi samo ako se promenljiva svojstva nisu promenila od prvog do poslednjeg čitanja; inače se ponavlja (najviše 5 puta, razmak 10 ms).
- Identitet jedinice (ime, fragment, drop-in, korisnik, cgroup putanja, NeedDaemonReload) proverava se pri svakom čitanju i **ne ponavlja se**.
- Neslaganje koje ostane u svim uzorcima i dalje je `BackendError` i karantin.
- Stanje koje se stalno menja, ili start job koji još traje, je `Unavailable`: zakup ostaje, ništa se ne oslobađa i Start se ne ponavlja. Invokaciju potvrđuje isključivo authority preko postojeće `adopt` putanje.

SQL, fencing, authority, uloge i karantin nisu menjani.

**Posle:** 600/600 startova i zaustavljanja konzistentno (dva nezavisna prolaza). `inspect()` medijana 6,6 → 11,9 ms, maksimum 22 → 35 ms (host).

## L-2 · izlaz 3 pri kontrolisanom Stop-u

**Uzrok.** `KillMode=control-group` šalje SIGTERM i Media Sink podprocesu, koji ima `SIG_DFL` i umire odmah. Roditelj to ispravno prijavljuje kao neočekivani gubitak writer-a: `writer_failed`, `errors=1`, `incomplete_closes=1`, izlaz 3. Pod aktivnim prenosom gube se i podaci iz reda.

**Reprodukcija** prihvaćenim binarom sa APP ISO-a (ELF `fe7287f8…`), MediaMTX 1.21.2 sa istog ISO-a, samo loopback ([skripta](evidence/phase1b2.7.1/l2-run.sh), [izlaz](evidence/phase1b2.7.1/l2-before-after.txt)):

| Stop | KillMode | izlaz | writer_failed | incomplete | izgubljeno |
|---|---|---:|---|---:|---:|
| bez signala | control-group | 3 | da | 1 | 0 B |
| aktivan prenos | control-group | 3 | da | 1 | 1316 B |
| bez signala | mixed | 0 | ne | 0 | 0 B |
| aktivan prenos | mixed | 0 | ne | 0 | 0 B |

**Ispravka:** `KillMode=mixed` u `kliper-gw@.service`. SIGTERM dobija samo gateway, koji prazni red i sam gasi writer-e (SIGKILL posle 3 s). Posle `TimeoutStopSec=10`, ili kada glavni proces izađe, systemd SIGKILL-om čisti celu grupu. Izlazni kod i telemetrija nisu menjani; gateway ELF i SquashFS ostaju isti.

Čist izlaz je nova putanja za lab: systemd uklanja završenu jedinicu, pa adapter vidi praznu invokaciju i status 0. Provereno na stvarnom systemd-u i testom oslobađanja zakupa.

## Testovi

| Provera | Pre | Posle |
|---|---|---|
| Novi testovi u `test_systemd.py` nad starim kodom | 5 pada | svi prolaze |
| `test_systemd_stop.py` (stvarni gateway i systemd) | 2 od 4 padaju sa starom jedinicom | 4/4 |
| `control_plane/tests` | 153 OK na ab09fc3 | videti CI |
| `test_upgrade.py` | nije postojao | prolazi |

Nove regresije: originalni neuspeh do karantina i oporavka kroz Stop; nepotvrđen start koji se usvaja bez karantina; zakašnjeli job; restart brokera, authority-ja i supervisora; pogrešan boot i mrtav proces; čist izlaz uklonjene jedinice; pet provera adaptera; Stop bez signala i tokom prenosa; neočekivani izlazak i zaglavljen writer.

## Ograničenja i otvoreno

- Uspešna Start putanja (`settle` → zapis → `bind`) **nikad nije izvršena u VM-u**. `adopt`, sa istom cenom provere artefakta, prošao je pri Stop-u.
- Rezerva do authority limita od 100 ms nije merena u gostu.
- L-2 je proveren pod korisničkim systemd-om i u CI-ju pod sistemskim, bez sandbox-a lab jedinice (RootDirectory, netns).
- Gateway koji sam izađe dok podprocesi još traju i dalje može dati `unstable unit` posle svih uzoraka, kao i ranije.
- PR11-GW-1 ostaje otvoren. N-1 ostaje zaseban. Gateway provenance i GW-SRT-1 važe samo za izolovani lab.

## Nova vrednost za marker

Jedinica se menja, pa `unit_sha256` posle nadogradnje mora biti `4a3a65a0d828e6a743f141472bf6bef46cac44cf31d4ad080ad1dded34751491` (ranije `9113f160…`). Ostale tri vrednosti su iste. [Postupak nadogradnje](lab-upgrade.md).

## Preporuka

**NO-GO za ponovljeni FIRST LIVE** dok se ne završe: nezavisna revizija, odobrena ciljana nadogradnja sa proverom u gostu i novo pisano odobrenje jednog Start-a i markera (uz odluku o PR11-GW-1).
