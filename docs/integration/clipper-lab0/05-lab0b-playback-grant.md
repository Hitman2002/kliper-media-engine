# 5. Predlog LAB-0B: playback grant i zaštita HLS lanca

**Samo predlog ugovora. Ništa nije implementirano, nijedna ruta nije dodata i LAB-0B nije odobren.** Polazište je [dvr-proxy-contract.md](../../dvr-proxy-contract.md) odeljak 3 („Browser player (predlog)“). Ovaj dokument ga sužava i ispravlja na tačkama koje je revizija otvorila.

## 1. Razdvajanje privilegija

| Uloga | Pravo |
|---|---|
| `monitor` | samo čitanje (šest GET ruta LAB-0A). **Ne sme da izdaje grantove** |
| `playback` (nova, posebna) | izdavanje i opoziv grantova za proxy HLS. Ne sme da čita konfiguraciju kanala ni da menja bilo šta |
| `manage` | upravljanje kanalima. Nema pravo izdavanja grantova |

Izdavanje grant-a **menja stanje** (zapis grant-a u memoriji servera), pa ga nikad ne dobija `monitor`. Jedan token jedne uloge: Clipper backend koristi poseban `playback` token za izdavanje i poseban `monitor` token za čitanje. Browser ne vidi ni jedan od njih, samo grant.

## 2. Vreme: relativni TTL i monotono merenje

- Grant ima **relativni** `ttl_seconds` (LAB-0B: 900, gornja granica 14400). Odgovor vraća `ttl_seconds`, ne apsolutno vreme isteka na koje bi se klijent oslanjao.
- Server meri istek **monotonim satom** (`time.monotonic()`) od trenutka izdavanja. Skok zidnog sata (NTP, ručna promena, suspend) ne produžava ni ne skraćuje grant.
- Klijent takođe meri relativno, svojim monotonim satom, od prijema odgovora.
- Grantovi žive u memoriji procesa. **Restart servera poništava sve grantove** (fail-closed); klijent traži nov. Zato nema stanja koje bi moralo da se čuva i ažurira posle rollback-a.
- U putanji ne ide istek, nego neprozirni identifikator i HMAC: `/play/{grant_id}.{hmac}/index.m3u8`, gde je `hmac = HMAC-SHA256(serverski ključ, grant_id | session | proxy)`. Istek i opoziv se proveravaju iz zapisa na serveru, ne iz putanje.

## 3. Obnova i opoziv

- **Obnova** je izdavanje **novog** grant-a pre isteka (klijent počinje na polovini TTL-a). Stari ostaje važeći do svog isteka ili opoziva, pa nema prekida reprodukcije. Grant se nikad ne produžava.
- **Opoziv:** po `grant_id` (jedan gledalac), po sesiji (svi grantovi te sesije) i globalno (rotacija serverskog ključa ili restart). Opozvan grant daje 404 odmah, i za već učitanu listu. Zapis opoziva živi u memoriji koliko i grant.
- Ograničenja: najviše N istovremenih grantova po sesiji, ograničenje brzine izdavanja i čitanja; prekoračenje daje 429.

## 4. Zaštita lanca

**Liste (master i media):**
- samo **relativni** URI-ji, bez apsolutnih URL-ova i drugih hostova; grant se nasleđuje iz putanje, pa hls.js i Safari ne trebaju zaglavlje;
- `Cache-Control: no-store`, `Referrer-Policy: no-referrer`, bez `Set-Cookie`, CORS samo za jedan Clipper origin (ne `*`);
- ne sme da se pojavi `session=` ni bilo koji drugi upitni parametar koji nosi ovlašćenje.

**Segmenti:**
- važe samo za sesiju i proxy iz grant-a; original, mape (`/map`) i `resolve` se ne otvaraju grantom;
- putanja sa `..`, kodiranim kosim crtama, drugom sesijom ili prefiksom daje 404 (ne 403), da se ne otkrije postojanje;
- `Range` je dozvoljen samo unutar tog segmenta; isti `no-store`.

**Preusmerenja:**
- grant sme da završi samo na putanji **unutar** `/play/{grant_id}.{hmac}/`; nikad 30x ka drugom hostu ni ka putanji bez granta;
- greške (401/403/404/429) ne vraćaju `Location` ni telo koje ponavlja grant.

**Cache slojevi (browser, proxy, CDN):**
- svaki odgovor `no-store`, uključujući 404 i greške; nijedan odgovor nije keširan zajednički. Ako se kasnije uvede CDN, ključ keša mora uključivati `grant_id`, ili se keš isključuje;
- nema `ETag`/`Last-Modified` koji bi dopustili uslovne zahteve preko opozvanog grant-a.

**Logovi i trag:** u pristupnim logovima Engine-a, proxy-ja i Clipper-a putanja `/play/<…>/` se redigje; zapisuju se samo skraćeni `grant_id` (8 znakova), sesija i MEDIA-SEQUENCE, nikad ceo URI. Isto pravilo kao u [proceduri](../../first-live-procedure.md).

**Transport:** TLS obavezan van jednog loopback domaćina; u LAB-0B domaćin-lokalno i zatvoreno.

## 5. Matrica odgovora (cilj, nije implementirano)

| Zahtev | Odgovor |
|---|---|
| izdavanje, uloga `playback`, ispravna sesija | 201 `{url, ttl_seconds}` |
| izdavanje, `monitor` ili `manage` | 403 |
| izdavanje, nepoznata sesija | 404 |
| izdavanje preko ograničenja | 429 |
| lista ili segment, važeći grant | 200 |
| istekao, opozvan ili pogrešan HMAC | 404 |
| segment druge sesije, original ili mapa sa grantom | 404 |
| bilo koji odgovor | `no-store`, bez `Location` van granta |

## 6. Šta LAB-0B ne uključuje ovde

Nijedan kod, ruta, migracija ni uloga nisu dodati. LAB-0B traži posebno odobrenje, stvaran izvor i Start, što je izvan LAB-0A.
