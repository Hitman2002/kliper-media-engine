# PROXY-RENDITION-7 — pregledači na `ep-<id>` rasporedu (glava 6ec1886)

`proxy/browser/` (`run.sh`, `server.py`, `page.html`, `renditions.spec.ts`): loopback server nad `renditions.serve` (200/404/410), stranica sa punim hls.js 1.x iz PR #46 (`node_modules`) i Playwright 1.66 slika, Chromium + Firefox + WebKit. Pokretanje: `FRONTEND=<checkout>/frontend proxy/browser/run.sh`. Nije u CI-ju (traži Docker sliku sa pregledačima); proizvodni kod se ne dira.

Rezultat (`browsers.log`): 6/6 prolazi (po 2 testa u svakom pregledaču, nijedan preskočen).

| Provera | Šta test tvrdi |
|---|---|
| Izbor obe trake | master nudi „Traka 1/2"; posle izbora druge svi segmenti dolaze iz `aN` te trake, iz jedne epohe, bez fatalnih grešaka |
| Kontinuitet pri objavi | dok klijent svira, objavi se nova generacija (zamenjen redosled tonova): slika napreduje, svi zahtevi 200, svi segmenti ostaju iz epohe sesije, nema fatalnih grešaka; Chromium: i dalje 440 Hz (WebAudio) |
| Istek generacije | posle `grace=0` sledeći zahtev dobija 410, hls.js prijavljuje fatalnu mrežnu grešku 410 |
| Oporavak plejera | ponovno vezivanje od mastera sa pozicijom (ugovor `hlsEngine.ts`): reprodukcija napreduje, nova sesija je u tačno jednoj (novoj) epohi, nikad staroj, izabrana traka ostaje |

Nedostataka u PR #47 nije bilo; promena proizvodnog koda nema. Dizajn testa: hls.js baferuje cele 40 s odjednom, pa su `maxBufferLength/maxMaxBufferLength` ograničeni na 6 s da plejer dohvata segmente tokom reprodukcije (inače nema zahteva koji bi pogodili istekli epoh). Oporavak je u stranici harness-a po ugovoru aplikacije, ne u aplikaciji PR #46.
