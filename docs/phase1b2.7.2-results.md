# Phase 1B.2.7.2 · objedinjene ispravke posle revizije PR #13

Polazno: [nezavisna revizija](reviews/phase1b2.7.1-pr13-codex-2026-12-17.md) SHA `a00fb70`, odluka CHANGES REQUIRED. Dokazi recenzenta: [evidence](evidence/phase1b2.7.2/independent/ORIGINALS.sha256). L-2 i ranija L-1 ispravka nisu menjani.

**Nije izvršeno:** postojeći VM nije pokretan, disk, markeri i mreža nisu menjani, nadogradnja nije primenjena u gostu, REST Start nije poslat, gateway ELF je isti.

**Odstupanje od naloga:** nalog zabranjuje novi ISO, a rane probe u dvojniku i jedna provera paketa su preko `lab/media/disc.sh` napravile privremene `KLIPER_UPDATE` ISO fajlove na hostu. Nisu priključeni nijednom VM-u, obrisani su, a `run.sh` ih više ne pravi. Medij za gosta nije isporučen.

## L-1 · nedovršen Start

Reprodukovano: `activating`, `MainPID=0`, InvocationID, aktivan job. Broker je upisivao invokaciju i tražio `bind`, authority je odbijao (nema procesa) i slot je ostajao u karantinu i posle stabilizacije.

Sada je takvo stanje privremeno (`Unavailable`), samo dok važi sve:

- isti job koji je broker poslao (`start_job` u fence zapisu), isti boot;
- prva viđena nova invokacija se upisuje u fence i ne sme se promeniti;
- nije prošao rok od 120 s od slanja (`START_WAIT`; systemd job se sam prekida posle 90 s). Rok i invokacija preživljavaju restart brokera.

Drugi job, druga invokacija, drugi boot, nestanak procesa bez posla, neuspešan job i istek roka i dalje vode u karantin. Zakup ostaje, ništa se ne upisuje i ne oslobađa, Start se ne ponavlja. Stop čeka da Start bude potvrđen, pa se šalje jednom.

Regresije u `control_plane/tests/test_systemd.py`. Na `a00fb70` isti testovi: 11 padova i 1 greška; na novom kodu 62/62. Recenzentovi `pending.py` i `activating.py` sada prolaze.

Kernel start time iz `/proc/PID/stat`, koji pominje ADR, adapter i dalje ne čita. To je zatečen raskorak sa opisom, ne menja ga ni ovaj ciklus.

## Vremenski budžet

Authority odgovara u 100 ms ukupno (socket i `in_time`). Timeout **nije povećan**. Novo: `inspect` ne započinje novi uzorak posle 50 ms (`SAMPLE_BUDGET`); tada vraća `Unavailable`, ne neslaganje. Neslaganje se prijavljuje samo kad je viđeno u svih pet uzoraka.

| Slučaj (7 ms po čitanju, recenzentova sonda) | Pre | Posle |
|---|---|---|
| stabilan uzorak | 25 ms | 15 ms |
| stabilan tek peti | 115 ms, kasno | 40 ms, `Unavailable` |
| stalna promena | 116 ms, kasno | 41 ms, `Unavailable` |
| neslaganje tek na petom | 116 ms, kasno | 41 ms, `Unavailable` |

Merenja na hostu, ne u gostu:

| Operacija | Medijana | p99 | Maksimum |
|---|---|---|---|
| `inspect`, sistemski D-Bus u dvojniku, 1000 poziva | 17,2 ms | 28,0 ms | 43,4 ms |
| ceo authority poziv `refresh` sa bazom, 500 poziva, 0 neuspelih | 23,8 ms | 55,4 ms | 61,7 ms |
| heširanje artefakta (bez provere vlasništva i mount-a), 200 puta | 14,6 ms | 15,4 ms | 16,5 ms |

Granice: `start`, `bind` i `adopt` dodaju proveru artefakta i nisu izmereni kao ceo poziv. Jedan D-Bus poziv ima sopstveni timeout od 400 ms, pa zastoj menadžera prekida klijent posle 100 ms. Ako je sistem trajno prespor, ishod je `Unavailable`: zakup ostaje, a potvrda i karantin izostaju. Ceo poziv treba izmeriti u gostu pre novog Start-a.

## U-1 do U-4 · nadogradnja

| Nalaz | Ispravka |
|---|---|
| U-1 režimi | Vlasnik i režim po odredištu (pet 0444, `/etc` 0644), isti posle primene i povratka. Dozvole instalacije se ne menjaju. |
| U-2 lažni `ready` | Svaka provera traži uspešnu naredbu i očekivanu vrednost. `check` posle greške ne ispisuje `ready` i vraća 1. |
| U-3 odbijanje gasi servise | Sve provere i kompletna proverena rezervna kopija pre prvog zaustavljanja; posle zaustavljanja ponovna provera. |
| U-4 granica paketa | Spoljni `TARGET_SHA` i `PACKAGE_SHA256`, polazni SHA u skripti, tačan skup fajlova i `MANIFEST`, `BASELINE` cele instalirane verzije, guard odobrenog gosta. |
| Dokumentacija | `unit_sha256` u izvršnom bloku prvog testa ispravljen na `4a3a65a0…` (jedinica se nije menjala posle `a00fb70`). |

Postupak: [ciljana nadogradnja](lab-upgrade.md).

## Proba u dvojniku

`lab/upgrade/simulate/run.sh`, prihvaćeni APP ISO `5a6f6ae0…`, PostgreSQL 18.7 sa DEPS medija, systemd 255.4 kao PID 1, stvarne jedinice API, MediaMTX, authority, broker, supervisor i baza. **107/107 provera.**

- `check → apply → provera → ponovljen apply (odbijen) → rollback → provera → apply`, sa aktivnim servisima i na hladnom gostu.
- Novi kod posle primene daje pouzdan `stopped` kroz broker i authority, bez upozorenja supervisora.
- Odbijanja za `check` i `apply`: režim, vlasnik, sadržaj, simbolički link, direktorijum, drugi instalirani fajl, `list-jobs`, nečitljivo stanje jedinica, `ip netns exec`, upit baze, stvarno vezan UDP 12020, markeri i viseći link, stvaran systemd job, servis u prelazu, zaustavljena baza. Uz to: pogrešan SHA i suma paketa, izmenjen i dodat fajl, neodobren gost, nepotpuna i oštećena rezervna kopija, neuspeh pripreme kopije, starta servisa i `daemon-reload`.
- SIGKILL cele grupe procesa pred svakom komandom: **98 granica `apply` i 80 granica `rollback`**. Posle svake `rollback` vraća šest heševa sa vlasništvom i režimom, `KillMode=control-group` i sva četiri servisa; `apply` se za to vreme odbija.

CI izvršava istu skriptu sa zamenama (`test_upgrade.py`, `upgrade_probe.sh`): raspored iz `67536ff` istim komandama i režimima.

### Šta dvojnik ne dokazuje

Identitet gosta (DMI) je podmetnut unutar kontejnera. Kontejner koristi kernel hosta, bez SquashFS mount-a, bez sysctl i nftables pravila u namespace-ovima i bez montiranog medija (paket je prekopiran sa režimima 0444). SIGKILL nije nestanak struje: trajnost posle pada gosta oslanja se na `sync` pre `mv` i nije ispitana. Skripta nije izvršena u stvarnom gostu.

## Ostaje otvoreno

PR11-GW-1 i N-1 odvojeno. Za L-2 ostaje ograničenje iz revizije: potpuno računovodstvo bajtova pod zaostatkom nije dokazano. Uspešan Start do `bound` i dalje nije izvršen u VM-u.
