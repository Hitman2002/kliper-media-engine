# QA-2 · Paralelni lokalni medijski tok

Integraciona osnova je merge PR #41 `70a80c7567e2d165ba7bd4e9bc58bd260075353a`. Prihvaćeni QA-1.1 i QA-1.2 fixture-i i validatori ostaju nepromenjeni. DVR-T ostaje otvoren sa postojećim kriterijumom 50 ms.

## Izvršavanje

```bash
python3 -m unittest -v dev.test_qa2
python3 -m dev.qa2 --out /tmp/qa2-new-run
```

Izlazni direktorijum mora biti nov. Svaki radnik koristi svoj proces, kanal i session ID, zajednički lokalni SQLite katalog i izolovano skladište. Šema kataloga se priprema pre konkurentnog otvaranja. Ulazni TS se predaje stvarnom `Channel.record` preko `Record` objekata realnom brzinom; observer predaje tok kroz ograničen red u stvarni CPU Proxy `Generation`, sa trajnim v2 ACK kroz `ProxyStore`. Test ne otvara mrežne portove.

## Kriterijumi

- Deset kanala sa istim slotovima i frekvencijama kao QA-1.1. Novi duži izvor je H.264 256×144, 25 fps, GOP 25, dve mono AAC trake 48 kHz; 320 + 80 kadrova po kanalu, ordinal 0–399 (9 bita). Prva video PTS vrednost 900000, druga 180000, korak 3600. U svakoj traci je 601 + 151 AAC paketa, uključujući priming; korak 1920 u 90 kHz domenu.
- Najmanje 10 s zajedničkog rada deset procesa. Prvi tok 12,8 s, prekid najmanje 5 s (cilj 5,5 s), nastavak 3,2 s. Ista sesija, dve vremenske linije, dve Proxy generacije, signal_lost i source_reconnect, bez neplaniranih gubitaka.
- Original i Proxy imaju 7 + 2 segmenta po kanalu, očekivani redosled i mapu svih 400 kadrova; Original EVENT i trajni Proxy DVR zadržavaju sve segmente, Live prozor zadržava poslednjih 5 prve generacije (MEDIA-SEQUENCE 2). Jedna diskontinuitetna granica u DVR playlistama.
- Original dekodirana slika je identična izvoru; Proxy CPU source FPS, medium, 3500 kbit/s i AAC copy. Provera svake slike koristi oznake identiteta i ordinala i nezavisni testsrc2 region ispod y=56. Y/U/V MAE ≤4, lokalni tile MAE ≤25 (8×8 luma, 4×4 chroma), odnos pokreta 0,65–1,50. To su postojeće QA-1.2 tolerancije. Svaki Original i Proxy AAC paket ima očekivani PTS/DTS i identičan payload, oba dekodirana PCM izlaza identična su izvoru. Izvor prolazi postojeći QA-1.1 spektralni/vremenski oracle.
- Proxy mapa mora odgovarati stvarnim dekodiranim PTS vrednostima, originalnom tick intervalu, session/timeline/generation identitetu i UTC anchoring-u (zaokruživanje ≤1 µs). Mux offset je konstantan kroz generaciju. Za svaki fizički segment proveravaju se katalog/hash, spremnost, redosled i vremenski raspon. Feed journal mora biti kompletan, bez evidentiranih gubitaka, v2 ACK i završetak potvrđeni.

## Merenje i ograničenja

Merenje CPU obuhvata user/system vreme radnika i njihove završene potomke, podeljeno dužinom posmatranog rada za prosečan broj zauzetih jezgara. RAM je najveći uzorkovani zbir RSS radnika i potomaka na oko 250 ms; deljene stranice mogu biti višestruko uračunate. Bitrate je 8× stvarni TS broj bajtova / 16 s medijskog sadržaja, sa transportnim overhead-om. Naknadna validacija i generisanje izvora nisu deo merenja. Nema kriterijuma maksimalnog CPU/RAM/bitrate iz ovog kratkog testa.

Ovaj profil pokriva direktni lokalni Recorder/Proxy put, bez Gateway mrežnog transporta, API autorizacije, stvarnog SRT jittera, GPU, višesatnog soak-a ili testa kvote/brisanja arhive. Rotacija se odnosi na HLS prozor, trajna arhiva zadržava segmente. STANDALONE-LAB-1 i ENGINE-E2E ostaju odgovorni za svoje servisne i kontrolne putanje; njihove radne kopije nisu menjane. N1 i V1–V5 iz LAB dokumentacije ostaju u njihovom obimu. Direktna koordinacija sa drugim sesijama nije bila dostupna; pregledani su njihovi javni PR/worktree metapodaci i dokumentacija.

## Izvršeni rezultati (24.12.2026)

- Prva proba: FAIL, 8/10 kanala kompletno verifikovano. Dva observer-a su pri konkurentnoj migraciji nepripremljenog kataloga prijavila `sqlite3.OperationalError: duplicate column name: original_timeline`; nedostajale su očekivane generacije. Nalaz QA2-SCHEMA ostaje evidentiran. Ponovljena proba koristi jednokratnu inicijalizaciju šeme u harness-u; produkcioni kod nije menjan.
- Ponovljena proba: PASS, 10/10 kanala, 20/20 audio traka, 20/20 vremenskih linija i Proxy generacija. Po putanji 4.000/4.000 video kadrova/PTS i 15.040/15.040 audio PTS; 90/90 Original i 90/90 Proxy segmenata, 90/90 trajnih ACK. Nula recorder sequence gap i izgubljenih poruka, nula feed journal raspona gubitaka i Proxy drop/loss/gap. Svih deset Live prozora rotirano, svih deset sesija oporavljeno.
- Ciljani oracle testovi: 3/3 PASS (duži recovery fixture, pogrešan kanal/ordinal, pojedinačni tick video/audio greške).
- Post-merge PR #41: četiri workflow-a SUCCESS na navedenoj integracionoj osnovi. Prihvaćene testove na identičnim artefaktima nismo nepotrebno ponavljali.

Merenje je trajalo 22.696 s, zajednički rad 12.798 s, prekid 5.510–5.902 s. CPU 32.914 CPU-s, prosečno 1.450 jezgra; vršni zbir RSS 1197.0 MiB.

| Kanal | Input kbit/s | Original kbit/s | Proxy kbit/s |
|---|---:|---:|---:|
| ch01 | 661.3 | 662.4 | 1115.0 |
| ch02 | 660.4 | 661.6 | 1114.3 |
| ch03 | 663.5 | 664.6 | 1116.3 |
| ch04 | 660.9 | 662.0 | 1115.1 |
| ch05 | 662.4 | 663.5 | 1116.3 |
| ch06 | 661.7 | 662.8 | 1111.4 |
| ch07 | 664.7 | 665.8 | 1113.9 |
| ch08 | 660.4 | 661.6 | 1114.3 |
| ch09 | 661.2 | 662.3 | 1115.5 |
| ch10 | 661.6 | 662.7 | 1111.8 |

Najveći izmereni Proxy plane MAE 1.5066, tile MAE 7.8125; odnos pokreta 0.8914–1.1731. Najmanji spektralni tone fraction 0.984587.

[Sažetak merenja](evidence/qa-2/summary.json) · [Prvi prolaz](evidence/qa-2/first-run-summary.json) · [Oracle testovi](evidence/qa-2/oracle-tests.log) · [Post-merge CI](evidence/qa-2/pr41-postmerge-ci.json). Nezavisna revizija QA-2 je otvorena.
