# Running your own Arch Linux repository

This wiki explains how to set up a personal Arch Linux package repository the way the smanager author's repos are set up, so that smanager can manage it. By the end you will have:

- a signing key that pacman trusts,
- a folder layout on your machine for package recipes, built packages and archives,
- PKGBUILDs from the AUR and your own PKGBUILDs kept in git (your own on GitHub),
- a clean chroot that builds every package from scratch,
- a web server that hosts the repo, updated with one script,
- client machines that install from it with plain `pacman`.

## Pages

1. [How it fits together](How-It-Fits-Together.md): the moving parts and the life of a package
2. [Signing keys](Signing-Keys.md): create a GPG key, set up makepkg, back it up, let pacman trust it
3. [Local folders](Local-Folders.md): the folder layout and the helper scripts
4. [GitHub repositories](GitHub-Repositories.md): AUR clones, your own PKGBUILD repo, source repos, SSH for a second account
5. [Building packages](Building-Packages.md): the clean chroot, `makechrootpkg`, plain `makepkg`, and the build script
6. [The online repository](Online-Repository.md): the server, nginx, HTTPS, `repo-add` and the upload script
7. [Using the repository](Using-The-Repository.md): adding it to `pacman.conf` on any machine
8. [Day-to-day with smanager](Day-To-Day.md): the routine, by hand and in smanager
9. [Troubleshooting](Troubleshooting.md)

## Names used in this wiki

Replace these with your own:

| Placeholder | Meaning | The author's setup |
|---|---|---|
| `~/smdlinux` | the workspace folder | `~/smdlinux` (smanager expects this path; see [Local folders](Local-Folders.md#changing-the-paths)) |
| `myrepo_3party` | repo for AUR packages | `smdlinux_repo_3party` |
| `myrepo` | repo for your own packages | `dznlinux_repo` |
| `repo.example.com` | the web address of the repo | `repo.sethdawson.me` |
| `you@server` | SSH login on the web server | |
| `ABCDEF0123456789` | your GPG key ID | |

A repo name is used as the database file name (`myrepo.db`) and as the `[myrepo]` section in `pacman.conf`, so stick to lowercase letters, digits, `-` and `_`.

## Further reading on the Arch Wiki

- [Pacman/Tips and tricks: Custom local repository](https://wiki.archlinux.org/title/Pacman/Tips_and_tricks#Custom_local_repository)
- [DeveloperWiki: Building in a clean chroot](https://wiki.archlinux.org/title/DeveloperWiki:Building_in_a_clean_chroot)
- [makepkg](https://wiki.archlinux.org/title/Makepkg) and [PKGBUILD](https://wiki.archlinux.org/title/PKGBUILD)
- [Pacman/Package signing](https://wiki.archlinux.org/title/Pacman/Package_signing)
- [Arch User Repository](https://wiki.archlinux.org/title/Arch_User_Repository)
