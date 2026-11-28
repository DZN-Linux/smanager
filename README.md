# smanager

A GUI for maintaining Arch Linux package repositories: it checks packages for updates, lets you review upstream changes, builds and signs the approved packages, publishes the repos, and runs `pacman -Syu`.

## Repos

All packages from both repos appear in one list, with a **Repo** column and a filter to show one repo.

| Repo | Package folders | Published folder | Server | Update check |
|---|---|---|---|---|
| 3party | `pkgbuild/3party/` (AUR clones) | `smdlinux-repo/smdlinux_repo_3party/x86_64/` | `archlinux/smdlinux_repo_3party/x86_64/` | AUR version vs. your clone |
| DZN | `pkgbuild/dznlinux-pkgbuild/` (own PKGBUILDs) | `smdlinux-repo/dznlinux_repo/x86_64/` | `archlinux/dznlinux_repo/x86_64/` | `-git` packages: latest GitHub commit vs. the commit in the built package. Stable packages: latest `vX.Y.Z` tag vs. the PKGBUILD's `pkgver` and the built package |

The DZN `build-3p.sh` copies finished packages to `dznlinux-repo/dznlinux_repo/x86_64/`. After each DZN build, smanager copies the new package and signature from there into the published folder. Repos are defined in `REPOS` at the top of `core.py`.

## Install

As a package, from the DZN Linux repo (`dznlinux-smanager-git`), then run `smanager` or start it from your app launcher.

Or run it straight from a clone:

```sh
python3 ~/smdlinux/smanager/smanager.py
./install-desktop.sh     # optional: add it to your app launcher
```

Dependencies: `python-gobject`, `gtk4`, `libadwaita`, `devtools`, `pacman` (`vercmp`), `git`, `rsync`, `gnupg`, `openssh`, `sudo`.

## Files

| File | Purpose |
|---|---|
| `smanager.py` | The GTK4 / libadwaita window |
| `core.py` | Everything else: discovery, version check, AUR, git, build, publish |
| `icons/me.sethdawson.smanager.svg` | App icon (also loaded from this folder at startup, so it works uninstalled) |
| `data/me.sethdawson.smanager.desktop` | App-launcher entry installed by the package |
| `install-desktop.sh` | Adds smanager to your app launcher when running from a clone (`~/.local/share`) |

Per-user data lives in `~/.local/state/smanager/` (or `$XDG_STATE_HOME/smanager/`):

| File | Purpose |
|---|---|
| `state.json` | Last build date per package, used for the 30-day `-git` rule. Copied over automatically from the old location next to `core.py`. |
| `logs/` | One log file per action, e.g. `2026-11-28_143000_update.log` |

The existing scripts are **called, never edited**:
- `<package folder>/build-3p.sh` runs once per package, from inside its folder.
- Each repo's `x86_64/updaterepo_new.sh` runs on publish. The DZN one is new, modelled on the 3party one without the `index.html` update.

`.previous-version` and `.current-version` are written in exactly the format `2-detect-version.sh` uses. You can keep using the manual scripts side by side with the GUI.

## Buttons

- **Check:** asks the AUR about every 3party package and GitHub (`git ls-remote`) about every DZN package; nothing is pulled. It runs automatically at startup.
- **Update selected:**
  1. *Pull & review:* `git fetch` each package and show what changed upstream (the `.SRCINFO` diff is left out). Risky lines are highlighted in orange. Approve merges the changes; Skip leaves the clone untouched.
     - A new or never-built package shows its full PKGBUILD and `.install` instead of a diff.
     - A `-git` rebuild with no recipe changes skips the review.
     - DZN packages are your own GitHub repos, so they skip review and build from the latest commit.
  2. *Build:* asks for the sudo password once and unlocks GPG once. Then each package builds with `build-3p.sh`, unattended.
     - The chroot's `pacman -Syu` `[Y/n]` prompt is answered automatically.
     - A build only counts as successful if a signed package file shows up in the repo folder.
     - Failures are logged and skipped. `.previous-version` is only updated on success.
  3. A summary is shown at the end, with a **Publish now** button.
