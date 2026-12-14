# REST API vodič · Phase 1B.1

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
    "latency_ms": 120, "desired_state": "stopped"
  },
  "revision": 1,
  "passphrase_configured": false,
  "status": {"desired_state":"stopped","observed_state":"unknown","process_health":"unknown"}
}
```

Pre izmene pročitaj `GET {id}/configuration`. Pošalji kompletnu konfiguraciju i trenutni ETag. Polje `passphrase` izostavi da bi postojeća vrednost ostala šifrovana ili pošalji `null` za uklanjanje. Za postavljanje koristi privatan JSON fajl preko `--json @put-request.json`. Stream ID je vidljiv ovlašćenom klijentu kao identifikator toka i u njega ne stavljaj tajne.

```bash
curl --fail-with-body --config "$KLIPER_CONTROL_DIR/manage.curl" \
  -X PUT -H 'If-Match: "1"' \
  --json '{"name":"Test Caller","mode":"caller","enabled":true,"remote_host":"camera.example.test","remote_port":9500,"latency_ms":120}' \
  "$base/$channel_id/configuration"
```

Očekuj `200` i `ETag: "2"`. Dve izmene istog ETag-a daju jedan uspeh i jedan `412`. Dve aktivacije istog UDP porta kao konfiguracione rezervacije daju jedan uspeh i jedan `409`. Pozivi `start`, `stop` i `restart` vraćaju `501`. Potpuna lista ruta i semantika su u [API ugovoru](api-contract.md).
