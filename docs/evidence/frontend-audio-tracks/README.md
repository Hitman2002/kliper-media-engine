# Frontend audio tracks: evidence (PR #46, head d6c26b6)

- `e2e-full-three-browsers.txt`: complete Playwright output, Chromium + Firefox + WebKit, pinned image v1.66.0-noble: 99 passed, 8 skipped, 1 failed (23.2 min). Kept unchanged.
- Vitest: 506/506 (17 files).

## Open finding F-1 (WebKit timeout), not mitigated

`[webkit] e2e/resume.spec.ts:57 Live: playback continues after a fatal network event during a ticket renewal` timed out at 180 s waiting for `getByRole('link', {name:'Otvori'}).first().click()` ("waiting for element to be visible, enabled and stable"), before any player was opened.

Facts: same test passes alone on the baseline (origin/feature/local-media-pipeline, 41.6 s) and alone with PR #46 (41.3 s); whole `resume.spec.ts` in WebKit passes 4/4 with PR #46. The failure appeared once, in a full run late in the suite (test 104). Cause not established; no criterion, timeout or retry was changed. Related known risk: WebKit stall in `docs/admin-frontend.md`.

Status: OPEN. Needed before acceptance: repeat the full WebKit run (baseline and candidate) to see whether it recurs and whether it is load- or change-related.
