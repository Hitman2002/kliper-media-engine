# Troubleshooting · Channel Manager 1B.1

| Simptom | Provera i postupak |
|---|---|
| Servis odbija start | Proveri tri `KLIPER_*_FILE` putanje, vlasništvo, prava 0600, format JSON-a, Fernet ključ i profil. Koristi obične fajlove. |
| `/health/ready` ili konfiguracija daju 503 | Proveri status svog DB kontejnera i lokalni port. Primeni migracije. Proveri da konekcija cilja bazu `kliper`. U logu traži `event=control_database_unavailable`. |
| Migracija odbija stanje | Sačuvaj backup, proveri sadržaj `schema_migrations` i tačnu verziju checkout-a. Verzije koje su već primenjene zadržavaju sadržaj i checksum. |
| 401 ili 403 | Proveri Bearer zaglavlje i da li nalog ima `manage`. Token ne dodaj u URL, log ili primer. |
| 409 | Proveri slot i UDP port svih omogućenih kanala. Lokalni profil konzervativno rezerviše ceo port kroz sve bind adrese. |
| 412 ili 428 | Pročitaj konfiguraciju i njen ETag. Ponovi sopstvenu izmenu sa važećim `If-Match`. |
| 422 | Proveri režim, loopback, UDP 12020–12029 i tipove polja prema OpenAPI-ju. Odgovor rediguje podatke zahteva. |
| 501 ili prazna telemetrija | Kontrola gateway procesa i stvarna telemetrija pripadaju Phase 1B.2. |
| TCP port je zauzet | Odaberi slobodan loopback port za svoj kontejner ili API. Očuvaj postojeće procese i mreže. |

[Instalacija](phase1b1-installation.md) · [API vodič](phase1b1-api.md)

Za 413 smanji telo mutacije ispod 16 KiB. Za 422 pri PATCH-u proveri konačnu kombinaciju sa postojećim redom. Pri promeni režima eksplicitno uskladi CIDR, Stream ID i remote endpoint. Za 503 proveri checksum šeme i originalni Fernet ključ. `event=control_database_contention` označava prolazni SQL konflikt zaključavanja. Ponovo pročitaj ETag pre ponavljanja.
