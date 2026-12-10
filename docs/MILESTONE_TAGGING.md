# Milestone Tagging — Audit & Policy

**Status:** Audit of milestone tags `M0`–`M5` (2026-11-30), resolved by the
retro-tag pass and the `M6` tag (2026-12-01). Every milestone from `M0` to `M6`
is tagged, annotated, at the merge that delivered it.
**Scope:** the roadmap in `MILESTONES.md`, the git tags `M0`–`M6`, and the
commits at which each milestone's declared test bar was actually met.

---

## 1. Summary

- **Numbering is sound.** `MILESTONES.md` defines a contiguous **M0–M7** with no
  gaps or duplicates. Tags use the same `M<n>` identifiers.
- **Status:** M0–M7 are ✅ Done; M7 is the `v1.0.0` release.
- **Tags:** `M0`–`M6` exist, all **annotated**, each pointing at the merge that
  delivered the milestone. The 2026-11-30 audit found `M0`–`M3` lightweight and
  mis-targeted and `M4`/`M5` missing; §6 records the fix and what is still
  unpushed.
- **Tag targets are consistent.** The only remaining wrinkle is historical:
  each tag message names the commit it was moved from, so the audit trail
  survives the rewrite.
- **Root cause:** the repo's own *Update Discipline* requires the closing PR to
  update `MILESTONES.md`, but the status flips for M2–M5 landed as standalone
  doc commits (`38af2f3`, `b854931`) instead. That split the "code-complete"
  commit from the "marked Done" commit, so there was no single obvious commit
  to tag. M6 repeated the pattern (`1ec03ee`, one commit after the closing merge
  `ea99e35`); §5.3 covers that case explicitly.

### Quick reference

| Milestone | Status | Tag target | Kind | Note |
|---|---|---|---|---|
| M0 | ✅ Done | `1f1b980` | closing merge | Was the initial commit `4b879b5` |
| M1 | ✅ Done | `3510571` | closing merge | Was `65e2cd5`, ten days early |
| M2 | ✅ Done | `ac9feee` | closing merge | Target was already right; tag converted to annotated |
| M3 | ✅ Done | `b638bd5` | closing merge | Was `38af2f3`, a doc-only follow-up |
| M4 | ✅ Done | `70670eb` | closing merge | Was missing |
| M5 | ✅ Done | `9193335` | closing merge | Was missing |
| M6 | ✅ Done | `ea99e35` | closing merge | Flip landed after the merge (§5.3) |
| M7 | ✅ Done | release commit | release | `v1.0.0`, annotated |

---

## 2. Numbering check

| # | Milestone (as defined in `MILESTONES.md`) | Test bar | Status |
|---|---|---|---|
| M0 | Foundations (core protocol + transport) | A | ✅ Done |
| M1 | Engine architecture (`FIXSessionRunner`, wire transport) | A | ✅ Done |
| M2 | Protocol hardening (seq verify, heartbeat, reject, gap-fill) | B | ✅ Done |
| M3 | Resilience (reconnect, persistence, audit logging) | B | ✅ Done |
| M4 | Security (WSS, TLS, no-secret-in-logs) | B | ✅ Done |
| M5 | Full resend (real replay, not just GapFill) | B | ✅ Done |
| M6 | FIX 4.4 conformance & roles (accept + initiate) | C | ✅ Done |
| M7 | V1.0 release (packaging, docs, CI, signing) | C | ✅ Done |

The sequence is contiguous and the tags match the identifiers. The only naming
drift is historical: M1 was originally described as "extract `FIXEngine`" and
was renamed to `FIXSessionRunner` during implementation; the roadmap already
reflects the new name.

---

## 3. Findings from the 2026-11-30 audit

These rows are the historical record: the state found at the audit, before the
retro-tag pass. §6 records how each was resolved.

| Milestone | Current tag → target | Ideal cutoff | Cutoff date | Why this is the threshold |
|---|---|---|---|---|
| M0 | `M0` → `4b879b5` *Create SPEC.md* | `5fa44f1` | 2026-10-08 16:21 | Last M0 code commit on `develop` before the roadmap was written; all Level A deliverables exist and pass. |
| M1 | `M1` → `65e2cd5` *Merge `chore/design-docs`* | `3510571` *Merge `refactor/m1-polish`* | 2026-10-22 16:10 | Closing-PR merge; its second parent is `3b7cd3b` *docs: mark M1 milestone complete*. Core engine merge `bc920a8` is an ancestor. |
| M2 | `M2` → `ac9feee` *Merge `fix/peer-logout-teardown`* | `ac9feee` | 2026-11-07 13:06 | Last protocol-hardening merge; Level B holds from here. |
| M3 | `M3` → `38af2f3` *docs: mark M2 and M3 complete* | `b638bd5` *Merge `feature/m3-chaos-tests`* | 2026-11-27 09:44 | The chaos suite is M3's Level B proof; last M3 deliverable merge. `38af2f3` is a doc-only child of it. |
| M4 | *(none)* | `70670eb` *Merge `feature/tls-integration`* | 2026-11-27 15:15 | Last M4 merge; contains TLS integration plus the M4 review checklists (`a842d4b`). |
| M5 | *(none)* | `9193335` *Merge `feature/m5-resend`* | 2026-11-29 17:11 | Last M5 merge; outbox replay, gap-fill, atomic sequence-safe burst. |
| M6 | *(none)* | closing merge, when done | — | Not yet reached. |
| M7 | *(none)* | release commit | — | Not yet reached; use SemVer `v1.0.0`. |

