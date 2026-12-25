# Provera renditiona u pregledačima (Chromium, Firefox, WebKit)

Ručna provera, nije u CI-ju. Proizvodni kod se ne dira: `server.py` je loopback emulacija rute nad `renditions.serve` (200, 404, 410), `page.html` vezuje punu hls.js i oporavlja plejer po ugovoru `hlsEngine.ts`, `renditions.spec.ts` i `playwright.config.ts` su Playwright test.

Spoljne zavisnosti (ništa se ne instalira na host):
- `ffmpeg` i `python3` na hostu (server pravi izvor sa dva tona i objavljuje generacije);
- Docker slika `mcr.microsoft.com/playwright:v1.66.0-noble`;
- checkout sa `frontend/node_modules` koji sadrži `hls.js` (pun build) i `@playwright/test` (npr. PR #46), putanja u `FRONTEND`.

```
FRONTEND=/putanja/do/checkout/frontend proxy/browser/run.sh          # sva tri pregledača, 6 testova
FRONTEND=... proxy/browser/run.sh --project=chromium
```

Testovi: izbor obe trake (segmenti samo izabrane trake, iz jedne epohe), kontinuitet dok se objavljuje nova generacija (u Chromium-u i ton 440 Hz), istek stare generacije (HTTP 410) i oporavak plejera od mastera na novoj epohi. Bafer plejera je ograničen na 6 s da bi plejer dohvatao segmente tokom reprodukcije (inače hls.js odmah baferuje celu 40 s sesiju).

`*.ts` je u korenskom `.gitignore` (medijski segmenti); ovde je izuzet (`!proxy/browser/*.ts`) da bi test bio verzionisan.
