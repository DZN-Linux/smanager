# Changelog

All notable changes to smanager. Versions follow [Semantic Versioning](https://semver.org/)
as described in the DZN Linux [VERSIONING.md](https://github.com/DZN-Linux/PKGBUILD/blob/main/VERSIONING.md).

## [Unreleased]

### Added
- Stable DZN packages (built from a GitHub release tarball) are checked against the latest
  `vX.Y.Z` tag. New status "PKGBUILD behind" when a newer release is tagged than the PKGBUILD's `pkgver`.
- [Wiki](https://github.com/DZN-Linux/smanager/wiki): a guide to setting up an Arch Linux repository like the one smanager manages.

## [1.0.0] - 2026-11-28

Initial stable release.

### Added
- GTK4 / libadwaita GUI for the 3party (AUR) and DZN (own GitHub `-git`) package repos,
  shown in one list with a repo filter.
- Check: AUR versions for 3party packages; latest GitHub commit vs. built package for DZN.
- Update: pull and review upstream PKGBUILD changes (risky lines highlighted), then build
  approved packages unattended with the existing `build-3p.sh`.
- Handling for PKGBUILDs whose package names don't start with the folder name.
- 30-day rebuild reminder for 3party `-git` packages.
- Publish: per-repo rsync dry run and one confirmation, then each repo's `updaterepo_new.sh`.
- System update (`pacman -Syu`), Add AUR package.
- sudo password and ssh passphrase entered once per session in a masked pop-up window,
  kept in memory only.
- Per-user data in `~/.local/state/smanager`; app icon and launcher entry.