- **Publish:** pick which repos to publish. An rsync dry run for each shows what will be uploaded and deleted on the server. After you confirm, each repo's `updaterepo_new.sh` runs. **Publish now** in the update summary picks the repos that just had builds.
- **System update:** `sudo pacman -Syu`. Answer pacman's questions in the input box under the log.
- **Add:** checks the name on the AUR, clones it into `pkgbuild/3party/`, copies in `build-3p.sh`, and shows it for review. Rejecting it deletes the clone.

The input box under the log sends text to whatever command is running, for any prompt the tool doesn't answer itself. **Stop** ends the current command.

## Status column

| Status | Meaning |
|---|---|
| Out of date | 3party: the AUR has a newer version than your clone. DZN: GitHub has commits newer than the built package |
| Not built | 3party: the clone has changed (or it's new) but hasn't been built since. DZN: no package in the published folder yet |
| -git due | A VCS package last built 30 or more days ago |
| Up to date | Nothing to do |
| Local newer | Your clone is ahead of the AUR (rare) |
| Not in AUR | Removed or renamed upstream; can't be selected |
| PKGBUILD behind | DZN stable package: a newer `vX.Y.Z` release is tagged than the PKGBUILD's `pkgver`. Update `pkgver`, reset `pkgrel=1`, update `sha256sums` (`updpkgsums`) and `.SRCINFO`; it then shows "Not built". Not selected automatically |
| Check failed | DZN: GitHub couldn't be reached, or the PKGBUILD has no git or GitHub release source (see the Note column) |

## Notes

- **Sudo password:** it's held in memory only, while the app is open. If sudo rejects it, the tool stops answering automatically and you type it in the input box. It never retries, to avoid faillock lockouts.
- **SSH passphrase:** the first time ssh asks during a session, a pop-up window asks for it with masked input (`*****`). The answer is kept in memory until smanager closes and used for every later ssh prompt: the publish dry run and both uploads in `updaterepo_new.sh`. If it's rejected, you're asked again. For a session with no prompts at all, load the key into an ssh-agent before starting smanager.
- **Hidden input:** while a running command is reading a password (terminal echo off), the input box under the log shows `*****` instead of what you type.
- **GPG cache:** gpg-agent forgets the passphrase after 10 idle minutes by default, so a long build can bring pinentry back. To avoid that, add this to `~/.gnupg/gpg-agent.conf`:
  ```
  default-cache-ttl 7200
  max-cache-ttl 14400
  ```
- **Packages that build several packages:** `build-3p.sh` signs, copies and archives only `<folder name>*.pkg.tar.zst`. Example: `adwaita-qt-git` builds `adwaita-qt5-git` and `adwaita-qt6-git`, which that glob misses. After `build-3p.sh` returns, smanager looks in `/tmp/tempbuild` for packages named in `.SRCINFO` that were left behind. For each one it does the same three steps: sign, copy to the repo, move to `archives/packages/<letter>/<folder>/`. The log notes when this happens. This relies on `build-3p.sh` building in `/tmp/tempbuild`; if you change that in the script, change `TEMPBUILD` in `core.py` too.
- **`-git` versions:** a VCS package's real version is only worked out at build time, so the Built, Local and AUR columns show the version the PKGBUILD lists.

## Versioning

smanager uses [Semantic Versioning](https://semver.org/), following the DZN Linux
[VERSIONING.md](https://github.com/DZN-Linux/PKGBUILD/blob/main/VERSIONING.md). The current
version is in `VERSION` and shown in the window title; changes are listed in `CHANGELOG.md`.

To release: update `VERSION` and `CHANGELOG.md`, commit, then tag and push.

```sh
git tag -a v1.1.0 -m "Release version 1.1.0" && git push --follow-tags
```

Two packages in the DZN repo:
- `dznlinux-smanager`: the stable release, built from the `vX.Y.Z` tag's tarball with a pinned checksum. After tagging a release, update its PKGBUILD.
- `dznlinux-smanager-git`: always the latest commit, with versions like `r8.abc1234`.

The two conflict, so only one can be installed.

## Setting up your own repo

The [wiki](https://github.com/DZN-Linux/smanager/wiki) walks through setting up an Arch Linux repository like the one smanager was built for: signing keys, local folders, GitHub repos, building in a clean chroot or with makepkg, and hosting the repo online.

## License

smanager is free software, released under the [GNU General Public License v3.0](LICENSE).
