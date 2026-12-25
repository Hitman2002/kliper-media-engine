# F-SEC11-1 · minimalna reprodukcija gubitka završnog SRT paketa (GATEWAY-SEC-1.2)

Samo dijagnostika; nije deo Gateway-a ni test paketa. Zaključak i tabela merenja: `docs/gateway-sec-1-libsrt.md`.

- `tail.c` · pošiljalac šalje N numerisanih datagrama od 1316 B i jedan završni od 188 B, pa zatvara na zadati način
  (`now`, `drain`, `linger<s>`, `sleep<ms>`); prijemnik broji datagrame i ispisuje zašto se završio. Okolina:
  `TAIL_GAP_MS` (pauza pre poslednjeg slanja), `TAIL_LAT` (latencija u ms), `TAIL_RETRY_MS` (da li se rep može pročitati posle SHUTDOWN-a).
- `Dockerfile.libsrt-1.5.7` · gradi alat sa libsrt iz pinovanog recepta (`gateway/libsrt`; kontekst: direktorijum sa `libsrt/` i `tail.c`).
- `Dockerfile.control-libsrt-1.5.3` · isključivo kontrola: Alpine `libsrt` 1.5.3. Ne koristi se u Gateway-u ni u kandidatu.
- `matrix.sh SEND PRIJEM NAČIN` · pokreće prijemnik i pošiljaoca u internoj Docker mreži `kliper-sec12-net` (bez izlaza).
  Primer: `GAP=300 LAT=120 ./matrix.sh 157 157 sleep130`.

Izmereno (GAP=300 ms, latencija 120 ms, 3 pokretanja po varijanti, oba smera 1.5.7/1.5.3): `now`, `linger5` i `sleep30` prime 3000 od 3001 datagrama;
`sleep130` prime 3001. Latencija 40 ms: čekanje 20 ms gubi, 60 ms prolazi; latencija 300 ms: 150 ms gubi, 320 ms prolazi.
