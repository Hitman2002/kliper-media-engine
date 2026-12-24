# CI: korak „Gateway images with the DVR branch” pada na nepromenjenoj osnovi

**Nalaz za Gateway vlasnika; ništa u Gateway-u nije menjano.** Nije deo DVR-TAIL-1.

## Reprodukcija

- Nepromenjena integraciona osnova `feature/local-media-pipeline` @ `b7667e43fcd246c7bc7d1f357d7a1fd235e468ff`, `workflow_dispatch` nad `dvr-ci.yml`: run `51472804602`. Svi koraci pre „Gateway images” prolaze (ruff, format, recorder/playlist/API testovi); „Gateway images with the DVR branch” pada, ASan/UBSan korak je preskočen.
- Isto na PR #37 (`security/gateway-sec-1-libsrt`, run `51468895944`) i na PR #45 (run `51471708672`).
- Raniji prolaz: run `51465092687` (PR #45, 2026-12-23 23:37Z) i dispatch `51463411223` (23:26Z); prvi pad `51468895944` u 00:01Z. Kod DVR-a između tih pokretanja nije bio razlog (osnova pada identično).

## Uzrok

`gateway/tests/Dockerfile.sanitizer` (osnova `ubuntu:24.04@sha256:168a88cc…`) instalira `gcc=4:13.2.0-7ubuntu1 libc6-dev=2.39-0ubuntu8.13 libsrt-openssl-dev=1.5.3-1build2 libjansson-dev=2.14-2build2`. Ubuntu je u `noble-security` objavio `libc6 2.39-0ubuntu8.14` (i `libc-dev-bin`), a `libc6-dev=…8.13` zahteva tačno `libc6 (= 2.39-0ubuntu8.13)` i `libc-dev-bin (= …8.13)`. `libc6` i `libc-dev-bin` nisu pinovani, pa apt bira `8.14` i izlazi sa:

```
libc6-dev : Depends: libc6 (= 2.39-0ubuntu8.13) but 2.39-0ubuntu8.14 is to be installed
            Depends: libc-dev-bin (= 2.39-0ubuntu8.13) but 2.39-0ubuntu8.14 is to be installed
E: Unable to correct problems, you have held broken packages.
```

Lokalno ponovljeno u jednokratnom kontejneru (`apt-get install -s` sa istim pinovima nad istim digest-om slike): isti ishod; `apt-cache policy libc6` pokazuje kandidata `8.14` iz `noble-security`, `8.13` samo u `noble-updates`.

## Predlog (odluka Gateway vlasnika)

Dosledno pinovati ili podići ceo skup `libc6`, `libc6-dev`, `libc-dev-bin` na istu verziju (npr. `2.39-0ubuntu8.14`), uz isti pristup za buduće bezbednosne izdanje, ili graditi iz snapshot-a repozitorijuma koji je zamrznut. Ovaj nalaz ne menja ni jedan Dockerfile.
