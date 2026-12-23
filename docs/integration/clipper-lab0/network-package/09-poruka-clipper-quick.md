# 9. Predlog poruke Clipper Quick timu

> Nacrt, ne šalje se bez odobrenja vlasnika. Ne sadrži tokene ni digeste.

**Tema:** LAB-0A: stanje i šta nam treba od vas

Zdravo,

PR #28 (Clipper LAB-0A: dokumentacija, probe, testovi) je nezavisno prihvaćen i je integrisan u `feature/local-media-pipeline`. Pripremili smo i zaseban nacrt mrežnog paketa za prvi zajednički termin. **Ništa još nije primenjeno i stvarni LAB-0A nije odobren**; čekamo zatvaranje preduslova B2–B6.

Šta je dogovoreno i fiksno:
- samo `http://127.0.0.1:18181` na istom domaćinu, samo GET, samo šest ruta (`/health/live`, `/health/ready`, `/api/v1/channels`, `/api/v1/channels/{id}`, `.../status`, `.../telemetry`), bez preusmerenja i proksija;
- polling 5 s, prag svežine 15 s, OK/UNKNOWN/STALE kao u ugovoru; nevalidan odgovor odmah prekida;
- slot 01 ostaje `stopped`; nema Start-a, kanala, SRT-a ni playback-a.

Šta Engine server sprovodi, a šta vi:
- `monitor` token **ne može** da menja ništa (403), ali **nije ograničen na jedan kanal**: čita sve slotove i njihovu punu konfiguraciju (bez passphrase-a). Ograničenje na jedan UUID mora da sprovede vaš adapter (`allowed_channel_ids` sa tačno jednim UUID-om koji pročitate iz odgovora; primer: `network-package/rendered/adapter-config.example.json`). Molimo da konfiguracija ne loguje ni prosleđuje podatke drugih slotova.

Šta tražimo od vas:
1. Potvrdu predloženih kriterijuma: najmanje 95 % OK očitavanja i najviše dva uzastopna ne-OK. Do vaše potvrde ostaju samo predlog.
2. Token generišete sami (`secrets.token_hex(32)`, fajl 0600 na vašem domaćinu) i šaljete nam **samo SHA-256 digest** kanalom koji vlasnik odredi. Ne u repozitorijum, PR ni komentar.
3. Podatke za manifest (potpisujemo ga **pre** nego što se mreža uključi; izvršenje se upisuje posle): verzija, commit (vaš `09af1933…` ili noviji), hash build artefakta, hash probe i klijentske konfiguracije.
4. Na kraju prozora, **posle** što vlasnik ukloni vaš unos i ponovo učita API, a **pre** zatvaranja puta: jedan `GET /api/v1/channels` starim tokenom i javite samo ishod (status, telo, vreme). Očekuje se HTTP 401 sa telom `{"detail":"Authentication required"}`. Token ne šaljete nikome. Zatim uništite fajl tokena i potvrdite vreme.
4a. Fajl tokena: običan fajl, mod 0600, vaš vlasnik (`lab0a.py check token-file`, pokrećete vi na svom domaćinu).
5. Predloge termina (60 min: 15 preflight, 15 komunikacija, 20 monitoring, 10 zatvaranje).

Hvala!
