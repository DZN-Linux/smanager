# Using the repository

Do this on every machine that should install from your repo, including the one you build on.

## 1. Trust the signing key

From a keyserver:

```sh
sudo pacman-key --recv-keys ABCDEF0123456789
sudo pacman-key --finger ABCDEF0123456789       # compare with the fingerprint you published
sudo pacman-key --lsign-key ABCDEF0123456789
```

Or from the file on your site:

```sh
curl -O https://repo.example.com/mykey.asc
sudo pacman-key --add mykey.asc
sudo pacman-key --lsign-key ABCDEF0123456789
```

`--lsign-key` marks it as trusted on this machine only.

## 2. Add the repos to `/etc/pacman.conf`

Below the official repos (`[core]`, `[extra]`, `[multilib]`), so official packages win when a name exists in both:

```ini
[myrepo_3party]
SigLevel = Required DatabaseOptional
Server = https://repo.example.com/archlinux/$repo/$arch

[myrepo]
SigLevel = Required DatabaseOptional
Server = https://repo.example.com/archlinux/$repo/$arch
```

- The section name must match the database file name (`myrepo_3party.db`). pacman fills `$repo` with the section name and `$arch` with `x86_64`.
- `Required` means pacman refuses packages that aren't signed by a trusted key. `DatabaseOptional` accepts an unsigned database; since the scripts sign it, you can use `SigLevel = Required` to require that too.

## 3. Sync and install

```sh
sudo pacman -Syu
pacman -Sl myrepo_3party          # list what's in it
sudo pacman -S foo
```

## Packages that are also in the AUR

If you use an AUR helper (yay, paru), a package in your repo is now a repo package, so the helper stops building it from the AUR and pacman updates it from your repo.

## Removing the repo

Delete its section from `pacman.conf` and run `sudo pacman -Syu`. Installed packages stay installed; `pacman -Qm` lists packages that are no longer in any configured repo.
