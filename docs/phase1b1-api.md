# REST API vodič · Phase 1B.1.1

Swagger UI je na `/docs`, a mašinski OpenAPI na `/openapi.json`. Sve operacije nad kanalima zahtevaju Bearer token. `monitor` čita. `manage` čita i menja konfiguraciju. Statusi `observed_state` i `process_health` iznose `unknown` dok Phase 1B.2 ne poveže supervisor.

```bash
base=http://127.0.0.1:18081/api/v1/channels
curl --fail-with-body --config "$KLIPER_CONTROL_DIR/manage.curl" -i \
  --json '{"slot":1,"name":"Test ch01","enabled":true,"mode":"listener","latency_ms":120}' \
  "$base"
curl --fail-with-body --config "$KLIPER_CONTROL_DIR/monitor.curl" "$base"
```

Primer odgovora `201` uključuje `Location` i `ETag: "1"`. ID ispod je primer.

```json
{
  "id": "53d87004-cc66-4b78-9be9-492e90192287",
  "slot": 1,
  "configuration": {
    "name": "Test ch01", "enabled": true, "mode": "listener",
    "bind_host": "127.0.0.1", "bind_port": 12020, "remote_host": null,
    "remote_port": null, "stream_id_policy": "disabled",
    "expected_stream_id": null, "outgoing_stream_id": null,
    "latency_ms": 120, "allowed_cidrs": ["127.0.0.1/32"], "allow_public_cidr": false
  },
  "revision": 1,
  "passphrase_configured": false,
  "status": {"desired_state":"stopped","observed_state":"unknown","process_health":"unknown"}
}
```

Pre izmene pročitaj `GET {id}/configuration`. Za parcijalnu izmenu pošalji PATCH i trenutni ETag. PUT je potpuna zamena i zahteva sva javna konfiguraciona polja, uključujući ona sa null vrednošću, i konkretan lokalni port. Izostavljena passphrase se čuva. Eksplicitni null je briše. Za postavljanje koristi privatni JSON fajl. Stream ID je vidljiv ovlašćenom klijentu kao identifikator toka, pa u njega nemoj stavljati tajne.

```bash
curl --fail-with-body --config "$KLIPER_CONTROL_DIR/manage.curl"   -X PATCH -H 'If-Match: "1"' --json '{"name":"Novi naziv"}'   "$base/$channel_id/configuration"
```

Očekuj `200` i `ETag: "2"` uz ista ostala polja. Dve izmene istog ETag-a daju jedan uspeh i jedan 412. Konflikt porta daje 409. Konfiguracione rute ne menjaju lifecycle nameru, a Start, Stop i Restart vraćaju 501. Granica tela mutacija je 16 KiB i veći autorizovani zahtev daje 413. [Potpun REST ugovor](api-contract.md)
