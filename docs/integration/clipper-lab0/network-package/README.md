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

1. **Pregled** (sada): `python3 -I lab/network/lab0a/lab0a.py render OUT` pa `diff -r OUT rendered`; `cd rendered && sha256sum -c SHA256SUMS`.
2. **Preflight** ([06](06-preflight-i-verifikacija-builda.md)): A (domaćin, bez gosta), pa B (konzola gosta, tek posle B2 i B4).
3. **Apply** (kategorija C, svaka stavka posebno): domaćin dodaje `qemu-net-apply.args` pri novom startu VM-a; gost izvršava `guest-apply.sh --apply` uz `LAB0A_APPROVAL_REF`; vlasnik dodaje unos `clipper-lab0` ([`tokens-entry.template.json`](rendered/tokens-entry.template.json)) i restartuje samo `kliper-api`. Skripte bez `--apply` i bez `LAB0A_APPROVAL_REF` samo ispišu plan i ne menjaju ništa.
4. **Prozor** 60 min ([07](07-zajednicki-runbook.md)).
5. **Rollback i zatvaranje** ([06, 3](06-preflight-i-verifikacija-builda.md#3-rollback-i-potpuno-zatvaranje-pristupa)).

Dalje: [07 runbook](07-zajednicki-runbook.md) · [08 B1–B6](08-b2-b6-preduslovi.md) · [09 poruka Clipper Quick](09-poruka-clipper-quick.md) · [10 preostali preduslovi](10-preostali-preduslovi.md) · [PACKAGE-SHA256SUMS](PACKAGE-SHA256SUMS)

## 5. Granice ovog paketa (iskreno)

- nft pravila su proverena sintaksom (`nft -c` u izolovanom namespace-u) i tekstualno, ali **ne i na stvarnom gostu**. Ako gost već ima drugu input tabelu sa `policy drop`, ona može i dalje odbaciti port: `check nft --phase during` to prijavljuje kao `REVIEW`, a primena se tada ne nastavlja bez izmene plana.
- Stvarni sadržaj `ss -ltn` i `nft list ruleset` gosta nije poznat (gostu se ne pristupa). Provere su napisane prema dokumentovanom stanju.
- `systemd-socket-proxyd` putanja (`/usr/lib/systemd/systemd-socket-proxyd`) i dostupnost u gostu potvrđuju se u preflight-u B.
- Proba ne dokazuje ništa o mreži dok se ne izvrši stvaran LAB-0A; ovo je priprema.
