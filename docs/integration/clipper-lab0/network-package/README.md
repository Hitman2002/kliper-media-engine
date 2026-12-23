# LAB-0A mrežni paket (nacrt za nezavisnu reviziju)

**Status: pripremljen, NIJE primenjen i ne sme se primeniti bez odobrenja B1–B6 ([08](08-b2-b6-preduslovi.md)).** Odobrena je izrada, ne primena. Ništa u ovom paketu nije izvršeno nad gostom, VM-om, mrežom ili stvarnim kredencijalima. Sve provere su izvršene samo nad sintetičkim ulazima.

## 1. Šta paket jeste

Dva izdvojena dela ([02, 1](../02-mreza-i-identiteti.md) ostaje izvor dizajna):

| Deo | Gde | Uloga |
|---|---|---|
| Generator i provere | [`lab/network/lab0a/lab0a.py`](../../../../lab/network/lab0a/lab0a.py) | `render` piše datoteke paketa; `check` je samo čitanje (QEMU argumenti, portovi, slušaoci, nft, unos tokena, adapter, manifest, zatvaranje) |
| Izvedene datoteke | [`rendered/`](rendered/) + `rendered/SHA256SUMS` | units, nft, QEMU argumenti, skripte gosta (podrazumevano samo plan), šabloni |
| Testovi | [`control_plane/tests/test_lab0a_network.py`](../../../../control_plane/tests/test_lab0a_network.py) | 18 testova nad sintetičkim ulazima, uključujući negativne mrežne i autorizacione scenarije |

## 2. Topologija (precizno)

```
Clipper backend, isti domaćin ──TCP── 127.0.0.1:18181 (domaćin, samo loopback)
      │ QEMU: -netdev user,id=lab0a,restrict=on,hostfwd=tcp:127.0.0.1:18181-:18082
      ▼
 gost 10.0.2.15:18082  kliper-lab0a-proxy.socket (systemd-socket-proxyd, jedini slušalac na NIC-u)
      │ samo ka
      ▼
 gost 127.0.0.1:18081  kliper-api (NEPROMENJEN, IPAddressDeny=any, IPAddressAllow=localhost)
```

- Domaćin sluša **samo** `127.0.0.1:18181`; nikad `0.0.0.0` ni `::`. `restrict=on`: gost ne dopire do domaćina ni spoljnog sveta; nema mosta, tap-a, deljenja, `guestfwd`, DNS-a.
- Gost: nft tabela `inet kliper_lab0a` (`policy drop` na input i output): input samo `lo`, uspostavljene veze i `10.0.2.2 → 10.0.2.15:18082`; output samo `lo` i odgovori ka `10.0.2.2`. Proxy jedinica ima `IPAddressDeny=any` i dozvoljava samo `localhost` i `10.0.2.2`.
- API kod, API jedinica i njene IP restrikcije se ne menjaju. Produkcioni REST API nepromenjen.

## 3. Šta primorava server, a šta samo klijent (ne mešati)

