# Day-to-day with smanager

Once the setup is done, keeping the repo current looks like this.

## In smanager

```sh
smanager                                   # installed package
python3 ~/smdlinux/smanager/smanager.py    # or from a clone
```

1. **Check** runs at startup: every 3party package is compared with the AUR, every own package with GitHub. Packages that need work are selected.
2. **Update selected:**
   - shows the upstream diff of each AUR package; **Approve** merges it, **Skip** leaves it alone;
   - asks for your sudo password and GPG passphrase once;
   - builds each approved package in the chroot, signs it, copies it to the repo folder and archives it;
   - shows a summary of what built and what failed (with log files in `~/.local/state/smanager/logs/`).
3. **Publish now** (or **Publish**) shows an rsync dry run of each repo, then runs its `updaterepo_new.sh` after you confirm.
4. **System update** runs `sudo pacman -Syu` so your own machine gets the new packages.

To add an AUR package, use **Add**: it clones it, copies in `build-3p.sh`, and shows the PKGBUILD for review.

The [README](../README.md) describes every button and status in detail.

## By hand

```sh
# 1. update recipes, and read what changed
cd ~/smdlinux/pkgbuild/3party
./1-git-pull-all-githubs.sh

# 2. build what changed
./2-detect-version.sh

# 3. publish
~/smdlinux/smdlinux-repo/myrepo_3party/x86_64/updaterepo_new.sh

# 4. update this machine
sudo pacman -Syu
```

Own packages work the same way from `pkgbuild/dznlinux-pkgbuild/` and their own `updaterepo_new.sh`.

The scripts and smanager read and write the same version files, so you can mix them freely: build by hand, publish from smanager, or the other way round.

## Routine maintenance

| How often | What |
|---|---|
| each run | read every AUR diff before building |
| monthly | rebuild `-git` packages (smanager marks them **-git due**) |
| now and then | prune `archives/packages/`; check `pacman -Sl myrepo_3party` against what you actually use, and drop packages you don't |
| when a package leaves the AUR | smanager shows **Not in AUR**; remove the folder, then `repo-remove` it (see [Online repository](Online-Repository.md#3-building-the-database-repo-add)) |
| before your key expires | extend it and re-publish the public key (see [Signing keys](Signing-Keys.md#extending-the-expiry-date)) |
| when the chroot misbehaves | recreate it (see [Building packages](Building-Packages.md#set-up-the-chroot)) |