At the audit, all four existing tags were **lightweight** (`git for-each-ref`
reported `objecttype commit`), so they carried no tagger, date, or message.
Every tag is annotated from the 2026-12-01 pass onward.

*Note (2026-12-01): §5.1 was tightened to merge-only cutoffs, so M0's cutoff is
`1f1b980` — the `feature/transport-layer` merge — not the `5fa44f1` polish
commit proposed above.*

---

## 4. Per-milestone rationale

### M0 — Foundations

- **Ideal:** `5fa44f1` *refactor(transport): make WebSocketTransport.close idempotent*
  (2026-10-08 16:21:54).
- **Why:** it is the last first-parent code commit of the M0 deliverable set
  before the roadmap docs (`f6c3bed` TODO.md, `b9f92dd` MILESTONES.md). At this
  commit the message, parser, factory, session, and transport layers all exist
  with their Level A tests. The final deliverable *merge* is `1f1b980`
  (`feature/transport-layer`, 2026-10-08 16:00:45); `5fa44f1` is the polish that
  follows it.
- **Current tag:** `4b879b5` *Create SPEC.md* — the repository's first commit,
  ~18 days before the foundations existed. This looks like a baseline tag, not a
  completion tag.
- **Resolved:** the cutoff is `1f1b980`, the `feature/transport-layer` merge.
  `5fa44f1` is post-tag polish, the same way `cabc33a` falls after M1.

### M1 — Engine architecture

- **Ideal:** `3510571` *Merge branch `refactor/m1-polish` into develop*
  (2026-10-22 16:10:57).
- **Why:** this is the closing-PR merge. Its second parent, `3b7cd3b`, is
  *docs: mark M1 milestone complete*, so the code and the status flip land
  together — exactly what the Update Discipline asks for. The core engine merge
  `bc920a8` (`feature/engine-architecture`, 2026-10-16) is an ancestor.
- **Current tag:** `65e2cd5` *Merge branch `chore/design-docs`* (2026-10-12),
  which predates the engine merge by four days and the completion by ten.
- **Note:** `cabc33a` (`fix/reset-seq-num`, 2026-10-23) comes right after M1 and
  is sequence-reset work; it belongs to the M2/M3 boundary, not M1.

### M2 — Protocol hardening

- **Ideal:** `ac9feee` *Merge branch `fix/peer-logout-teardown`* (2026-11-07
  13:06:30).
- **Why:** it is the last of the M2 hardening merges — incoming sequence
  verification (`fb52165`), heartbeat (`61d70c9`), teardown drain (`a23c5dc`),
  outbound heartbeat (`40a801a`), peer-logout teardown (`ac9feee`). Level B
  holds at this commit.
- **Current tag:** `ac9feee` — correct.
- **Deviation:** the ✅ Done flip happened later in `38af2f3`, bundled with M3's
  status update, instead of inside M2's closing PR.

### M3 — Resilience

- **Ideal:** `b638bd5` *Merge branch `feature/m3-chaos-tests`* (2026-11-27
  09:44:47).
- **Why:** the chaos suite is the Level B proof the milestone declares, and this
  is the last M3 deliverable merge.
- **Current tag:** `38af2f3` *docs(milestones): mark M2 and M3 complete*
  (09:50:33) — a single-parent, doc-only commit on top of `b638bd5`. The tag is
  not wrong in *content*, but it is not a code cutoff, which breaks the rule
  used for M2.

### M4 — Security

- **Ideal:** `70670eb` *Merge branch `feature/tls-integration` into develop*
  (2026-11-27 15:15:02).
- **Why:** last M4 merge. Its second parent, `a842d4b`, adds
  `docs/M4_REVIEW_CHECKLISTS.md` and updates the milestone notes. WSS and mTLS
  round-trips pass in `tests/integration/test_tls.py`.
- **Current tag:** none.
- **Deviation:** the ✅ Done flip is in `b854931` (2026-11-29), a standalone doc
  commit.

