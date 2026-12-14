# Phase 1A.2.3: safe Docker cleanup (R04-A, R04-B)

Base `69adb9676e873972c947c114c5e10a801d608ea2`, branch `fix/media-pipeline-acceptance`. Review: [targeted review of 1A.2.2](reviews/phase1a2.2-targeted-review-2026-12-14.md), which accepted R01, R02, R03 and R05 and left R04 open. Only development scripts, their Compose configuration, tests and documentation changed; no file of the gateway core did.

The fixes were written and checked by one agent; they are not independently reviewed.

## Results

| Finding | On the base | After |
| --- | --- | --- |
| R04-A empty network of another checkout | Removed, both hand-labelled and created by real Compose | Left in place and reported |
| R04-B `down` with a `--rm` sender | `docker rm` failed, the network stayed | Removes containers and network; repeatable |

Evidence: the review's `ownership.py`, with only the image name replaced, [before](evidence/phase1a2.3/before-ownership.log) and [after](evidence/phase1a2.3/after-ownership.log). In the "after" run its `own` and `auto-remove` networks are kept on purpose, because the script creates them without an ownership label; with that label added to those two, [both are removed](evidence/phase1a2.3/after-ownership-labelled.log).

## R04-A

`dev/compose.yaml` labels its network `io.kliper.dev.checkout` with the checkout's `dev` directory, exported by `kliper-dev.sh`. `down` removes only a network with exactly that value, and checks label, name and attachments again right before removing it. Project name, network name and the absence of containers prove nothing. `up` and `send` run `local_docker.py check-network` first, so Compose never reuses or recreates a network without the identity. Nothing is adopted automatically; [manual migration](local-media-pipeline.md#networks-created-before-the-ownership-label).

## R04-B

Every mutation is one Docker call per verified ID. A failed call counts as success only if the object no longer exists; for a `--rm` container, or a removal already in progress, the script first waits up to 30 s. Anything else ends with the daemon's message. A daemon failure while inspecting is not read as "already gone".

## Tests

| Required case | Simulated daemon (`dev/`) | Real engine (`gateway/tests/test_safe_stop.py`) |
| --- | --- | --- |
| Empty network of another checkout stays | yes | yes, created by Compose from a copy elsewhere |
| Own empty network is removed | yes | yes |
| Network without identity stays | yes | yes |
| Foreign container attached | yes | yes |
| `down` with an active `--rm` sender | yes | yes, `compose run --rm` |
| Sender disappears between inspect and rm | yes | yes |
| Repeated `down` | yes | yes |
| `stop` keeps standard containers | yes | yes |
| Real Docker error stays visible | yes | yes, "active endpoints" |

Local, 14.12.2026, Zorin, Docker Engine 29.1.3, Compose 2.40.3: `dev` tests 42/42, `test_safe_stop` 9/9. The streaming tests were not rerun locally because no gateway source changed; CI runs all of them. The opt-in was enabled for `test_safe_stop` only and revoked afterwards. No test is retried.

## The running development stack

Not restarted or changed. A read-only check proves both containers as this checkout's, and its network as having no identity (it predates the label). So `down` will remove the containers and keep that network, and `up` and `send` now refuse until it is migrated as above.

## Remaining limits

- Between the last check and `network rm` a container can attach; the daemon then refuses the removal and the error is shown. Containers created during a `down` are not touched.
- A checkout recreated at the same path has the same identity. Labels prevent mistakes; they do not protect against someone who controls the daemon.
- WSL with Docker Desktop is not verified.
- The review's conditions for the ten-channel test (file budget, reserve, stop criteria) and its server blockers are unchanged. Phase 1A.3 is not started and nothing is merged.
