# GitHub repositories

Three kinds of git repo are involved:

| Repo | Where | Holds |
|---|---|---|
| AUR clones | `aur.archlinux.org/<pkg>.git`, cloned into `pkgbuild/3party/<pkg>/` | other people's recipes; you only pull |
| Your PKGBUILD repo | e.g. `github.com/<you>/PKGBUILD`, cloned to `pkgbuild/dznlinux-pkgbuild/` | your own recipes, one folder per package |
| Source repos | e.g. `github.com/<you>/mypackage` | the actual code/files a package installs |

The author's setup uses a GitHub organisation, `DZN-Linux`, for the last two, with `github.com/DZN-Linux/PKGBUILD` as the recipe repo.

## AUR clones

Clone over HTTPS; you never need to push:

```sh
cd ~/smdlinux/pkgbuild/3party
git clone https://aur.archlinux.org/yay.git
```

Updating is `git pull` (or `1-git-pull-all-githubs.sh` for everything). Before building, look at what changed:

```sh
cd yay
git fetch
git diff HEAD..origin/master -- . ':!.SRCINFO'
git merge --ff-only
```

smanager's review screen does exactly this, highlights risky lines (`curl | sh`, `sudo`, new sources, `.install` scripts), and only merges when you approve. Never build an AUR update you haven't read.

## A separate SSH key for a second GitHub account

If the organisation belongs to a different GitHub account than your personal one, give it its own key and a host alias.

```sh
ssh-keygen -t ed25519 -f ~/.ssh/myorg -C "myorg packages"
```

Add `~/.ssh/myorg.pub` to that account under *Settings → SSH and GPG keys*. Then in `~/.ssh/config`:

```
Host github.com-myorg
    HostName github.com
    User git
    IdentityFile ~/.ssh/myorg
    IdentitiesOnly yes
```

Use the alias in remote URLs:

```sh
git clone git@github.com-myorg:MyOrg/PKGBUILD.git ~/smdlinux/pkgbuild/dznlinux-pkgbuild
git remote set-url origin git@github.com-myorg:MyOrg/mypackage.git     # existing clone
```

Test with `ssh -T git@github.com-myorg`.

## Your PKGBUILD repo

Create an empty repo on GitHub (`PKGBUILD`), clone it into `pkgbuild/dznlinux-pkgbuild/`, and add one folder per package:

```
dznlinux-pkgbuild/
├── .gitignore
├── README.md
├── VERSIONING.md
├── PKGBUILD.template-git
├── PKGBUILD.template-stable
├── mypackage/            PKGBUILD + .SRCINFO
└── mypackage-git/        PKGBUILD + .SRCINFO
```

The helper scripts and build script contain your local paths and don't belong on GitHub. Keep them out with a `.gitignore`:

```gitignore
# Local build tooling - not for GitHub
/0-git-clone-all-githubs.sh
/1-git-pull-all-githubs.sh
/2-detect-version.sh
/91-copy-build-file-to-all-folders.sh
/95-build-all-packages.sh
/99-reset-version.sh

# build-3p.sh, at the top level and in every package folder
build-3p.sh

# Version tracking written by 2-detect-version.sh and smanager
.previous-version
.current-version

# makepkg output
*.pkg.tar.*
*/src/
*/pkg/
```

After every PKGBUILD change, regenerate `.SRCINFO` and commit both:

```sh
cd mypackage
makepkg --printsrcinfo > .SRCINFO
git add PKGBUILD .SRCINFO
git commit -m "mypackage: 1.2.0"
git push
```

smanager reads package names and the git source from `.SRCINFO`, so a stale one gives wrong status.

## Two flavours of your own package

### `-git` packages: always the latest commit

```sh
pkgname=mypackage-git
_pkgname=mypackage
pkgver=r1.0
pkgrel=1
pkgdesc="…"
arch=('any')
url="https://github.com/MyOrg/mypackage"
license=('GPL-3.0-or-later')
makedepends=('git')
provides=("${_pkgname}")
conflicts=("${_pkgname}")
source=("${_pkgname}::git+https://github.com/MyOrg/${_pkgname}.git")
sha256sums=('SKIP')

pkgver() {
  cd "${srcdir}/${_pkgname}"
  printf "r%s.%s" "$(git rev-list --count HEAD)" "$(git rev-parse --short HEAD)"
}

package() {
  cd "${srcdir}/${_pkgname}"
  install -Dm644 README.md "${pkgdir}/usr/share/doc/${_pkgname}/README.md"
}
```

The version is worked out at build time, e.g. `r47.a3f2c1d` (47 commits, commit `a3f2c1d`). smanager compares that hash with the newest commit on GitHub (`git ls-remote`) to tell you a rebuild is due. Use an `https://` source URL, not the SSH alias, so the chroot can clone without your keys.

### Stable packages: tagged releases

```sh
pkgname=mypackage
pkgver=1.2.0
pkgrel=1
…
source=("${pkgname}-${pkgver}.tar.gz::https://github.com/MyOrg/${pkgname}/archive/v${pkgver}.tar.gz")
sha256sums=('…')

package() {
  cd "${srcdir}/${pkgname}-${pkgver}"
  …
}
```

The `-git` and stable packages `conflict` with each other, so a user installs one or the other.

## Source repos and releases

Each source repo follows [Semantic Versioning](https://semver.org/): a `VERSION` file holding `1.2.0`, a `CHANGELOG.md`, and an annotated `vX.Y.Z` tag per release.

To release:

```sh
# in the source repo
echo 1.2.0 > VERSION          # and update CHANGELOG.md
git commit -am "Release 1.2.0"
git tag -a v1.2.0 -m "Release version 1.2.0"
git push --follow-tags

# in the PKGBUILD repo
cd ~/smdlinux/pkgbuild/dznlinux-pkgbuild/mypackage
sed -i 's/^pkgver=.*/pkgver=1.2.0/; s/^pkgrel=.*/pkgrel=1/' PKGBUILD
updpkgsums                    # from pacman-contrib: downloads the tarball, fills in sha256sums
makepkg --printsrcinfo > .SRCINFO
git commit -am "mypackage: 1.2.0" && git push
```

Rules for `pkgrel`: reset it to `1` whenever `pkgver` changes; bump it (`2`, `3`, …) for packaging-only fixes (dependencies, install paths, permissions) without a new release.

smanager shows **PKGBUILD behind** when GitHub has a newer `vX.Y.Z` tag than the PKGBUILD's `pkgver`; that's your reminder to do the steps above.

## Keep secrets out

Nothing in these repos should hold passwords, key files, server addresses you'd rather not publish, or `~/.makepkg.conf`. If a file has your local paths or personal settings in it, add it to `.gitignore` before the first commit, and never `git add -f` it.