### M5 — Full resend

- **Ideal:** `9193335` *Merge branch `feature/m5-resend` into develop*
  (2026-11-29 17:11:05).
- **Why:** last M5 merge. Its second parent, `b3e6e5e`, updates the milestone
  notes. The replay semantics (original `MsgSeqNum`, `PossDupFlag=Y`,
  `OrigSendingTime`, gap-fill over admin/pruned/corrupt entries, atomic burst)
  are in place.
- **Current tag:** none.
- **Deviation:** the ✅ Done flip is in `b854931`, 14 minutes after the merge.

### M6 — FIX 4.4 conformance & roles

- **Ideal:** `ea99e35` *Merge branch `feature/app-schema-boundary`* (2026-12-01).
- **Why:** the last M6 merge. `docs/FIX44_CONFORMANCE.md` reads **56 covered, 0
  partial, 0 missing**, enforced by `tests/unit/test_conformance_matrix.py`,
  which fails on any citation that does not resolve to a callable test.
- **Deviation:** the flip to ✅ landed in `1ec03ee`, one commit *after* the
  merge — the §5.3 "closing PR forgot the status flip" case. The tag points at
  the merge, and the deviation is recorded in the tag message.

### M7 — V1.0 release

- **Status:** [ ] Todo; no tag expected yet.
- **Cutoff when done:** the release commit. Tag with SemVer **`v1.0.0`**
  (annotated). An additional `M7` tag at the same commit is optional; if used,
  it must point at the same commit as `v1.0.0`.

---

## 5. The cutoff rule (apply from M6 onward)

### 5.1 Definition

> **A milestone's cutoff commit is the merge commit on `develop` of the PR that
> delivered the milestone's last deliverable (the "closing PR").**

Merge-only, with no exceptions: a polish commit that lands after the merge does
not move the tag (M0), and a milestone with several PRs is tagged at the last
one. Preferring a merge is what keeps the rule well defined once branches are
involved — M3's `9711a6f` is a code commit that never appears on `develop`'s
first-parent line, so "the last code commit" has no unambiguous meaning.

The closing PR must, in the same PR:

1. contain the milestone's final deliverable(s);
2. prove the declared test bar (Level A/B/C) with a green suite;
3. update `MILESTONES.md` — status → ✅ Done, notes, and any deferrals — per the
   existing *Update Discipline*.

Tagging the merge commit of that PR is what makes the rule unambiguous: the
code, the tests, and the "Done" marker are all in one reviewable unit.

### 5.2 Decision procedure

1. **Find the closing PR.** It is the PR whose description closes `M<n>` and
   whose diff flips the `MILESTONES.md` row to ✅ Done.
2. **Confirm the bar.** Run the suite at the merge commit (or confirm CI is
   green there). Do not tag a commit that only *claims* the bar in prose.
3. **Confirm it is on `develop`:**
   `git merge-base --is-ancestor <merge> develop`.
4. **Tag the merge commit** — not a branch commit before the merge, not a
   doc-only follow-up after it.
5. **Create an annotated tag** (see 5.4).
6. **Push the tag** and verify (see 5.5).

### 5.3 Fallbacks and edge cases

| Situation | Rule |
|---|---|
| The status flip landed in a separate PR/commit (historical deviation) | Retro-tag the merge commit of the **last PR that delivered a milestone deliverable** — the code-complete merge. Record the deviation in the tag message. |
| No PR/merge exists at all | Use the **last first-parent code commit on `develop`** that belongs to the milestone, before its docs. M0 is *not* such a case: `1f1b980` is its merge. |
| A hotfix lands after the tag | Do **not** move a published tag. If the bar was genuinely unmet, document it and cut a patch tag (`M<n>.1`) at the fix; otherwise the fix belongs to the next milestone. |
| The closing PR forgot the status flip | Treat it as a process bug: fix `MILESTONES.md` in a follow-up PR, and tag the original closing merge (not the doc commit). Record the deviation in the tag message — M6 is the worked example (`ea99e35` tagged, flip in `1ec03ee`). |

**Never tag:** an initial/baseline commit, a pre-merge feature-branch commit, a
doc-only commit, or a commit that does not satisfy the declared bar.

### 5.4 Tag convention

- **Format:** `M<n>` for milestones (`M6`), **`v<semver>`** for releases
  (`v1.0.0`). M7 may carry both at the same commit.
- **Annotated, not lightweight:** `git tag -a`. The message is the audit trail.
- **Message template:**

  ```text
  M<n> — <milestone name>

  Test bar: <A|B|C>
  Cutoff: merge <sha> (<branch>)
  Bar proven by: <key tests / docs>
  Status: MILESTONES.md row M<n> = Done
  ```

