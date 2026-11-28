# Building packages

There are two ways to build:

| | Clean chroot (`makechrootpkg`) | Plain `makepkg` |
|---|---|---|
| Builds in | a minimal Arch install in `~/smdlinux/chroot` | your normal system |
| Build dependencies | installed into the chroot, thrown away after | installed on your system (`-s`), removed with `-r` |
| Catches missing dependencies | yes: only `base-devel` + declared deps are present | no: anything on your desktop is visible |
| Signing | separate `gpg --detach-sign` | `makepkg --sign` |
| Use for | everything, by default | the odd package that won't build in a chroot |

Use the chroot. A package built on your desktop can silently link against something you happen to have installed, and then break on a machine that doesn't.

Install the tools:

```sh
sudo pacman -S --needed base-devel devtools git pacman-contrib
```

## Set up the chroot

Do this once:

```sh
CHROOT=~/smdlinux/chroot
mkdir -p "$CHROOT"
mkarchroot "$CHROOT/root" base-devel
```

`mkarchroot` asks for sudo and installs `base-devel` into `$CHROOT/root`. That folder is the pristine copy. Each build runs in a working copy next to it, `$CHROOT/<your user>/`, which `makechrootpkg -c` resets from `root` before every build.

The chroot uses its own `$CHROOT/root/etc/pacman.conf` and `makepkg.conf`, copied from your host when it was created. Things to check in them:

- **`MAKEFLAGS`** in `$CHROOT/root/etc/makepkg.conf`, e.g. `MAKEFLAGS="-j$(nproc)"`, for faster compiles.
- **`[multilib]`** in its `pacman.conf`, if you build 32-bit packages.
- **Your own repos**, if some of your packages depend on others of yours. Add them to the chroot's `pacman.conf`, and trust your key in the chroot's keyring (see [Signing keys](Signing-Keys.md#6-trust-your-own-key-in-pacman)):

  ```ini
  [myrepo_3party]
  SigLevel = Required DatabaseOptional
  Server = https://repo.example.com/archlinux/$repo/$arch
  ```

Update the chroot before building (the build script does this every time):

```sh
arch-nspawn "$CHROOT/root" pacman -Syu
```

If the chroot ever gets into a bad state, delete it and run `mkarchroot` again:

```sh
sudo rm -rf "$CHROOT/root" "$CHROOT/$USER" "$CHROOT"/*.lock
mkarchroot "$CHROOT/root" base-devel
```

On btrfs, `mkarchroot` makes `root` a subvolume; remove it with `sudo btrfs subvolume delete "$CHROOT/root"` instead.

## Build one package in the chroot

```sh
cd ~/smdlinux/pkgbuild/3party/foo
makechrootpkg -c -r ~/smdlinux/chroot
```

- `-r` points at the chroot folder (the one containing `root`).
- `-c` resets the working copy from `root` first, so each build starts clean.
- To install a dependency that isn't in any repo yet (e.g. you just built it): `makechrootpkg -c -r ~/smdlinux/chroot -I ../bar/bar-1.0-1-x86_64.pkg.tar.zst`.
- If a source needs a PGP key, import it into *your* keyring first (`gpg --recv-keys <key from validpgpkeys>`).

The package lands in the current folder. Sign it:

```sh
gpg --detach-sign foo-1.2-1-x86_64.pkg.tar.zst
```

That writes `foo-1.2-1-x86_64.pkg.tar.zst.sig` using gpg's default key (`default-key` in `~/.gnupg/gpg.conf`, otherwise the first secret key; see [Signing keys](Signing-Keys.md#2-tell-makepkg-about-it)). Then copy both files into the repo folder.

Don't set `PKGDEST` in `~/.makepkg.conf`: the build script expects packages in the build folder.

## Build with plain makepkg

```sh
cd ~/smdlinux/pkgbuild/3party/foo
makepkg -s -r -c --sign
```

- `-s` installs missing dependencies with pacman, `-r` removes them again afterwards, `-c` cleans up `src/` and `pkg/`.
- `--sign` signs with `GPGKEY` from `~/.makepkg.conf`.
- `-i` would also install the result on your system.

Never run makepkg as root.

## The build script

`build-3p.sh` lives in every package folder and does the whole chroot build-sign-copy-archive sequence. A cut-down version, with `DEST` set to the repo this folder belongs to:

```bash
#!/bin/bash
# build-3p.sh - run from inside a package folder
DEST="$HOME/smdlinux/smdlinux-repo/myrepo_3party/x86_64/"
ARCHIVE="$HOME/smdlinux/archives/packages"
CHROOT="$HOME/smdlinux/chroot"

# packages that must be built with plain makepkg instead of the chroot
makepkglist="some-package"

name=$(basename "$PWD")
choice=chroot
for i in $makepkglist; do [[ "$name" == "$i" ]] && choice=makepkg; done

# build in a throw-away copy so the git clone stays clean
rm -rf /tmp/tempbuild
mkdir /tmp/tempbuild
cp -r "$PWD"/* /tmp/tempbuild/
cd /tmp/tempbuild

if [[ $choice == chroot ]]; then
    arch-nspawn "$CHROOT/root" pacman -Syu
    makechrootpkg -c -r "$CHROOT"
    gpg --detach-sign "$name"*pkg.tar.zst
else
    makepkg --sign
fi

cp "$name"*pkg.tar.zst "$name"*pkg.tar.zst.sig "$DEST"

letter=${name:0:1}
mkdir -p "$ARCHIVE/$letter/$name"
mv "$name"*pkg.tar.zst "$name"*pkg.tar.zst.sig "$ARCHIVE/$letter/$name/"
```

Put the master copy in `pkgbuild/3party/` and run `91-copy-build-file-to-all-folders.sh` to copy it into every package folder. The own-packages folder gets its own copy with `DEST` pointing at that repo.

Things to know about it:

- **It uses the folder name as a file glob.** A PKGBUILD whose packages don't start with the folder name (a split package such as `adwaita-qt-git` building `adwaita-qt5-git` and `adwaita-qt6-git`) is built but not copied. smanager notices and handles those for you; by hand, sign and copy them from `/tmp/tempbuild` yourself.
- **Its exit code means nothing** (no `set -e`). Check that the `.pkg.tar.zst` and `.sig` appeared in the repo folder. smanager checks exactly that.
- **Builds share `/tmp/tempbuild`**, so run them one after another, never in parallel.

After a successful build, record it so it isn't built again:

```sh
cp .current-version .previous-version      # 2-detect-version.sh does this for you
```

## Build everything that changed

```sh
cd ~/smdlinux/pkgbuild/3party
./1-git-pull-all-githubs.sh      # review what changed first!
./2-detect-version.sh            # builds every package whose PKGBUILD version changed
```

Or in smanager: **Check**, then **Update selected**, which reviews, builds, and marks versions for you, asking for the sudo password and GPG passphrase once at the start.

## `-git` packages

A `-git` PKGBUILD's `pkgver` line rarely changes (it's computed at build time), so the version files never trigger a rebuild. Rebuild them on a schedule: smanager marks them **-git due** 30 days after the last build. For your own `-git` packages it also compares the commit in the built package with the newest commit on GitHub.
