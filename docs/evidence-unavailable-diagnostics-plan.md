# Plan dijagnostike `evidence_unavailable` u stanju `stopped`

Status: **plan, ništa nije izvršeno.** Nema boot-a VM-a, nema izvoza, nema izmene koda. Granice 80 ms (`statement_timeout` Authority sesije) i 100 ms (`LIMIT` u `slot_authority.py`) **ostaju nepromenjene**. Plan se primenjuje tek posle posebnog odobrenja vlasnika.

## 1. Šta je dokazano, a šta nije

**Dokazano (izmereno u dokazima [prvog Listener testa](phase1b2.11-listener-test.md) 20.12.2026 i ranijih izveštaja):**

| Činjenica | Izvor |
|---|---|
| Događaj `evidence_unavailable` je upozorenje supervisor-a kad broker ili Authority ne odgovore u budžetu (`Unavailable`). Posledica je nepouzdano stanje do sledećeg prolaza, bez karantina i bez gubitka zakupa. | `control_plane/worker.py` |
| Izvezeni žurnal gosta sadrži **8** događaja (UTC, 20.12.): 00:16:58 (pri pokretanju), 00:53:39, 00:59:34, 00:59:44, 00:59:54, 00:59:59, 01:00:04, 01:00:09. | `guest-journal-kliper.txt` |
| Završni brojač u `09-final-state` kaže **9** događaja, poslednji u 01:00:29. Deveti događaj nije u izvezenom žurnalu i njegovo pojedinačno vreme osim „poslednji u 01:00:29“ nije poznato. Ne popunjavati ga. | `09-final-state.txt` |
| Događaj u 00:53:39 je oko **STOP+20 s** (REST Stop poslat 00:53:16, uspeo oko 00:53:20). To je unutar prvih 60 s posle Stop-a. | `06-rest-stop.txt`, žurnal |
| Nijedan događaj nije bio u preflight-u od 60 s ni u prozoru Start→Stop (00:34:24 do 00:50:45 izvor, Stop 00:53:16). | `01-`, monitor |
| Uzorkovanje „posle“ iz `07-post-stop-60s` počinje tek od uklanjanja markera (00:58:05), dakle je to **MARKERS_REMOVED+60**, a ne STOP+60. Poseban STOP+60 uzorak nije uzet, pa događaj STOP+20 s nije bio pokriven brojem uzoraka. U tom prozoru MARKERS_REMOVED+60 nije bilo događaja. | `07-`, procedura |
| Šest događaja (00:59:34 do 01:00:09) se vremenski poklapa sa mojim izvozom serijskog loga (oko 1,1 MB) i žurnala. Vremenska podudarnost nije uzrok. | vremena u žurnalu |
| 19.12. bilo je 15 događaja, takođe uz veliki izvoz. | ranija evidencija |
| Pri pokretanju prvi prolaz supervisor-a se desio dok se Authority i Broker još dizu. | vreme 00:16:58 |

**Nije dokazano (hipoteze, ne koristiti kao uzrok u izveštajima):**

- H1: veliki izlaz na serijski port (ttyS1) troši CPU gosta ili blokira (QMP/serial ulaz-izlaz) i guši budžet od 80/100 ms.
- H2: `journalctl` izvoz sam (CPU, čitanje žurnala) gasi budžet, nezavisno od serijskog porta.
- H3: događaj pri pokretanju je trka pri podizanju servisa (supervisor pre Authority/Brokera).
- H4: događaj oko STOP+20 s ima drugi uzrok (rad Authority-ja ili PostgreSQL-a posle oslobađanja zakupa, npr. autovacuum/analyze).
- H5: nedostatak sample-a: `SAMPLE_BUDGET` od 50 ms za D-Bus očitavanje stanja jedinice.

Nijedan od ovih uzroka nije izmeren. Trenutni log kaže samo `event=evidence_unavailable`, ne i **koji sloj** je istekao (D-Bus sample, SQL 80 ms, `in_time` 100 ms ili soket). Bez toga se H1–H5 ne mogu razdvojiti.

