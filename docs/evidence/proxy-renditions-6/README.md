# PROXY-RENDITION-6 — dokazi (nalazi A, B, C iz PR47v5, kandidat 1421ed6)

| Nalaz | Pre (`before-1421ed6.log`) | Posle (`after-reproductions.log`) |
|---|---|---|
| A čitaoci | 8 čitalaca: tonovi `[440, 880, 880]` | 8 čitalaca: `[440, 440, 440]`; novi čitalac 880/880/880 (test `SessionConsistency`) |
| B čistač | posle pauze čistača: `old,new,master: True False False` | `publish` čeka lock čistača, ništa se ne gubi (`cleanup-serialised.py`: master, `.view`, nova epoha, prethodna sa punim zadržavanjem) |
| B zadržavanje | 31 s simulirano: prethodna generacija odmah obrisana | `old exists True` (zadržavanje od povlačenja) |
| C PAT/PMT | `bad-second CRC … publish 2 master True` (oba PID-a) | `SegmentError`, master ne nastaje, prethodno izdanje netaknuto; ispravno ponavljanje: 2 |

`after-tests.log`: 69 testova, OK (8 originalnih bez izmene kriterijuma, 33 ranijih regresija, 28 novih u `proxy/test_renditions_epochs.py`).
Nezavisne skripte paketa PR47v5 (`prepare`, `republish`, `rates`, `scan`, `ts`, `readers`, `repeat`) prolaze; `cleanup.py` pretpostavlja da `publish` prolazi dok čistač drži lock, što je upravo ono što se sada serijalizuje, pa je dat ekvivalent `cleanup-serialised.py`.
Sopstveni pregled je dodatno našao i zatvorio: FIFO u izvedenom skupu je blokirao čitač (`O_NONBLOCK`), `serve` nad simboličkim linkom u rootu vraćao `SegmentError` umesto „nema fajla", proces ubijen posle prebacivanja a pre mastera ostavljao je root imena u neskladu (`_repair`).
