# Writing a YA-WAMF release

Release notes should help someone answer three questions quickly:

1. What will I notice at my feeder?
2. Is the update safer or easier for me?
3. Do I need to do anything before or after updating?

They are not a dump of commits. `CHANGELOG.md` remains the complete technical
record; the GitHub Release is the clear, human introduction to it.

## Start with evidence

Write from the versioned changelog and the checks completed for the exact tag.
Every claim must describe behaviour that is present in the released image. Do not
turn roadmap work, an open pull request, or an unverified host test into a release
promise.

Before writing, collect:

- the previous and new tags;
- the matching `CHANGELOG.md` section, after the fragments are folded (below);
- the green tag build, test, migration checks, all four x86 image builds, per-image
  startup checks, shared-volume flavor-switch gate, and final tag promotion;
- any migration, configuration, downtime, hardware, model, or compatibility action;
- any privacy, retention, or public-access boundary affected by the release;
- issue authors and people who supplied recordings, diagnostics, reproduction or retests,
  including contributors to relevant issues that remain open.

## Fold the changelog

Between releases each pull request adds one fragment under
[`changelog.d/`](../../changelog.d/README.md) instead of editing `## [Unreleased]`.
On the release branch, after bumping `VERSION`, fold them from the repository root:

```bash
python backend/scripts/assemble_changelog.py --preview                  # read the entries first
python backend/scripts/assemble_changelog.py --release "$(cat VERSION)" --date YYYY-MM-DD
```

The release writes `## [<version>] - <date>` under an empty `## [Unreleased]`. It lists
the fragments in file-name order, then any entries already written directly under
Unreleased, and deletes the folded fragments. It changes nothing if a fragment is
malformed or duplicated, if `VERSION` differs, or if the version heading already
exists. Tidy wording or grouping in `CHANGELOG.md` afterwards if needed; the result
is the record the release notes are written from. Commit the changelog and the
deleted fragments together.

## Write for the update decision

Start from [the release-notes template](../../.github/RELEASE_NOTES_TEMPLATE.md).
Delete its comments and any section that has nothing useful to say.

Choose three to six changes a person will actually notice. Lead with the outcome:

> **Cleaner species names as detections arrive.** YA-WAMF now normalises model
> labels before they reach your history, so taxonomy-style paths no longer appear
> in detection cards or notifications.

Avoid leading with the implementation:

> Refactored taxonomy normalisation in the classifier pipeline.

The implementation belongs in the changelog. Release notes should still be
specific: "faster classification" is not useful unless they say where it is
faster, on which hardware, and whether accuracy or power use changes.

## Voice and structure

- Use a warm, calm tone. Write to `you`, not to “users”.
- Prefer short sentences and one idea per bullet.
- Use exact UI labels and familiar feeder, camera, and species language.
- Put the benefit in bold at the start of each bullet.
- Explain model, hardware, privacy, and retention limits honestly.
- Put required action under **Before you update**, where it cannot be missed.
- Say **No special steps** when a normal image update is genuinely sufficient.
- Avoid hype such as “massive”, “game-changing”, and “best ever”.
- Avoid “we”; name YA-WAMF or speak directly to `you`.

## Acknowledge issue contributors

Include a **Thanks** section with linked handles and a short, concrete description of the help.
Read the issue discussion before assigning credit; a maintainer-created follow-up can originate
from someone else's report. Include relevant open-issue contributors even when their original
fault still needs investigation, and state that limitation alongside any fix claim. Update
[`CONTRIBUTORS.md`](../../CONTRIBUTORS.md) in the same release preparation. Preserve existing credits.

Use the [v2.22.0 notes](../releases/v2.22.0.md) as an example. Keep future drafts explicitly
unpublished until their version, scope and tag evidence are known, and use exact tag links.

## Build inputs

Workflow Actions use immutable commit references with version comments so dependency automation
can propose reviewed updates. Run `python backend/scripts/check_action_pins.py` and
`python -m pytest backend/tests/pure/test_action_pins.py` before changing workflows. CI runs the
policy and includes its tests in the required backend gate. Local Actions remain local, and container Actions require a digest.

Image build contexts exclude local `.env` files; example templates remain available. Both the
monolith and standalone frontend use `npm ci` with the committed lockfile. Supply runtime secrets
through the deployment's variable store rather than including them in an image build context.