## 2. Pitanje na koje plan odgovara

Da li `evidence_unavailable` u stanju `stopped` (bez Start-a, bez izvora, bez markera) nastaje (a) sam od sebe, (b) pod opterećenjem istim izvozom koji se koristi u testu, i (c) razlikuje li se uticaj serijskog izlaza od uticaja `journalctl`/CPU rada.

## 3. Faze

### D0 · Izvanmrežna analiza postojećih dokaza (bez VM-a)

- Poklopiti vremena svih 9 + 15 događaja sa `serial.log`, `transcript-listener.log`, `guest-journal-kliper.txt` i `live-monitor.log`. Tabela: vreme, faza testa, šta se u tom trenutku izvozilo.
- Za svaki događaj navesti da li ima komšijske zapise žurnala (`slow`, `timeout`, `QueryCanceled`, `pg`). Samo čitanje postojećih fajlova.
- Izlaz: tabela činjenica i spisak događaja bez objašnjenja (ostaju hipoteze).

### D1 · Uzročni sloj u logu (izmena koda, poseban PR, posle D0)

- Dodati `reason=` u upozorenje (`dbus_sample`, `sql_timeout`, `budget`, `socket`) bez promene ikakve granice i ponašanja. Isti zapis ne sme sadržati tajne ni adrese.
- Menja se `worker.py`/izvor `Unavailable`. To je kod prihvaćenih paketa, pa traži novi paket i posebno odobrenje. Ne meša se sa Caller profilom.

### D2 · Merenje u gostu u stanju `stopped` (traži odobrenje boot-a VM-a)

Uslovi: VM `-nic none`, bez UPDATE ISO-a, bez markera, **bez REST Start-a**, bez izvora. Sve se prikuplja u datoteke u gostu, a van gosta izlazi samo kratak sažetak (broj redova, brojači, histogrami) istog opsega za svaku fazu.

| Faza | Šta se radi | Ono što se meri |
|---|---|---|
| A bazna linija | 30 min mirovanja posle boot-a, status na 5 s | broj događaja posle prvih 2 min (trka pri dizanju H3) i posle |
| B žurnal u datoteku | isti opseg izvoza (`journalctl -b -u 'kliper-*'`) u datoteku u gostu, bez serijskog izlaza | događaji, CPU/PSI tokom izvoza (H2) |
| C serijski izlaz ograničene brzine | isti opseg, ali kroz serijski port u blokovima fiksne veličine, **najviše 64 KiB po bloku, pauza između blokova**, bez 1,1 MB odjednom | događaji u odnosu na B (H1) |
| D mirovanje posle | 5 min bez rada | da li se događaji vraćaju sami (H4) |

- „Isti opseg izvoza“ znači isti skup jedinica i isti vremenski prozor u B i C, da razlika dolazi samo od puta izlaza.
- Faza C se radi samo ako B ne objasni događaje, i prekida se pri prvom `evidence_unavailable` koji traje duže od dva uzastopna prolaza.
- Uz status na 5 s bele se: `/proc/pressure/{cpu,io,memory}`, CPU gosta, `ss -s`, trajanje odgovora `/health/ready` i `/status` (ranije izmereno: ready 9,3/12,9/15,1 ms, status 12,8/18,9/20,0 ms medijana/p99/maks).
- Prag odluke: unapred zapisan. Ako A daje 0 događaja posle prvih 2 min, B 0, a C ≥1, hipoteza H1 je podržana. Ako B ≥1, podržana je H2. Ako samo prvi događaj posle dizanja, H3. Ako nijedan uslov nije jasan, ostaje „uzrok nepoznat“ i ide se na D1.

### D3 · Odluka

- Ishod se upisuje kao nalaz sa razdvojenim: izmereno, protumačeno, nepoznato.
- Moguće mere (samo kao predlog, svaka traži odobrenje): procedura bez velikih izvoza dok servisi rade (već dodato u [proceduru](first-live-procedure.md)), kašnjenje prvog prolaza supervisor-a posle dizanja, ili tek na osnovu D1 podataka bilo kakva izmena koda. **Povećanje granice od 100 ms nije deo ovog plana.**