- **Example:**

  ```sh
  git tag -a M4 70670eb -m "M4 — Security (WSS, TLS, no-secret-in-logs)

  Test bar: B
  Cutoff: merge 70670eb (feature/tls-integration)
  Bar proven by: tests/integration/test_tls.py, docs/M4_REVIEW_CHECKLISTS.md
  Status: MILESTONES.md row M4 = Done"
  ```

- **Signing:** once release signing exists (M7), sign tags (`git tag -s`).
  Milestone tags may stay unsigned until then, but stay annotated.

### 5.5 Push and verify

```sh
git push origin M4
git merge-base --is-ancestor M4 develop && echo "on develop"
git describe --tags --abbrev=0
git tag --contains <cutoff-sha>
```

Tags must be pushed in the same session they are created; a tag that exists
only locally is not "reached" for anyone else. `git ls-remote --tags origin`
is the check that the remote actually has it.

### 5.6 Immutability

Once a tag is pushed, treat it as immutable. If an audit finds a wrong target,
either:

- **retro-correct it** (delete + recreate + force-push) and announce it — acceptable
  for this single-developer repo while the tags are pre-1.0; or
- **supersede it** with a new annotated tag that points at the right commit and
  references the old one in its message.

Do not silently move a tag that downstream users may have fetched.

---

## 6. Actions taken and remaining

### Done — 2026-12-01

Every tag is annotated, targets the closing merge, and names in its message the
commit it was moved from.

| Tag | Target | Change |
|---|---|---|
| `M0` | `1f1b980` | moved from `4b879b5` (the root commit) |
| `M1` | `3510571` | moved from `65e2cd5` |
| `M2` | `ac9feee` | target unchanged; lightweight → annotated |
| `M3` | `b638bd5` | moved from `38af2f3` |
| `M4` | `70670eb` | created |
| `M5` | `9193335` | created |
| `M6` | `ea99e35` | created; flip landed after the merge |

### Remaining — push

`origin` still has `M0`–`M3` at their old targets (verified with
`git ls-remote --tags origin` on 2026-12-01), so `M0`, `M1`, and `M3` need a
force update, and their annotated refs replace lightweight ones:

```sh
git push --force origin M0 M1 M2 M3
git push origin M4 M5 M6
```

Anyone who already cloned needs `git fetch --tags --force`. Verify with:

```sh
git ls-remote --tags origin
git describe --tags --abbrev=0
```

### Going forward

1. **Close milestones in one PR.** The closing PR contains the final
   deliverable, the green bar, and the `MILESTONES.md` flip. M6 shows the cost
   of skipping the flip: the tag had to record a deviation.
2. **Tag the closing merge** using the procedure in §5 — annotated, and pushed
   in the same session.
3. **Add the tag to the milestone notes** in the same PR (e.g. "Tagged `M6`"),
   so the roadmap and the tag never drift.
4. **M7:** tag `v1.0.0` at the release commit — annotated, signed once release
   signing exists. An `M7` tag at the same commit is optional.

---

## 7. Appendix — evidence

Commands used to produce this audit:

```sh
# Tags, their targets, and type
git for-each-ref refs/tags \
  --format='%(refname:short) %(objecttype) %(objectname:short) %(*objectname:short) %(subject)'

# What is on the remote
git ls-remote --tags origin

# Where each status flipped
git log --oneline --all -- MILESTONES.md
git show 3b7cd3b -- MILESTONES.md   # M1 -> Done
git show 38af2f3 -- MILESTONES.md   # M2, M3 -> Done
git show b854931 -- MILESTONES.md   # M4, M5 -> Done; M6 -> In progress

# Closing merges and their second parents
git log -1 --format='%p' 3510571    # bc920a8 3b7cd3b
git log -1 --format='%p' 70670eb    # f54c95d a842d4b
git log -1 --format='%p' 9193335    # 70670eb b3e6e5e
git log -1 --format='%p' b638bd5    # 06f8210 9711a6f

# M0 boundary
git log --first-parent --oneline 1f1b980..b9f92dd
```

Observed facts at the 2026-11-30 audit (a `git ls-remote --tags origin` on
2026-12-01 confirmed the remote still matched them):

- Local and remote tags were exactly `M0`, `M1`, `M2`, `M3`; all lightweight.
- `M0` → `4b879b5` (2026-09-20), `M1` → `65e2cd5` (2026-10-12),
  `M2` → `ac9feee` (2026-11-07), `M3` → `38af2f3` (2026-11-27).
- `38af2f3` and `b854931` are single-parent doc commits on `develop`, i.e. the
  status flips were not part of the closing PRs for M2–M5.
- `3b7cd3b` is the second parent of `3510571`, so M1's flip *was* part of its
  closing PR — the one historical milestone that followed the discipline.