## Release steps

1. Cut `release/vX.Y.Z` from current `dev`.
2. Bump `VERSION`, then regenerate the OpenAPI artifacts (see the checklist below).
3. [Fold the changelog](#fold-the-changelog).
4. Write `docs/releases/vX.Y.Z.md` from the template, link it from `docs/index.md`, and update
   `CONTRIBUTORS.md`.
5. Open a pull request from the release branch into `main`. Once its checks are green,
   squash-merge it, so `main` gains one release commit.
6. Tag that commit with an annotated tag named after the version and push the tag:

   ```bash
   git fetch origin
   git tag -a vX.Y.Z -m "YA-WAMF X.Y.Z" origin/main
   git push origin vX.Y.Z
   ```

7. The tag push starts **Build and Push Docker Images**
   ([`build-and-push.yml`](../../.github/workflows/build-and-push.yml)). It runs the backend,
   frontend and monolith tests, builds the full, CPU, Intel and CUDA images (and the Raspberry Pi
   image), then `verify-monolith-flavor-switch` switches full to CPU and back on shared state, and
   `promote-monolith-flavors` moves the `vX.Y.Z` and `latest*` tags. Publish the GitHub Release
   from `docs/releases/vX.Y.Z.md` only after that run is green.

## Bring the release back to dev

The squash leaves `main`'s release commit outside `dev`'s history. Bring it back with a merge
commit, or the next release pull request conflicts with `main` on every release file.

1. Create `chore/back-merge-vX.Y.Z` from `origin/main`.
2. Join `dev`:
   - If `dev` has not moved since you cut the release branch, run `git merge -s ours origin/dev`.
     The tree stays exactly `main`'s, and `git diff origin/main` shows nothing.
   - If `dev` has moved, run a plain `git merge origin/dev`. It brings back the fragments the
     release folded, because `dev` still has them. Delete those again, keep `main`'s `VERSION`
     and `CHANGELOG.md`, keep any fragment added on `dev` after the cut, and regenerate the
     OpenAPI artifacts if `dev` changed the API.
3. Open a pull request into `dev` and merge it with a merge commit. Never squash it.
4. Confirm `main` is now part of `dev`: `git fetch origin && git merge-base --is-ancestor
   origin/main origin/dev` exits with status 0.

## Publish checklist

- [ ] The release title and tag match the application version.
- [ ] `VERSION` was bumped **before** the OpenAPI artifacts were regenerated. `openapi.json` embeds
  the application version, so a bump after the freshness check leaves it stale and CI rejects the
  release branch. Run `python scripts/export_openapi.py` and `python scripts/export_openapi_types.py`
  from `backend/` after the bump, then re-run both with `--check`.
- [ ] `changelog.d/` holds only its README: every fragment was folded under the release heading.
- [ ] The exact tag's CI and migration checks are green.
- [ ] Full, CPU, Intel, and CUDA images all started successfully from the same commit.
- [ ] The full → CPU → full persistence gate passed before release and `latest*` tags were promoted.
- [ ] Current-catalogue `model_config.json` sidecars were regenerated from `REMOTE_REGISTRY`;
  globally safe and host-gated candidate provider lists match the reviewed compatibility evidence.
  Retired pre-3.0 assets are left untouched until their documented 3.0 removal.
- [ ] Every statement is supported by shipped code, tests, or verified operation.
- [ ] **Thanks** credits relevant open-issue reporters, attachment providers and retesters with linked handles and issues; `CONTRIBUTORS.md` is current, and unresolved faults are not described as fixed.
- [ ] The opening summary makes sense without reading the changelog.
- [ ] Bullets describe feeder-owner outcomes rather than internal components.
- [ ] **Before you update** states every required action, or says none is needed.
- [ ] Defaults, opt-in features, model/hardware limits, privacy, and retention are honest.
- [ ] **Before you update** says that unsuffixed tags remain the full compatibility image and links the optional provider-family guidance when relevant.
- [ ] No token, private hostname, camera URL, location, or other secret appears.
- [ ] The full changelog link points at the released tag.
- [ ] Empty template sections and all HTML comments are removed.
- [ ] The rendered GitHub preview has been read from top to bottom.