## 4. Izvan opsega

- Bilo kakav Start, Caller test, mrežni pristup gostu, novi ISO, primena paketa, radni server.
- Izmena `LIMIT`, `statement_timeout` ili `SAMPLE_BUDGET`.
- Rotacija lozinke gosta (SEC-INC-LAB-1) ostaje zasebna i obavezna pre svakog mrežnog pristupa gostu.

## 5. Rizici plana

- Faza C opterećuje isti kanal koji se sumnjiči. Zato je ograničena blokovima i uslovom prekida.
- Prvi boot posle isključenja ponovo daje događaj iz H3, pa se bazna linija računa tek posle prvih 2 min.
- Rezultat u stanju `stopped` ne dokazuje ponašanje pod Live opterećenjem. To je odvojeno pitanje.

## 6. Ciljana dijagnostika u stanju `stopped`: kapije i kriterijumi (dopuna 1B.2.12.3)

Ovo je plan, ništa nije izvršeno. Svaka kapija traži posebno odobrenje vlasnika posle nezavisne revizije prethodne.

| Kapija | Šta dozvoljava | Šta ostaje zabranjeno |
|---|---|---|
| K0 | D0: samo čitanje postojećih dokaza na hostu. Bez VM-a. | sve ostalo |
| K1 | D1: PR sa `reason=` u upozorenju. Samo kod i testovi, bez primene. Menja kod prihvaćenih paketa, pa kasnije traži novi paket. | primena paketa, VM |
| K2 | Boot gosta bez NIC-a za D2 faze A, B, D (mirovanje, žurnal u datoteku u gostu, mirovanje posle). Slot `stopped`, bez REST Start-a, bez markera, bez izvora. | faza C, Caller profil, Start |
| K3 | Faza C (ograničen serijski izlaz) samo ako B ne objasni događaje. | veći blokovi od 64 KiB |

Uslovi koji važe za svaku fazu D2:

- Pre početka: `quiet-check.sql` ([procedura](phase1b2.12-caller-lab-profile.md#72-redosled-rollback-a)) daje „quiet“ (strogi režim ako su pisci zaustavljeni, `running` ako rade). Nema prethodnog Caller conntrack stanja u `kl-gw01`.
- Posle svake faze iz gosta izlazi samo sažetak: broj događaja po minutu, medijana/p99/maks `/status` i `/health/ready`, PSI `cpu`/`io`/`memory`. Ceo žurnal i serijski log se ne izvoze odjednom.
- Pre svakog izvoza proveriti da ga izlaz neće udvostručiti u žurnalu (ne izvoziti dok traje merenje).
- Granice 80 ms i 100 ms, `SAMPLE_BUDGET`, `AUTO_RECOVERY=False` i `Restart=no` se ne diraju.

Kriterijumi prekida i ishoda, zapisani unapred:

1. Prekid faze: dva uzastopna prolaza sa `evidence_unavailable`, ili bilo koji događaj uz nepouzdano stanje koje traje preko 30 s. Posle prekida VM se gasi i ništa se ne ponavlja bez novog odobrenja.
2. Ishod „H3 podržana“: događaji samo u prvih 2 min posle boot-a, ni jedan kasnije. Mera: kašnjenje prvog prolaza (predlog, traži odobrenje).
3. Ishod „H2 podržana“: ≥1 događaj tokom faze B, 0 u A.
4. Ishod „H1 podržana“: 0 u A i B, ≥1 u C.
5. Ishod „H4 podržana“: događaji u D bez ikakvog rada.
6. Ništa od navedenog ili preklapanje: „uzrok nepoznat“, nastavlja se D1 da bi `reason=` razdvojio sloj.

Izveštaj posle ishoda razdvaja izmereno, protumačeno i nepoznato. Ovaj odeljak ne menja nijednu granicu i ne odobrava ni boot VM-a.
