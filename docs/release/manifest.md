# Release manifest (RE-1.1)

`release/manifest.py` records, for one commit, which files would ship, with which pinned inputs,
and what blocks shipping. It needs Python 3.12, `git` and exactly `packaging` 25.0 (the parser
pip 25.3 vendors), installed with its hash:

```bash
python3 -m venv venv && venv/bin/pip install --require-hashes -r release/requirements.lock
```

A missing or different `packaging` is exit 2 whenever lock files have to be read (`generate`,
`verify`). The system `python3-packaging` of Ubuntu 24.04 is another release and is refused. The
tool does not package, sign or approve anything, and it starts no service. Only `inventory` and
`verify` of an inventory build images.

## Declared and installed

Two documents, never mixed:

| File | Says | Source |
|---|---|---|
| `manifest.json`, `dependencies` | what the sources **ask for** | Git objects of the commit |
| `installed.json` | which apk packages the built images **hold**, direct and transitive | the images built from that commit |

The apk entries of `manifest.json` are not a list of what is installed: no transitive
dependencies, nothing from the base image, and only what the Dockerfile subset below can read. A
commit with apk dependencies carries the warning `declared_apk_only`.

## Commands

```bash
python3 -I release/manifest.py generate <40-hex-commit> --output DIR [--artifacts DIR] [--strict] [--repo DIR]
python3 -I release/manifest.py validate DIR/manifest.json
python3 -I release/manifest.py inventory <40-hex-commit> --output DIR [--artifacts DIR] [--strict] [--repo DIR]
python3 -I release/manifest.py verify DIR/manifest.json [--artifacts DIR] [--repo DIR] [--no-rebuild | --source-only]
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
| 5 | `generate` or `inventory` with `--strict`: written, but the commit has blockers. `verify`: the commit has product images and `installed.json` is absent |
| 70 | unexpected fault of the tool |

A check runs only when its preconditions hold; no field of an invalid document is ever used.
`verify` has four stages and the first failing one decides:

1. **2** – the manifest and its `.sha256` can be read, given artifacts can be listed and hashed,
   `--repo` is a repository.
2. **3** – `validate`.
3. **2** – artifacts were declared but `--artifacts` is missing; the commit or a source cannot be read.
4. **4** – checksum file, generator identity, source part or artifacts differ (all are listed).

After these four, `verify` of a commit that holds a listed Dockerfile checks the installed
inventory (next section). `--source-only` skips it and says so on stderr; such a run proves nothing
about installed packages.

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

## Installed inventory

`inventory` writes, in one output directory: `manifest.json` (as `generate` does),
`images/<name>.<stage>.oci.tar` for every stage, and `installed.json` with its `.sha256`. It needs
Docker with buildx and network access to the base image and the Alpine repositories.

**Build.** The context is taken from the Git objects of the commit, never from the working tree.
The builder is a container running exactly the BuildKit of `components.json` (`buildkit`), with
`SOURCE_DATE_EPOCH` set to the commit time, rewritten layer timestamps, no cache, no attestations,
and `GATEWAY_SOURCE_SHA` set to the commit. Stages are those BuildKit itself reports; they must be
exactly the ones `built_images` lists. `released` is true only for the final stage; the build stage
is recorded because its compiler and headers determine the binary.

**Reading.** Each OCI archive is unpacked in memory, every blob against its digest; nothing in an
image is run. Recorded per image: manifest `digest`, `content_digest` (every path, type, mode,
owner, content and the image configuration, without timestamps), each package of
`lib/apk/db/installed` (name, version, architecture, origin, license, apk checksum, `requested`
if `/etc/apk/world` names it), the repositories, files outside packages and changed package files.

**Refused (exit 2, nothing written):** a file or link that neither a package nor `built_images`
accounts for; a package file that is missing or does not match the database checksum, except the
three account files; anything a source build does not allow (below); a missing or malformed database; a declared apk package (or pinned version)
absent from the stage that declares it (the stage is found by its
name); a final image whose source label is not the commit; other
stages than listed; a failed build. A symlink of no package is accepted only when it points to a
packaged file (busybox applets).

**Binding.** `installed.json` holds the commit, the tree, the SHA-256 of `manifest.json`, the
BuildKit reference, the image digests and the SHA-256 of `manifest.py`, `inventory.py` and
`components.json`.

**`verify`** reads the archives again, derives the whole document from them and requires exactly
the same bytes (else 4). It then **builds the images again** and requires the same packages, files
and `content_digest` (else 4, `rebuild_differs`). This is the only proof that the archives come
from the commit. A digest that differs with identical content is reported, not rejected.
`--no-rebuild` needs no Docker and proves only that the files agree with each other; anyone who
can write the directory can forge all of them.

**Limits.**

- The build runs the `RUN` steps of the commit in a privileged BuildKit container. Run it only for
  commits you would build anyway, on a release or CI machine, never on the shared server.
- The apk database of the image is trusted as its record. A build step that deliberately rewrites
  it, or compiles software into an allowed path, is not detected; the inventory lists apk
  packages, not statically linked or copied code.
- Not hermetic: transitive packages come from the Alpine repository at build time. When the
  repository changes them, a rebuild of the same commit differs and `verify` returns 4; when a
  pinned version is withdrawn, the build fails. Keep the archives of a release.
- `adduser` writes the current day into `/etc/shadow`. That field is left out of the comparisons,
  so builds on different days have different digests and the same content. The same holds for
  the time of each run in `/var/log/apk.log`.
- Only `linux/amd64`. Only the images of `built_images`; another product file named like a
  Dockerfile or Containerfile blocks (`unlisted_image_build`). Images defined otherwise are not
  detected.
- Nothing is signed: `installed.json` is evidence of consistency, not of authorship.

The builder `kliper-release-<digest prefix>` stays for later runs; remove it with
`docker buildx rm <name>`.

## Source builds

A library compiled from pinned upstream source is accepted only as listed in `source_builds` of
`components.json`, one entry per library; today that is libsrt for the gateway. A commit uses the
entry when it holds its pin file. There is no general way to run a script or to install a file that
no package owns.

**`generate`** requires all of the following (else 2, `source_build:<name>:<reason>`):

- the pin file holds only comments and literal `NAME=value` lines, and its values are exactly the
  `accepted` ones: version, repository, commit, tree and file-manifest SHA-256;
- the build script has the accepted SHA-256;
- the directory the stage copies holds only the pin file and the script;
- the whole build stage (every instruction from its `FROM`, comments aside) has the accepted
  SHA-256, and calls the script once.

Only that call is left out of the apk reader; the rest of the stage is read as usual. The manifest
declares the library under ecosystem `source` with the three hashes.

**`inventory` and `verify`** check the images (else 2):

- in the source stage, a file of no package is a copied context file (equal to its Git blob), a
  build output below `opt/libsrt/`, or one of exactly the listed runtime files, equal to its output;
- in later stages every such file is byte-identical to the one the source stage produced, at the
  place `copies` names, and nothing is missing;
- the released library is the file the build record names, with that SHA-256; the record repeats
  version, commit, tree and manifest hash; the version label agrees;
- no stage holds the distribution packages `libsrt` or `libsrt-dev`.

`installed.json` records the library and its SHA-256 under `source_builds` of the released image.

**Limits.** That the checkout had the pinned commit, tree and files is checked by the pinned script
during the build; the tool does not fetch upstream itself. The build needs network access to the
upstream repository, so it is not an offline build. A new libsrt version, script or stage needs a
reviewed change of `components.json`.

## Sources and completeness

- **Files.** Every path of the commit belongs to exactly one component of `components.json`.
  Unmatched paths are listed in `_unclassified` and block; overlapping rules are exit 2.
  Symlinks, submodules and unprintable paths are exit 2.
- **Dependencies.** Only the listed sources. A listed source that is absent, or an unlisted
  `requirements*.lock` / `package-lock.json`, blocks. A source that exists but cannot be read
  exactly is exit 2.
  - pip lock, a strict subset of what pip reads. One logical line is
    `name[extra,…]==version`, at least one `--hash=sha256:<64 lowercase hex>`, at most one
    environment marker before or after the hashes, optional comment. Outside comments a line is
    ASCII. `packaging` 25.0 judges names, extras, versions and markers; the tool adds: exactly one
    `==` specifier without wildcard, no backslash or word starting with `-` inside a marker, a
    space before the first hash. Lines are joined as pip joins them: a comment line never
    continues. Also refused: control characters other than LF and TAB, U+2028, U+2029, a
    non-UTF-8 coding declaration, an inline comment before a trailing backslash. The supported
    pip is 25.3; 24.0 is tested too, and neither may be given more than it reads itself. pip
    honours only a marker **before** the hashes (the `pip-compile` layout); one after them is
    accepted because the approved contract allows it.
  - npm: lockfile version 3; `integrity`, when present, must be a well formed SRI value.
  - apk: the gateway Dockerfile, under the rules of the next section. Recorded are literal
    `name` or `name=version` words; `stage-line-N` counts logical lines. A version pin without a
    content hash is a warning.
- **Images.** `FROM` lines, YAML `image:` and `repo:<digit…>` tokens of known repositories outside
  `docs/`. References assembled in code are not detected.
- **Attestations.** The attested value must name a commit object. `stale` means one of the seven
  gateway build inputs differs; approval (`decision` `GO` and a sign-off) is reported separately.
  `GO` as the approving value is an assumption to be confirmed by the artifact owner.
- **Migrations.** Exactly the direct `control_plane/migrations/*.sql`, as
  `control_plane.database.migration_files()` reads them.

## Supported Dockerfile subset

This is the reader of the **declared** list only. It refuses what it cannot read, but it is not a
proof of completeness: a line ending in two backslashes, among others, is read differently by
BuildKit, and a hook can install more. What is installed is answered by `installed.json` alone.
Within the subset the list counts every branch of `if`, `case`, `&&` and `||`, taken or not.

**Lines** are joined as BuildKit joins them: comment lines and empty lines disappear, also inside
a continuation; `\` may be followed by blanks. No `# syntax=` directive, no other `# escape=`, no
control characters.

**Instructions:** `ADD ARG CMD COPY ENTRYPOINT ENV EXPOSE FROM HEALTHCHECK LABEL MAINTAINER
ONBUILD RUN STOPSIGNAL USER VOLUME WORKDIR`. No `SHELL`, no heredoc.

**Every `RUN`** (whether or not it mentions apk) is ASCII, shell form, with no option except
`--network`, and consists of:

- simple commands joined by `;`, `&&`, `||`; `if … then … [elif] [else] fi`; `case … esac`;
- leading assignments, except `PATH`, `IFS`, `ENV`, `BASH_ENV`, `SHELL`, `CDPATH`, `LD_*` or a
  value naming apk;
- a literal program: `apk`, `/sbin/apk`, or one of
  `: [ addgroup adduser cat cc cd chmod chown echo exit false ls mkdir printf rm set test true`;
- redirections `>`, `>>` to `/dev/null`, `/etc/…` or `/tmp/…`, and `>&N`;
- quotes, backslash escapes and plain `$name` or `${name}` in arguments.

Everything else is refused, among others: pipes, `&`, subshells, groups, loops, substitutions,
backquotes, here-documents, input redirection, shell comments, `export`, `env`, `xargs`, `sh`,
`eval`, `.`, scripts and other package managers.

**apk:** `add` with at least one package, or `audit cache del info list policy search update
version`. Arguments are literal; options are the known flags and `-t/--virtual`, `-X/--repository`,
`--repositories-file`, `--arch` with a value. `upgrade`, `fix`, version ranges and `apk add` after
`/etc/apk/world` was written are refused.

**Other instructions:** an `apk … add` outside `RUN`, `ENV PATH`, and `COPY`/`ADD` that could
replace a listed program are refused.

**Assumed, not checked:** the listed programs of the base image behave as their names say (a
compiler can be made to write or run other programs), the base image sets no hooks of its own,
and files copied from the build context are not inspected.

## Gaps

Blockers: `attestation_not_approved`, `missing_contract`, `missing_lock`, `stale_attestation`,
`unclassified_file`, `unlisted_image_build`, `unlisted_lock`, `unpinned_product_image`.
Warnings: `apt_closure_not_defined`, `declared_apk_only`, `hashless_dependency`, `missing_license`,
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

The tests create commits only in temporary repositories. With `KLIPER_BUILDKIT_ORACLE=1` they
also build real images (Docker and network needed); without it those tests are skipped.
