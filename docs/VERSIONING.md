# Versioning

FIXwire follows [Semantic Versioning 2.0.0](https://semver.org/). The current
release line is **pre-1.0** (`0.1.0`): the wire behavior is stable enough to
build against, but the Python API may still change in a minor release. V1.0
is the first stability promise.

The changelog is [CHANGELOG.md](../CHANGELOG.md), following
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## What counts as public

SemVer only means something if "the API" is defined. These are public:

| Surface | Examples |
|---|---|
| Python API | `fixwire.core` (`FIXSession`, `FIXMessage`, `FIXParser`, `FIXMessageFactory`, `SessionConfig`, `SequenceState`, `FIXGroup`), `fixwire.server`, `fixwire.runner`, `fixwire.transport`, `fixwire.persistence`, `fixwire.config`, `fixwire.health` |
| CLI | `fixwire check`, `fixwire serve`, `fixwire healthcheck`; flags and exit codes (`0`, `1`, `2`) |
| Configuration | Every key in [CONFIGURATION.md](CONFIGURATION.md), its default, type, and `FIXWIRE_*` name |
| Wire behavior | Which FIX 4.4 messages are accepted and emitted, and the sequence/resend semantics |
| Persistence format | The files written by `FileSequenceStore` and `FileOutbox` |
| Log contract | Event names and levels in [AUDIT_LOGGING.md](AUDIT_LOGGING.md); alerts and queries depend on them |

Anything whose name starts with `_` is internal: modules, attributes such as
`FIXSession._state`, and helpers. Changing them is not a breaking change,
though it may still be noted in the changelog.

## Version numbers

| Change | Version |
|---|---|
| Incompatible change to any public surface, or removal of a deprecated one | **MAJOR** |
| Backward-compatible feature: a new API, config key, log event, or supported Python minor | **MINOR** |
| Backward-compatible fix: bug fix, documentation, internal refactor, performance | **PATCH** |

Specific cases for a FIX engine:

- **Wire-correctness fixes** that make the engine match FIX 4.4 are normally
  **PATCH**, because peers already expect the correct behavior. If a fix
  requires the counterparty to change something too, coordinate it and ship
  it as **MINOR** with a migration note.
- **Config keys** are additive in a MINOR. Renaming or removing one is
  MAJOR, even though `extra = "forbid"` makes the old key fail loudly.
- **Persistence format** changes are **MINOR** when an old directory can still
  be read, and **MAJOR** when it cannot; the changelog then carries migration
  steps.
- **Log events** are an audit contract. Renaming one is MAJOR; adding one is
  MINOR. Removing one follows the deprecation policy below.
- **Dropping a Python version** is MAJOR, announced in the previous MINOR.
  V1.0 supports Python 3.11, 3.12, and 3.13.

## Pre-1.0

While the version is `0.x`:

- a **MINOR** bump may contain breaking changes, and the changelog says so
  under **Changed** or **Removed**;
- a **PATCH** bump is still only fixes;
- the deprecation policy is followed when practical, but it is not a promise
  until 1.0.

Treat `0.x` as "build against it, pin it, read the changelog before
upgrading."

## Deprecation contract

After 1.0:

1. **Announce** the deprecation in `CHANGELOG.md` under **Deprecated**, and in
   the docstring or documentation for the surface.
2. **Keep it working** for at least one MINOR release. Python APIs emit a
   `DeprecationWarning` where doing so is practical; config keys accept both
   names and log a warning.
3. **Remove** it no earlier than the next MAJOR, with a **Removed** entry and
   a migration note.

There is no silent removal of a public surface.

## Releases and tags

- The version lives in two places and both must match:
  `[project] version` in `pyproject.toml` and `fixwire.__version__`.
  Report it with:

  ```sh
  python -c "import fixwire; print(fixwire.__version__)"
  ```

- A release is tagged `vMAJOR.MINOR.PATCH` (for example `v1.0.0`), annotated
  and signed once release signing exists. Tags are immutable: a bad tag is
  superseded, never silently moved.
- Milestone tags (`M0`–`M6`) are a separate, development-facing scheme; see
  [MILESTONE_TAGGING.md](MILESTONE_TAGGING.md). M7 and `v1.0.0` may point at
  the same commit.
- Container tags are pinned: `1.0.0`, `1.0`, and the architecture-specific
  forms. There is no `latest` tag; releases are immutable and multi-arch.
- The changelog moves `[Unreleased]` to the new version on the release commit;
  the next development cycle opens a fresh `[Unreleased]`.

Release checklist (the short form):

1. Bump both version fields; move the changelog section; update
   `MILESTONES.md` and the milestone tag table.
2. Run the full suite on 3.11 and 3.12; `ruff`, `mypy`, and the coverage
   gate must be clean.
3. Build the wheel and sdist, the multi-arch image, the SBOM, and the
   signatures; publish them with checksums.
4. Tag the release commit, push the tag, and verify the remote has it.

## Migration notes

Before 1.0 there are no released consumers, so there are no migrations. From
1.0 onward, every MAJOR (and any MINOR with an unavoidable behavior change)
includes a **Migration** section in the changelog entry describing the old
and new forms. Configuration migrations are also noted in
[CONFIGURATION.md](CONFIGURATION.md).