| Ograničenje | Ko ga sprovodi | Napomena |
|---|---|---|
| Samo čitanje (GET) | **Engine**: uloga `monitor` dobija 403 na svaku izmenu ([03, 7](../03-api-ugovor.md#7-matrica-http-odgovora)) | Proxy je TCP prosleđivač i **ne filtrira metode**; read-only je serverska uloga, ne mrežna |
| Samo `127.0.0.1:18181` | host QEMU `hostfwd` + sonda (`http_call`) | Bilo koji lokalni proces domaćina može da otvori vezu na 18181; zaštita je token |
| Šest GET ruta | **sonda i Clipper adapter** | Server ne ograničava rute `monitor` tokena |
| Jedan UUID | **samo Clipper adapter** (`allowed_channel_ids`, [`adapter-config.example.json`](rendered/adapter-config.example.json)) | **Engine NE ograničava `monitor` token na jedan kanal**: token čita sve slotove i njihovu punu konfiguraciju (nikad passphrase). Ograničenje nije bezbednosna granica |
| Jedan unos tokena, samo digest | proces razmene ([02, 10](../02-mreza-i-identiteti.md#10-bezbedna-razmena-privremenih-kredencijala)) + `check token-entry` | Token ne putuje ka nama |

## 4. Kako se paket koristi (po koracima, svaki posebno odobren)

Redosled i faze manifesta (`draft` → `consent` → `record`) su u [06](06-preflight-i-verifikacija-builda.md) i [07](07-zajednicki-runbook.md); ovde samo veza sa paketom:

1. **Pregled** (sada): `python3 -I lab/network/lab0a/lab0a.py render OUT` pa `diff -r OUT rendered`; `cd rendered && sha256sum -c SHA256SUMS`; `lab0a.py check inventory PACKAGE-SHA256SUMS --root .` mora dati 0 (svih isporučenih fajlova: dokumenti 06–10, README, `rendered/*`, generator, `guest_ops.py`, test).
2. **Pre termina** (07): B2 → B4 (boot bez mreže) → čitanje sa konzole → B5 → adapter/identitet → manifest `draft` → B6 potpis (`consent`) → B3 odobrenje primene.
3. **Apply** (kat. C, svaka stavka posebno): `guest-apply.sh --apply` i `guest-identity-add.sh --apply` uz `LAB0A_ATTEMPT_ID`, `LAB0A_APPROVAL_REF`, `LAB0A_REVIEWED_COMMIT`, `LAB0A_INVENTORY_SHA` i `LAB0A_PACKAGE_SHA`; jedan pokušaj je vezan za jedno odobrenje. Bez `--apply` skripte samo ispišu plan. Prekid, delimična primena i ponavljanje: [06, 3a](06-preflight-i-verifikacija-builda.md#3a-prekid-delimična-primena-i-ponavljanje-n3).
4. **Prozor** 60 min ([07](07-zajednicki-runbook.md)).
5. **Zatvaranje** ([06, 3](06-preflight-i-verifikacija-builda.md#3-rollback-i-zatvaranje-pristupa-dogovoreni-redosled-i-dokazi-n4)); hitno zatvaranje (`guest-rollback.sh`, `guest-identity-remove.sh`) ne zavisi od odobrenja.

**Veza sa pregledanom verzijom (N5).** Pregledana i odobrena verzija je određena tačnim git SHA i [PACKAGE-SHA256SUMS](PACKAGE-SHA256SUMS) (SHA-256 svih isporučenih fajlova); oba se upisuju u manifest (`package.git_commit`, `package.inventory_sha256`), zajedno sa referencom odobrenja (`package.approval_ref`). Skripte gosta odbijaju rad ako `LAB0A_PACKAGE_SHA` nije SHA-256 `rendered/SHA256SUMS` ili ako se neka isporučena datoteka razlikuje od njega. Objava izvoza: `lab0a.py check export …` odbija kredencijale, pune UUID-ove i nepoznate 64-heks vrednosti; sirovi operativni zapisnik se ne objavljuje.

## 5. Granice ovog paketa (iskreno)

- nft pravila su proverena sintaksom (`nft -c` u izolovanom namespace-u) i tekstualno, ali **ne i na stvarnom gostu**. Ako gost već ima drugu input tabelu sa `policy drop`, ona može i dalje odbaciti port: `check nft --phase during` to prijavljuje kao `REVIEW`, a primena se tada ne nastavlja bez izmene plana.
- Stvarni sadržaj `ss -ltn` i `nft list ruleset` gosta nije poznat (gostu se ne pristupa). Provere su napisane prema dokumentovanom stanju.
- `systemd-socket-proxyd` putanja (`/usr/lib/systemd/systemd-socket-proxyd`) i dostupnost u gostu potvrđuju se u preflight-u B.
- Proba ne dokazuje ništa o mreži dok se ne izvrši stvaran LAB-0A; ovo je priprema.
