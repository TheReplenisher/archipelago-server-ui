# Branches, versions and releases

People install this from `main` (the `edge` image, and `lxc/install.sh`'s default). So
finished work collects on a staging branch, `next`, and reaches `main` only in a release.

```
feature/x ─┐
fix/y     ─┼─► next ──(test install)──► release PR: next → main ──► tag ──► image + release
docs/z    ─┘
```

| Branch | What it is | Image tag | Who merges into it |
|---|---|---|---|
| `main` | The latest release. Only release PRs from `next`, and urgent fixes | `edge` | the maintainer, per release |
| `next` | The upcoming release: every finished change, together | `next` | the maintainer, once the change has been tried |
| `feature/…`, `fix/…`, `docs/…` | One change each, branched **from `next`** | – | – |

- Open every PR with **`--base next`** (`gh pr create --base next`). GitHub's default branch
  is `main`, so a PR opened without it targets the release.
- Squash changes into `next`, but merge a **release PR with a merge commit**: a squash would
  leave the two branches with different histories, and every later release would conflict.
- The repository deletes a PR's branch when it merges. A release PR's branch is `next`, so
  `next` needs a ruleset that forbids deleting it.

## Versions

The version is in one place, `backend/src/apsui/whats_new.json`, together with its date and
notes. The health check, the page, the API, backups and the release tag all use it.

- **The release being built** is the last one plus one: after `0.1.0-alpha.1`, that is
  `0.1.0-alpha.2`.
- **On `next`, each merge adds a last number:** `0.1.0-alpha.2.1`, then `.2`, `.3`, … A PR
  takes the next free number. If it needs changes after someone has tried it, the changed
  build takes the next number again, so no two different builds share one.
- **A change to documentation only** keeps the number: the app is the same.
- **Dependabot's PRs** need a number too: add a commit that takes the next one, then merge.
- **A release ships exactly what was tested,** number included: if the build tested last was
  `0.1.0-alpha.2.7`, the tag is `v0.1.0-alpha.2.7`. The next cycle starts at
  `0.1.0-alpha.3.1`.
- **An urgent fix straight to `main`** adds one to the released number (`0.1.0-alpha.2.8`).
- `beta`, `rc` and final versions work the same way. A final `1.2.3` has no last number to
  add to, so its fixes are `1.2.4`.

These are semantic versions, so they sort correctly and CI can tag images with them. No
number may start with a zero (`alpha.2.07` isn't valid).

### What's new

The notes in `whats_new.json` are shown in the page (Health → What's new). They are for the
people who use the app: plain words, what they will notice, no internals. They hold
**everything new since the last release, and nothing older**: someone updating from that
release sees all of it. The first change after a release starts the list again. The full
history is git and the GitHub releases.

## Saved data

An update must never lose or strand what an install has saved: games, uploads, the apworld
library, archives, settings and backups. Every PR says in **Saved data** what changes there.

- A change to the database needs a migration, and a migration that has been released is never
  edited.
- Settings, archives and backups made by every earlier release must still load. New fields
  are optional; an old one keeps its meaning.
- Never change `FORMAT` in `archives.py` or `backups.py` without reading the old format too.

## A change, start to finish

1. `git switch next && git pull`, then `git switch -c feature/<name>`.
2. Build it, with tests. In `whats_new.json`, take the next free version number, set the date,
   and add a note if users will notice.
3. Run the checks (`make check`), push, and open the PR with `--base next`.
4. Try it on a test install: build the image from the branch, or `bash install.sh --ref <branch>`
   in a test LXC. Changes: new commits, next number.
5. Squash into `next`. CI publishes the `next` image.

## A release

1. Update the documents: the README's and DESIGN.md's status lines, `SECURITY.md`'s supported
   version and `ROADMAP.md`.
2. **Try the update, not only a fresh install:** take an install of the last release with games,
   uploads, archives and a backup in it, move it to `next` (`APSUI_IMAGE=…:next`, or
   `install.sh --ref next`), and check everything is still there. Use a checklist issue, like
   #114, for the rest.
3. **Emulated arm64 run** (#60) of the image CI built for `next`'s head; see
   [CONTRIBUTING.md](../CONTRIBUTING.md).
4. Open the release PR: `gh pr create --base main --head next --title "Release <version>"`.
   It lists every change since the last release and has one **Saved data** section for all of
   them.
5. CI green → **merge commit**. Tag `v<version>` on it; CI refuses a tag that isn't the app's
   version. Publish the GitHub release with the notes (a pre-release for alpha and beta), and
   remind LXC users to download `install.sh` again before upgrading.
6. Bring `next` level: `git switch next && git merge main && git push`.

## An urgent fix

Something broken in the released version that can't wait for the next one:

1. Branch from `main`, fix it, add one to the released version, PR with `--base main`.
2. Merge, tag and publish it as above.
3. Bring it into `next`: `git switch next && git merge main`. In `whats_new.json` keep `next`'s
   version and add one to it.
