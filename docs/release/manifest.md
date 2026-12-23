# Release manifest (RE-1.1)

`release/manifest.py` records, for one commit, which files would ship, with which pinned inputs,
and what blocks shipping. It needs Python 3.12 and `git`. It does not build, package, sign or
approve anything, and it starts no service.

## Commands

```bash
python3 -I release/manifest.py generate <40-hex-commit> --output DIR [--artifacts DIR] [--strict] [--repo DIR]
python3 -I release/manifest.py validate DIR/manifest.json
python3 -I release/manifest.py verify DIR/manifest.json [--artifacts DIR] [--repo DIR]
```

`generate` writes `manifest.json` and `manifest.json.sha256`. `--repo` defaults to the checkout
that holds the tool. `verify` proves agreement with the commit and the artifact files, **not
authenticity**: nothing is signed yet, and every artifact is recorded as `unattested`.

## Exit codes

| Code | Meaning |
|---|---|
| 0 | success |
| 2 | the call or an input is unusable: arguments, unreadable file, missing or wrong Git object, unreadable source, broken rules or schema, unusable output or artifacts |
| 3 | the manifest document is invalid (parser, schema or semantic rule) |
| 4 | a valid manifest that does not match the facts |
| 5 | only `generate --strict`: written successfully, but the commit has blockers |
| 70 | unexpected fault of the tool |

A check runs only when its preconditions hold; no field of an invalid document is ever used.
`verify` has four stages and the first failing one decides:

1. **2** – the manifest and its `.sha256` can be read, given artifacts can be listed and hashed,
   `--repo` is a repository.
2. **3** – `validate`.
3. **2** – artifacts were declared but `--artifacts` is missing; the commit or a source cannot be read.
4. **4** – checksum file, generator identity, source part or artifacts differ (all are listed).

An artifacts directory that is empty is exit 2, also when the only declared file was removed. A
non-empty directory with a missing, added or changed file is exit 4.

## Determinism

The manifest is a function of the target commit, the three generator files (`manifest.py`,
`components.json`, `schema/manifest-v1.schema.json`; their SHA-256 are recorded) and the given
artifacts. Only Git objects are read, with replace refs, user configuration and `GIT_*` variables
ignored. There is no time, host, user or absolute path in it. The serialization is
`json.dumps(ensure_ascii=False, sort_keys=True, indent=2)` plus one LF, and `validate` requires
exactly those bytes. `product.version` exists only if the target commit holds `release/VERSION`
(`X.Y.Z` or `X.Y.Z-rc.N`).

## Sources and completeness

- **Files.** Every path of the commit belongs to exactly one component of `components.json`.
  Unmatched paths are listed in `_unclassified` and block; overlapping rules are exit 2.
  Symlinks, submodules and unprintable paths are exit 2.
- **Dependencies.** Only the listed sources. A listed source that is absent, or an unlisted
  `requirements*.lock` / `package-lock.json`, blocks. A source that exists but cannot be read
  exactly is exit 2.
  - pip lock, a strict subset of what pip reads: `name[extra,…]==version`, at least one
    `--hash=sha256:<64 hex>`, at most one complete PEP 508 marker before or after the hashes,
    optional comment. Names and extras follow PEP 508, versions PEP 440 (no wildcard). Lines
    are joined as pip joins them: a comment line never continues onto the next one. Refused
    (exit 2): control characters other than LF and TAB, U+2028 and U+2029, a non-UTF-8 coding
    declaration, an inline comment before a trailing backslash, a backslash or a word starting
    with `-` inside a marker, no space before the first hash. pip honours only a marker
    **before** the hashes (the `pip-compile` layout); one after them is accepted because the
    approved contract allows it, so prefer the first layout.
    `packaging` is not used by the tool: it is not in the standard library and what it accepts
    depends on its release. The tests compare the grammar with `packaging` and with pip 24.0
    and 25.3, the supported releases.
  - npm: lockfile version 3; `integrity`, when present, must be a well formed SRI value.
  - apk: `apk add` in shell-form `RUN` of the gateway Dockerfile. Lines are joined as BuildKit
    joins them (comment and empty lines vanish inside a continuation). Recorded are literal
    `name` or `name=version` words; `stage-line-N` counts logical lines. A version pin without a
    content hash is a warning. Refused (exit 2), because the list could be incomplete or wrong:
    variables, substitutions, backquotes, shell comments, `apk` inside a quoted word or run
    through another program, exec form, installs in heredocs or `CMD`/`ENTRYPOINT`, version
    ranges, unknown options, subcommands that may install (`upgrade`, `fix`, …), another escape
    character. **Not covered:** installs made by scripts the Dockerfile calls, a program name taken
    from a variable defined in another instruction, and other package managers.
- **Images.** `FROM` lines, YAML `image:` and `repo:<digit…>` tokens of known repositories outside
  `docs/`. References assembled in code are not detected.
- **Attestations.** The attested value must name a commit object. `stale` means one of the seven
  gateway build inputs differs; approval (`decision` `GO` and a sign-off) is reported separately.
  `GO` as the approving value is an assumption to be confirmed by the artifact owner.
- **Migrations.** Exactly the direct `control_plane/migrations/*.sql`, as
  `control_plane.database.migration_files()` reads them.

## Gaps

Blockers: `attestation_not_approved`, `missing_contract`, `missing_lock`, `stale_attestation`,
`unclassified_file`, `unlisted_lock`, `unpinned_product_image`.
Warnings: `apt_closure_not_defined`, `hashless_dependency`, `missing_license`,
`undeclared_module_dependencies`, `unpinned_nonproduct_image`, `unversioned_sqlite`.
Warnings do not block the inventory; each must be resolved or accepted in writing before a release.

## Atomic output

Each file is written to a temporary file, synced, renamed and the directory synced, so a file is
never partial. Two renames are not one transaction: an interruption or a failed second write can
leave a new `manifest.json` beside an old checksum. `verify` rejects such a pair; run `generate`
again. A killed process may leave a hidden `.*.tmp` file in the output directory.

## Changing the repository

A new top-level directory or a new file outside the listed prefixes needs a rule in
`release/components.json`; otherwise the report shows `unclassified_file`. A new lock file needs a
`dependency_sources` entry. CI reports blockers without failing the job until the release
candidate phase; it fails on test, determinism and tool faults.

## Tests

```bash
python3 -m venv /tmp/release-venv && /tmp/release-venv/bin/pip install --require-hashes -r release/requirements-test.lock
/tmp/release-venv/bin/python -m unittest discover -s release/tests -t . -v
```

The tests create commits only in temporary repositories.
