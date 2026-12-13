# Candidate image publication procedure — not executed

The existing CI workflow builds and tests only. It does not log in to GHCR, request package-write permission, or publish an image. After a separate owner approval and permissions review, a candidate workflow can:

1. Check out an immutable commit SHA and run the full gateway test suite, measured broadcast regression, sanitizer tests, and an independent review gate.
2. Build `gateway/Dockerfile` for `linux/amd64` with `GATEWAY_SOURCE_SHA=<40-hex commit>` and an OCI source label. The build context and base image digest are fixed by the reviewed commit.
3. Push a **private** candidate tag to `ghcr.io/hitman2002/kliper-media-engine/gateway` only after approval; capture the resulting registry manifest SHA-256 digest and verify it with a read-only registry inspection.
4. Record two lines in root-owned `/srv/kliper-engine-gateway-pilot/approved-image.txt`: `ghcr.io/hitman2002/kliper-media-engine/gateway@sha256:<64-hex>` and the source commit SHA. The wrapper compares both with the locally present image's RepoDigest and labels.
5. In a separately authorized pilot, pull only that approved digest to the shared server, verify the local RepoDigest, then use `kliper-pilot-ctl.sh up`. No build, implicit pull, mutable tag, public UDP bind or staging Compose action is part of that step.

The pilot wrapper is a guard against operator mistakes under root, not a security boundary. No candidate tag or image has been published by Phase 1A.1.2.
