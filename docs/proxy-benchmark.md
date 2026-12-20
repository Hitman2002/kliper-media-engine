# Phase 2C.3 · Lokalni benchmark

[Alat](../proxy/bench.py) pokrenuti iz korena na izolovanom Linux hostu sa Python 3.12, FFmpeg i ffprobe 6.1.1. CPU traži libx264, HEVC fixture libx265. [Testovi](../proxy/test_bench.py) koriste jsonschema 4.23.0. Za poređenje sačuvati git SHA, OS, CPU, konkurentno opterećenje, FFmpeg build, GPU model i drajver ako se koriste. Izbegavati druge GPU poslove. Svaki red stdout je zaseban JSON po [šemi 1.0](../proxy/prep/result.schema.json). stderr odvojiti. Status ok znači da je planirani skup kadrova objavljen i usklađen. failed označava grešku grane ili odstupanje, error neuspeo eksperiment. Posle matrice izlaz je 1 ako je bilo neuspeha. Nepodržan kodek evidentirati iz dijagnostike i ponoviti podržane slučajeve bez tihe zamene.

## CPU i namerni zastoj

```sh
python3 -m unittest proxy.test_bench -v
python3 -m proxy.bench --backend cpu --size 320x180 --height 144 --kbps 300 \
  --seconds 4 --channels 1 2 5 10 --fps 25/1 30/1 50/1 60000/1001 \
  --policy source half --codec h264 hevc > matrix.jsonl 2> matrix.log
python3 -m proxy.bench --backend cpu --size 320x180 --height 144 --kbps 300 \
  --fps 60000/1001 --seconds 6 --policy half --restarts 2 > restart.jsonl
python3 -m proxy.bench --backend cpu --size 1280x720 --height 360 --kbps 300 \
  --seconds 30 --speed 100 --fps 50/1 --channels 2 > overload.jsonl
```

Preopterećenje može dati očekivani izlaz 1. Proveriti max_input_depth, failure, first_live_ms, delivery_speed i nedostajuće kadrove. Pri prelasku limita grana mora stati bez objavljivanja netačnog kontinuiteta. Na brzom hostu povećati rezoluciju ili broj kanala. Za višesatni soak izabrati jednu kombinaciju i `--seconds 14400 --speed 1`. Svaki restart ponavlja celo trajanje. Obezbediti dovoljno prostora za privremene HLS prozore i izveštaj. Red rezultata se ispisuje tek po završetku kombinacije. Posle nasilnog prekida ne računati nezavršeni red kao uspešan.

## NVIDIA procedura samo na odobrenom hostu

1. Izolovati fizički GPU 0 uz isto numerisanje za FFmpeg i nvidia-smi. Zabeležiti drajver, podršku za H.264 NVENC i NVDEC za oba ulaza i ograničenje sesija. Posle odobrenja koristiti `nvidia-smi -i 0` i `ffmpeg -hide_banner -encoders`. Sam spisak enkodera nije dokaz uspešnog rada.
2. Prvo jedan kanal 30 s sa `--backend nvenc --allow-gpu` i softverskim dekoderom. Zatim dodati `--nvdec` za eksplicitni CUDA hwaccel. Proveriti aktivnost dekodera i enkodera tokom samog rada. Ako je telemetrija nedostupna ili nema dokaza HW dekodovanja, rezultat označiti kao nepotvrđen. Izostanak uređaja ili ograničenje sesija prijaviti. Bez probnog procesa u integrisanom režimu.
3. Ponoviti isti profil sa CPU, NVENC i NVENC + NVDEC, od 1 ka 10 kanala. Primer za treću varijantu na odobrenom hostu

```sh
python3 -m proxy.bench --backend nvenc --allow-gpu --nvdec --size 1920x1080 \
  --height 720 --kbps 3500 --gop 50 --seconds 60 --channels 1 2 5 10 \
  --fps 25/1 30/1 50/1 60000/1001 --policy source half --codec h264 hevc \
  > nvdec.jsonl 2> nvdec.log
```

4. Pre soak-a ponoviti restart i ubrzani ulaz. Za procenu kapaciteta koristiti više ponavljanja, dovoljno duge intervale pri 1×, bez gubitka, neuspeha, zaostajanja ili grešaka vremena. Četvorosekundna proba služi proveri putanje. Lokalno NVIDIA i višesatni soak ostaju neizvršeni.

## Značenje rezultata

- Sintetički testsrc2 bez zvuka i ulaznih B kadrova se priprema jednom po slučaju. Svaki kanal dobija svoj remux proces sa `-readrate` i 90 kHz setts po indeksu. Svaki proces kanala koristi pravi Branch, RecorderEpoch i zaseban privremeni rolling direktorijum. H.264 izlaz čuva odnos stranica. GOP se meri u izlaznim kadrovima. Provera pre starta koristi racionalni FPS i korak 1 ili 2, svaka mapa mora imati 1–720000 ticks. GPU i CPU koriste isti validator. Uključen je mock ACK bez diska. Nema SRT, DVR, centralnog budžeta ili produkcionog adaptera u ovom testu.
- generations sadrži paralelne kanale, zatim sledeću grupu nakon kontrolisanog EOF i novog starta sa istim sidrom i novim start_pts. Iznenadni pad pokriva posebna lifecycle regresija. CPU iz FFmpeg benchmark utime + stime po procesu podeljen zidnim trajanjem, zbir za sve Proxy FFmpeg procese podeljen zidnim vremenom grupe sa pokretanjem i anketiranjem. 100% je jedno jezgro. Generator, Python i ffprobe su van CPU i RSS zbira. peak_rss_bytes je uzorak na oko 20 ms, zbir vrhova je gornja procena za uzorke. Vrhovi GPU encode/decode i VRAM su za uređaj 0 na oko 200 ms plus trajanje upita. null znači nedostupno.
- ts_kbps uključuje MPEG-TS overhead i koristi trajanje zatvorenih mapa. fps_wall i delivery_speed uključuju start i pražnjenje. FFmpeg može čitati u naletima. dropped je manjak prema planiranom broju posle half selekcije, uključujući nepredati rep u slučaju pada. extra broji višak. missed_pairs broji nepotvrđene parove.
- encode_mean_ms i encode_peak_ms su procene između prijema dve FFmpeg debug_ts linije za isti PTS na ulazu i izlazu enkodera. Uključuju baferovanje i kašnjenje loga. Proveriti latency_samples prema frames. first_live_ms meri vreme od pokretanja grane do detekcije validiranog index.m3u8. Nema mrežne komponente.
- max_pts_error_ticks poredi oba domena uz mux offset sa sintetičkim satom. max_frame_utc_error_us proverava UTC iz mape za svaki kadar, max_pdt_error_us prvi kadar svakog segmenta. Referenca je poznati CFR i sidro 2026-01-01 UTC. Ove mere ne dokazuju sinhronizaciju sistemskog sata. Ne menjati arhivu radi merenja.
