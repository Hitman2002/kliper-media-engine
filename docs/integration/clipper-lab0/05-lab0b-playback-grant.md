# 5. Predlog LAB-0B: minimalni playback grant i zaštita HLS lanca

**Predlog, nije implementiran i nije odobren.** U kodu postoji samo DVR/Proxy ugovor ([dvr-proxy-contract.md](../../dvr-proxy-contract.md) odeljak 3, „Browser player (predlog)“). Ovaj dokument sužava ga na najmanje potrebno za LAB-0B.

## Minimalni ugovor

1. Clipper backend (ne browser) sa svojim `monitor` tokenom traži `POST /api/v1/sessions/{id}/playback-grants`. Ova ruta **menja stanje** (izdaje grant). Zato mora imati posebnu ulogu ili posebnu privilegiju `playback`. Postojeći `monitor` je čitanje i ne sme dobiti pravo izdavanja.
2. Odgovor: `{ "url": "/play/{expiry}.{hmac}/index.m3u8", "expires_at": "…" }`. `hmac = HMAC-SHA256(serverski ključ, session | proxy | expiry)`. Ključ je odvojen od ključa za Fernet i tokene i rotira se.
3. Grant važi za **jednu sesiju** i **samo proxy** HLS. Original, mape (`/map`) i `resolve` se ne otvaraju grantom.
4. Rok kratak (LAB-0B: 15 min, najviše 4 h iz ugovora). Grant se ne produžava, nego se izdaje novi.
5. Opoziv: rotacija ključa (opoziva sve grantove) i lista opozvanih sesija. Pojedinačni opoziv nije potreban u LAB-0B.

## Zaštita HLS lanca

- **Relativni URI-ji** segmenata nasleđuju grant iz putanje, pa hls.js i Safari ne trebaju zaglavlje. Zato je grant u **putanji**, a ne u upitu, i zato nikada ne ide u log.
- **Bez prelaska grana:** segment je dostupan samo ako je njegova sesija ista kao u grantu. Putanja sa `..`, kodiranim kosim crtama, drugom sesijom ili drugim prefiksom daje 404 (ne 403, da se ne otkrije postojanje).
- **Master i media lista** ne smeju vraćati apsolutne URL-ove, drugi host ni polja koja nose tajne. Vraćaju se samo relativni.
- **Zaglavlja:** `Cache-Control: private, no-store` za liste, `Referrer-Policy: no-referrer`, CORS samo za jedan Clipper origin (ne `*`), bez `Set-Cookie`.
- **Logovi:** redakcija putanje `/play/<…>/` u pristupnim logovima Engine-a, proxy-ja i Clipper-a. Zapisuje se samo broj sesije i MEDIA-SEQUENCE, nikada ceo URI. Isto pravilo kao u [proceduri](../../first-live-procedure.md).
- **Transport:** TLS obavezan van jednog loopback domaćina. U LAB-0B isto domaćin-lokalno, zatvoreno.
- **Ograničenja:** najviše N istovremenih grantova po sesiji i ograničenje brzine, da jedan grant ne pritisne Engine. Odbijanje daje 429.
- **Bez admin tokena u browser-u:** browser nikada ne vidi `monitor` ni `manage` token.

## Matrica odgovora (cilj)

| Zahtev | Odgovor |
|---|---|
| izdavanje, ispravna uloga | 201 |
| izdavanje, `monitor` bez `playback` | 403 |
| izdavanje, nepoznata sesija | 404 |
| lista/segment, ispravan grant | 200 |
| istekao ili pogrešan HMAC | 404 |
| segment druge sesije sa tuđim grantom | 404 |
| original ili mapa sa grantom | 404 |
| previše grantova | 429 |

## Šta LAB-0B ne uključuje

Nijedna ruta i nijedan kod nisu dodati u ovom PR-u. LAB-0B traži posebno odobrenje, stvaran izvor i Start, što je izvan LAB-0A.
