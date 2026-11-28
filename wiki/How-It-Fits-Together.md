# How it fits together

An Arch repository is just a web folder with two kinds of files in it:

- **packages**: `name-version-arch.pkg.tar.zst`, each with a detached signature `.pkg.tar.zst.sig`;
- **a database**: `myrepo.db` (plus `myrepo.files`), a small archive listing every package, its version, dependencies and checksum, also signed.

`pacman -Sy` downloads the database, and `pacman -S name` downloads the package it points to. Everything else in this wiki is about producing those files reliably and getting them onto the server.

## The life of a package

```
 recipe (PKGBUILD)          build                   local repo folder           web server
 ──────────────────     ──────────────────     ──────────────────────────     ─────────────────
 pkgbuild/3party/foo/ ─► /tmp/tempbuild    ─►  smdlinux-repo/              ─► repo.example.com/
   git pull from AUR     clean chroot           myrepo_3party/x86_64/          archlinux/
   review the diff       makechrootpkg            foo-1.2-1-x86_64.pkg...        myrepo_3party/
                         gpg --detach-sign        foo-...pkg.tar.zst.sig         x86_64/
                                                  myrepo_3party.db  ◄─ repo-add
                              │
                              └─► archives/packages/f/foo/   (a copy of every build ever made)
```

1. **Recipe.** Each package has a folder holding its `PKGBUILD`. For AUR packages the folder is a git clone of the AUR repo; for your own packages it's a folder in your own PKGBUILD git repo.
2. **Update.** `git pull` brings in the latest recipe. Read the changes before building: a PKGBUILD is a shell script that runs on your machine.
3. **Build.** The package is built in a clean chroot (a minimal Arch install in a folder), so it only links against what it declares as dependencies and never against random stuff on your desktop.
4. **Sign.** Your GPG key signs the package.
5. **Collect.** The package and signature are copied to the local repo folder, and moved to the archive.
6. **Publish.** `repo-add` rebuilds and signs the database, and `rsync` mirrors the folder to the server.

smanager automates steps 2–6 and adds a version check against the AUR and GitHub so you know what needs rebuilding.

## Two kinds of repo

| | 3party (AUR) | Own packages (DZN in the author's setup) |
|---|---|---|
| Recipes come from | `https://aur.archlinux.org/<pkg>.git` | your own GitHub repo of PKGBUILDs |
| Sources come from | wherever the PKGBUILD says | your own GitHub repos |
| Needs review | yes, every change | no, you wrote them |
| Update check | AUR RPC version vs. your clone | GitHub commit or release tag vs. the built package |

Keeping them in separate repos lets other people opt into your own packages without also getting your AUR rebuilds.

## How "already built" is tracked

Each package folder holds two small files written by the helper scripts:

```
.previous-version     the version that was last built successfully
.current-version      the version in the PKGBUILD right now
```

Both contain the raw `pkgver=`, `pkgrel=` and `epoch=` lines from the PKGBUILD. If they differ, the package needs building. smanager reads and writes these files the same way the scripts do, so you can switch between the scripts and the GUI at any time. See [Local folders](Local-Folders.md#version-files).
