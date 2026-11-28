# Troubleshooting

## Signing

**`error: foo: signature from "Your Name" is unknown trust`** (on a client)
The key is imported but not trusted. `sudo pacman-key --lsign-key ABCDEF0123456789`.

**`error: foo: key "ABCDEF0123456789" is unknown`**
The key isn't in pacman's keyring at all. Import it ([Using the repository](Using-The-Repository.md#1-trust-the-signing-key)). If this happens inside the chroot, import it into the chroot's keyring ([Signing keys](Signing-Keys.md#6-trust-your-own-key-in-pacman)).

**`signature is invalid` / `expired key`**
The key has expired. Extend it and re-publish ([Signing keys](Signing-Keys.md#extending-the-expiry-date)); clients run `sudo pacman-key --refresh-keys`.

**`gpg: signing failed: Inappropriate ioctl for device`**
gpg can't find a terminal for the passphrase prompt. `export GPG_TTY=$(tty)` in your shell profile, or run the build from smanager, which provides one.

**The passphrase prompt comes back halfway through a batch of builds**
gpg-agent's cache timed out. Raise `default-cache-ttl` ([Signing keys](Signing-Keys.md#3-keep-gpg-agent-from-timing-out-mid-build)).

**`==> ERROR: One or more PGP signatures could not be verified!`** (while building)
That's the *source's* signature, not yours. Import the upstream key named in the PKGBUILD's `validpgpkeys`: `gpg --recv-keys <key>`.

## Building

**The build finishes but nothing appears in the repo folder**
- The package name doesn't start with the folder name, so the build script's glob missed it. Look in `/tmp/tempbuild` and copy by hand, or use smanager, which does this.
- `PKGDEST` is set in `~/.makepkg.conf`, so the package went somewhere else. Remove it.
- The build actually failed further up. Check the log.

**`==> ERROR: Could not find all required packages`** in the chroot
A dependency comes from the AUR or your own repo. Build it first, then either add your repo to the chroot's `pacman.conf` or pass the file with `makechrootpkg -I`.

**`error: failed to synchronize all databases` / `unable to lock database`** in the chroot
A previous run was interrupted. Remove `$CHROOT/root/var/lib/pacman/db.lck`, or recreate the chroot.

**It builds with makepkg but not in the chroot**
Usually an undeclared dependency in the PKGBUILD. Leave a comment on the AUR page. As a stopgap, add the package to `makepkglist` in its `build-3p.sh` to build it with makepkg.

**A `-git` package never rebuilds**
Expected: its `pkgver=` line doesn't change. Rebuild on a schedule, or delete `.previous-version` to force it.

## Publishing

**`Permission denied (publickey)`**
The SSH key isn't loaded or isn't on the server. `ssh -v you@repo-server` shows which keys it tries. Start an agent (`eval $(ssh-agent); ssh-add ~/.ssh/repo-server`) to avoid passphrase prompts.

**Clients still see the old version after publishing**
- Did `repo-add` add it? `tar -tzf myrepo_3party.db.tar.gz | grep foo`.
- A cache (CDN, proxy) is serving an old database. Disable caching for `.db` and `.files` ([Online repository](Online-Repository.md#2-nginx-with-https)).
- The client needs `sudo pacman -Syu`, not just `-S`.

**`error: failed retrieving file 'myrepo_3party.db'` / 404**
Check the URL by hand in a browser: `https://repo.example.com/archlinux/myrepo_3party/x86_64/myrepo_3party.db`. Typical causes: the section name in `pacman.conf` differs from the database name, the `x86_64` folder is missing, or the symlinks weren't resolved (use `rsync -L`).

**The upload deleted packages from the server**
`rsync --delete` mirrors the local folder. Restore the files from `archives/packages/` into the repo folder, run the script again, and use a dry run next time.

## smanager

**Wrong status for a package**
Make sure `.SRCINFO` matches the PKGBUILD (`makepkg --printsrcinfo > .SRCINFO`) and that `.previous-version` hasn't been hand-edited. Logs for every action are in `~/.local/state/smanager/logs/`.

**smanager doesn't find my folders**
It expects the layout in [Local folders](Local-Folders.md). If yours differs, change the paths in `core.py` ([Changing the paths](Local-Folders.md#changing-the-paths)).
