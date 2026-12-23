# Stabilizacija testa `test_peer_gone_after_accept_keeps_the_listener`

Draft PR na osnovi `750e9a6407954d8f5ee141d53aaabeb74b139a86`. Produkcioni Gateway kod nije menjan.

## Problem

Na PR-u #32 (`3629aed`) korak „Verify listener recovery when a client vanishes after accept" pao je na poslednjoj asercije testa (`test_gateway.py`, `self.assertEqual(self.health()["state"], "Listening")`): `'Connected' != 'Listening'`. Sve ranije asercije istog testa su prošle (proces živ, `peer_gone` u logu, sledeći validni klijent prima medij). Test dolazi iz PR-a #31 i prošao je u CI-ju #31 više puta.

## Pitanje: trka u testu ili stvarni problem lifecycle-a?

Instrumentisana kopija koraka testa (`docs/evidence/gateway-peer-gone-test-stability/timeline_probe.py`) uzorkuje `health.json` na 5 ms **odmah** po povratku procesa pošiljaoca, pre `assert_received()` (koji sam traje ~0,27 s zbog `docker run ffprobe`), i poredi sa vremenskim oznakama Gateway logova (`docker logs --timestamps`).

| Događaj (vreme u odnosu na povratak pošiljaoca) | Bez opterećenja (10 runova) | 8 CPU petlji (30 runova) |
|---|---|---|
| odbijen nestali klijent (`rejected/peer_gone`, rezervacija oslobođena, `srt_close`) | −1,87 … −1,91 s | −2,30 … −2,58 s |
| prihvaćen validni klijent (`state/accepted`) — dokaz da je rezervacija oslobođena | −0,67 … −0,71 s | −0,70 … −0,87 s |
| Gateway beleži kraj izvora (`disconnected/source_lost`, `state/source_lost`) | −0,11 … −0,14 s | −0,17 … −0,28 s |
| `health.json` prvi put kaže `Listening` | 0,000 s (10/10) | 0,000 s u 27/30; 0,005 / 0,011 / 0,021 s u 3/30 (prvo uzorkovanje je još videlo `Connected`) |

Zaključak merenja: Gateway uvek pređe u `Listening` (40/40 posmatranja, najkasnije 21 ms posle povratka pošiljaoca) i uvek pre nego što se proces pošiljaoca vrati u test, ali **objavljeno stanje u `health.json` kasni za logom** za vreme koje zavisi od raspoređivanja procesa. Nema slučaja u kome stanje ostaje `Connected`. Test je čitao `health.json` jednom, bez čekanja, pa je zavisio od tog kašnjenja.

Šta ovo ne dokazuje: konkretan CI pad **nije reprodukovan lokalno**. Stara verzija testa pod 24 CPU petlje prošla je 30/30. Kašnjenje od ≤21 ms koje sam izmerio je znatno kraće od ~0,3–0,6 s koje test sam provede u `assert_received()` pre provere, pa je za CI pad potrebna jača zagušenost (CI runner sa 2 vCPU i Docker-om) nego što sam lokalno postigao. Zaključak „vremenska trka u testu" je zato najbolje objašnjenje koje dokazi podržavaju, ne dokazan uzrok tog jednog pada. Ako se pad ponovi sa stanjem koje ostaje `Connected` i posle 10 s, to je stvarni nalaz o Gateway-u i korekcija testa to neće prikriti.

## Korekcija (samo test)

`gateway/tests/test_gateway.py`: nova metoda `wait_state(expected, attempts=100)`, ograničeno čekanje 100 × 0,1 s = 10 s — isti budžet koji `test_acceptance.py` i `test_writer_lock.py` već dozvoljavaju za „source did not end". Poslednja asercija testa `self.assertEqual(self.health()["state"], "Listening")` postaje `self.wait_state("Listening")`. Nema proizvoljnog `sleep`-a (čeka se na uslov, ne na vreme), nema povećanja postojećih timeout-a, nema uklonjenih asercija i nema automatskog ponavljanja testa. Ako stanje ne stigne, test pada sa porukom koja sadrži stanje u kome je Gateway zaglavljen.

Nova datoteka `gateway/tests/test_wait_state.py` (4 unit testa, bez Docker-a) proverava: kasno objavljeno stanje se prihvata, odmah `Listening` troši jedno čitanje, zaglavljeno `Connected` pada sa tim stanjem posle tačno 100 čitanja, `Error` se ne meša sa `Listening`.

## Dokazi pre i posle

| Provera | Rezultat |
|---|---|
| Stari test, 24 CPU petlje, 30 runova | 30/30 prošlo (CI pad lokalno nije reprodukovan) |
| Novi test, bez opterećenja, 30 runova | 30/30 |
| Novi test, 8 CPU petlji, 30 runova | 30/30 |
| Novi test, 24 CPU petlje, 30 runova | 30/30 |
| Negativna kontrola — Gateway mutant koji se posle gubitka izvora nikad ne vraća u `Listening` | novi test **pada** (`'Connected' != 'Listening'`, posle ograničenog čekanja) |
| Negativna kontrola — Gateway mutant koji ne oslobađa rezervaciju posle `peer_gone` | novi test **pada** (sledeći klijent odbijen, sender rc 251) |
| Nepromenjen Gateway | prolazi |
| Unit testovi (`wait_state`, dijagnostika) | 19/19 |
| Hooks image: `test_peer_gone…` + `test_fatal_option…` | 2/2 |
| ASan/UBSan hooks image: ista dva | 2/2, bez nalaza |
| Release: `test_aborted…`, `test_100_synchronized…`, `test_invalid_config`, caller sa/bez Stream ID-a, `second_caller`, `caller_heartbeat` | 6/6 (341 s) |
| Originalni 60 s broadcast test (`-xerror`) | prolazi (62 s) |

Mutanti su pravljeni u privremenoj kopiji izvora van repozitorijuma i nisu komitovani. Sirovi izlazi: `docs/evidence/gateway-peer-gone-test-stability/`.
