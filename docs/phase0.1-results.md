# Phase 0.1 — arhitektonske korekcije

Nije pronađena druga Phase 0.1 grana među udaljenim granama repozitorijuma na dan 13.12.2026. Usvojen je ADR-007 Unified Native SRT Gateway. Svi spoljni SRT ulazi idu kroz namenski worker po kanalu; DVR i MediaMTX dobijaju nezavisne tokove iz gateway-a. FastAPI/PostgreSQL ostaju control plane.

Postojeći ADR-007/008/009 dobijaju brojeve ADR-008/009/010 radi očuvanja njihovog sadržaja; istorija Git-a ostaje netaknuta. Phase 0 FFmpeg testovi dokazuju transport i nisu dokaz Stream ID enforcement-a.

Gateway implementacija i integracioni testovi pripadaju zasebnom sledećem commitu. Ne vrši se deployment na zajednički server.
