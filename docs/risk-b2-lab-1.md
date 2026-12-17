# B2-LAB-1 · zamenjen proces posle nepotvrđenog Start-a

**Status: predloženo za uslovno prihvatanje, samo u izolovanom laboratorijskom VM-u. Čeka nezavisnu Codex potvrdu.** Nije prihvaćeno. Ne važi za radni server, staging ni produkciju. Nije odobrenje za merge, nadogradnju ni novi Start.

Važi za kod `358114635bc544ada58913315ab4c11ea0542290`.

## Uslovi nastanka

Potrebno je sve od navedenog:

1. Start je poslat i `start_job` je trajno upisan.
2. Potvrda nije uspela pre nego što je ijedna invokacija zabeležena u fence-u ili zapisu (nesiguran uzorak posle `settle`, ili prekid brokera posle upisa posla).
3. Start posao se završio.
4. Pre sledećeg uspešnog prolaza jedinica `kliper-gw@01` dobila je drugu invokaciju. Redovan tok to ne radi; potreban je spoljni akter (root ili systemd manager).
5. Zamena zadovoljava sve ostale provere: isti boot, isti artefakt, aktivna, neprazna cgroup, PID i vezan port; namera u bazi i dalje traži taj Start.

Vremenski prozor traje od kraja posla do sledećeg uspešnog prolaza. Obično je to period provere od 5 s, ali je duži dok su supervisor ili broker nedostupni.

**Posledica:** zamenjeni proces se vezuje za operaciju i prikazuje kao `listening` bez karantina. Evidencija porekla je tada netačna.

Proba na dvojniku: [skripta](evidence/phase1b2.7.4/recorded-job-probe.py), [izlaz](evidence/phase1b2.7.4/recorded-job-probe.log). Nije reprodukovano sa stvarnim systemd.

## Postojeće zaštite

- Jedinica ima `Restart=no` i nema `[Install]` sekciju, pa je systemd ne pokreće ponovo niti pri boot-u.
- Polkit dozvoljava neprivilegovani `start`/`stop` te jedinice samo nalogu `kl-broker`. Broker ne ponavlja Start nad nepoznatim ishodom.
- Authority nezavisno proverava trenutnu jedinicu, artefakt, boot i nameru.
- Druga invokacija se odbija čim je prva zabeležena (dok posao traje) ili upisana u zapis.
- Zakup ostaje jedan i nema drugog Start-a. Odobren Stop zaustavlja ono što radi u fiksnoj jedinici.
- Neupisan `start_job` daje karantin (1B.2.7.4).
- Lab VM nema mrežu ka drugim sistemima.

## Rezidualni rizik

Zaštite smanjuju verovatnoću, ali ne dokazuju poreklo. Ko ima root u gostu može proizvesti zamenu; ne tvrdi se zaštita od root-a. Saglasnost broker-a i authority-ja ne otkriva zamenu.

## Predloženi uslovi prihvatanja (proceduralni, nisu u kodu)

- Samo izolovani lab VM, jedan slot, sintetički izvor.
- Tokom testa niko ručno ne pokreće `kliper-gw@01`.
- Posle svakog odobrenog Start-a proveriti u journal-u da jedinica ima tačno jednu invokaciju i da je to ona iz evidencije. Ako nije, ili se ne može dokazati, poslati Stop i test proglasiti neuspešnim.

## Obavezno trajno rešenje pre produkcije

Poslati Start mora imati dokaz koji ga vezuje za konkretnu invokaciju, nezavisan od naknadnog posmatranja. Primer pravca: pri pokretanju jedinica trajno beleži `INVOCATION_ID` uz identifikator operacije na mesto koje gateway ne može menjati, a broker i authority zahtevaju poklapanje pre svakog usvajanja. Bez dokaza: karantin. Potrebni su poseban dizajn, implementacija, negativni testovi i nezavisna revizija. Do tada je B2-LAB-1 **blokada za radni server i produkciju**.
