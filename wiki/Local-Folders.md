# Local folders

Everything lives under one workspace folder. smanager expects it at `~/smdlinux`.

The tree below uses the author's real folder and repo names (`smdlinux_repo_3party`, `dznlinux_repo`), because those are the names `smanager/core.py` looks for. Other pages use placeholders such as `myrepo_3party`. If you choose your own names, see [Changing the paths](#changing-the-paths).

```
~/smdlinux/
├── chroot/                               clean build chroot (see Building packages)
│   └── root/
├── pkgbuild/
│   ├── 3party/                           one AUR clone per package
│   │   ├── 0-git-clone-all-githubs.sh
│   │   ├── 1-git-pull-all-githubs.sh
│   │   ├── 2-detect-version.sh
│   │   ├── 91-copy-build-file-to-all-folders.sh
│   │   ├── 95-build-all-packages.sh
│   │   ├── 99-reset-version.sh
│   │   ├── build-3p.sh                   master copy of the build script
│   │   ├── yay/                          ← folder name = AUR package base
│   │   │   ├── PKGBUILD
│   │   │   ├── .SRCINFO
│   │   │   ├── build-3p.sh               copy, put here by 91-…
│   │   │   ├── .previous-version
│   │   │   └── .current-version
│   │   └── …
│   └── dznlinux-pkgbuild/                your own PKGBUILDs (a git repo on GitHub)
│       ├── (same numbered scripts and build-3p.sh)
│       ├── mypackage/
│       └── mypackage-git/
├── smdlinux-repo/                        everything that gets published
│   ├── index.html                        landing page for repo.example.com
│   ├── mykey.asc                         your public key
│   ├── smdlinux_repo_3party/x86_64/      published 3party repo
│   │   ├── *.pkg.tar.zst, *.sig
│   │   ├── smdlinux_repo_3party.db …
│   │   └── updaterepo_new.sh
│   └── dznlinux_repo/x86_64/             published own-packages repo
│       └── updaterepo_new.sh
├── dznlinux-repo/dznlinux_repo/x86_64/   where the DZN build-3p.sh drops packages
├── archives/packages/<letter>/<pkg>/     every package ever built, for downgrades
└── smanager/                             this program
```

Create the skeleton:

```sh
mkdir -p ~/smdlinux/{chroot,archives/packages,pkgbuild/3party}
mkdir -p ~/smdlinux/smdlinux-repo/smdlinux_repo_3party/x86_64
mkdir -p ~/smdlinux/smdlinux-repo/dznlinux_repo/x86_64
mkdir -p ~/smdlinux/dznlinux-repo/dznlinux_repo/x86_64
```

The `x86_64` level matters: pacman expands `$arch` in the server URL, so the published path has to end in the architecture.

## What each folder is for

- **`pkgbuild/3party/<pkg>/`**: a git clone of `https://aur.archlinux.org/<pkg>.git`. The folder name must be the AUR package base, because the AUR check, the clone URL and the build script's file glob all use it.
- **`pkgbuild/dznlinux-pkgbuild/<pkg>/`**: your own recipes. The parent folder is one git repo, pushed to GitHub (see [GitHub repositories](GitHub-Repositories.md)).
- **`smdlinux-repo/<repo>/x86_64/`**: exactly what the server will hold. Don't put anything here you don't want published: the upload uses `rsync --delete`.
- **`archives/packages/`**: an archive of every build, sorted by first letter. `repo-add -R` deletes superseded versions from the repo folder, so this is where you go to downgrade (`sudo pacman -U archives/packages/f/foo/foo-1.1-1-x86_64.pkg.tar.zst`). Prune it now and then.

## The helper scripts

These live in each recipe folder (`pkgbuild/3party/` and `pkgbuild/dznlinux-pkgbuild/`) and work on every subfolder. smanager calls `build-3p.sh` and `updaterepo_new.sh` itself and does what the others do, but they keep the workflow usable without the GUI.

| Script | What it does |
|---|---|
| `0-git-clone-all-githubs.sh` | Clones a list of AUR packages (edit the array). Use it to recreate the workspace on a new machine |
| `1-git-pull-all-githubs.sh` | `git pull` in every package folder |
| `2-detect-version.sh` | Compares each PKGBUILD with `.previous-version` and runs `build-3p.sh` for those that changed |
| `91-copy-build-file-to-all-folders.sh` | Copies `build-3p.sh` into every package folder. Run it after adding a package or editing the build script |
| `95-build-all-packages.sh` | Rebuilds everything, changed or not |
| `99-reset-version.sh` | Marks every package as built at its current version, without building. Use once, after setting up |

The scripts and `build-3p.sh` are in [Building packages](Building-Packages.md#the-build-script); `updaterepo_new.sh` is in [The online repository](Online-Repository.md#the-upload-script).

## Version files

`2-detect-version.sh` takes the first `pkgver=`, `pkgrel=` and `epoch=` line from the PKGBUILD, exactly as written:

```sh
grep -m1 "^pkgver" PKGBUILD | cut -d= -f2
```

and writes them to `.current-version`:

```
pkgver=1.2.3
pkgrel=1
epoch=
```

After a successful build `.current-version` is copied to `.previous-version`. The values are not expanded, so `pkgver=${_pkgver//-/.}` is stored as `${_pkgver//-/.}`; that's fine, since it only needs to notice when the line changes. Don't hand-edit these files into a "nicer" format, or the scripts and smanager will think the package needs building.

To force a rebuild of one package, delete its `.previous-version`.

## Adding a package by hand

```sh
cd ~/smdlinux/pkgbuild/3party
git clone https://aur.archlinux.org/foo.git
cp build-3p.sh foo/
less foo/PKGBUILD foo/*.install        # read it before building
```

Then build it (see [Building packages](Building-Packages.md)). In smanager, **Add** does the clone, the copy and the review for you.

## Changing the paths

The paths are set in two places:

- the destination variables at the top of each `build-3p.sh` (and `CHROOT=` inside it);
- the constants and `REPOS` at the top of `smanager/core.py` (`PKG_DIR`, `REPO_DIR`, `ARCHIVE_DIR`, `TEMPBUILD`, and each `Repo(...)` entry's package, published and build folders).

If you use different repo names or a different workspace, change both. Each `Repo` entry says where its recipes are, where its built packages land, where its published folder is, and whether it is checked against the AUR (`"aur"`) or GitHub (`"git"`). The publish target is read from that repo's `updaterepo_new.sh`, so there is nothing to change for the server.
