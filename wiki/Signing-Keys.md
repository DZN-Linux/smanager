# Signing keys

Every package and every database in the repo is signed with your GPG key. Clients import your public key once, and pacman then refuses anything that wasn't signed by it. Without signatures anyone who can tamper with the server or the connection could feed packages to your machines, so do this first.

## 1. Create the key

```sh
sudo pacman -S --needed gnupg
gpg --full-generate-key
```

Answer the prompts:

- **Kind:** `RSA and RSA` (or `ECC (sign and encrypt)`, ed25519, on current pacman). RSA is the safe choice; pacman supports it everywhere.
- **Size:** 4096.
- **Expiry:** a few years, e.g. `5y`. You can extend it later; an expiry date means a lost key eventually stops being trusted.
- **Name and email:** the name and address you want shown as the packager, e.g. `Your Name <packages@example.com>`.
- **Passphrase:** use a real one. gpg-agent caches it, so you only type it once per session.

Find the key ID:

```sh
gpg --list-secret-keys --keyid-format long
```

```
sec   rsa4096/ABCDEF0123456789 2026-11-28 [SC] [expires: 2031-11-27]
      0123456789ABCDEF0123456789ABCDEF01234567
uid                 [ultimate] Your Name <packages@example.com>
```

`ABCDEF0123456789` is the long key ID; the 40-character line is the full fingerprint. Use the fingerprint when telling other people to trust your key.

## 2. Tell makepkg about it

Create `~/.makepkg.conf` (or `~/.config/pacman/makepkg.conf`) with:

```sh
PACKAGER="Your Name <packages@example.com>"
GPGKEY="ABCDEF0123456789"
```

`PACKAGER` is stamped into every package (`pacman -Qi` shows it). `GPGKEY` is the key `makepkg --sign` uses. Leave `sign` off in `BUILDENV` (the default, `!sign`): the build script signs explicitly, and a chroot build can't reach your keyring anyway.

The chroot build signs with a plain `gpg --detach-sign`, and `repo-add -s` also calls gpg directly; neither reads `makepkg.conf`. They use gpg's default key, which is the first secret key in your keyring. If you have more than one secret key, set the default in `~/.gnupg/gpg.conf`:

```
default-key ABCDEF0123456789
```

## 3. Keep gpg-agent from timing out mid-build

By default gpg-agent forgets the passphrase after 10 idle minutes, so a long batch of builds brings the passphrase prompt back partway through. Add to `~/.gnupg/gpg-agent.conf`:

```
default-cache-ttl 7200
max-cache-ttl 14400
```

then `gpgconf --kill gpg-agent` to reload it.

## 4. Back it up and make a revocation certificate

If you lose the secret key you can never sign for this repo again; every client has to trust a new key. Back it up somewhere offline (USB stick, password manager):

```sh
gpg --export-secret-keys --armor ABCDEF0123456789 > secret-key-backup.asc
gpg --export-ownertrust > ownertrust-backup.txt
```

GnuPG already made a revocation certificate in `~/.gnupg/openpgp-revocs.d/<fingerprint>.rev`. Keep a copy of that with the backup. If the key is ever stolen, importing and publishing it tells everyone to stop trusting the key.

Never commit the secret key to git or upload it to the server.

## 5. Publish the public key

Export it into the site folder so it is uploaded with the repo:

```sh
gpg --armor --export ABCDEF0123456789 > ~/smdlinux/smdlinux-repo/mykey.asc
```

Also send it to a keyserver, so clients can fetch it with `pacman-key --recv-keys`:

```sh
gpg --keyserver hkps://keyserver.ubuntu.com --send-keys ABCDEF0123456789
```

`keyserver.ubuntu.com` is what pacman-key uses by default. `keys.openpgp.org` drops the name and email unless you confirm them by email, which makes the key look anonymous in `pacman-key --list-keys`.

## 6. Trust your own key in pacman

Your machine needs to trust the key like any client does (see [Using the repository](Using-The-Repository.md)):

```sh
sudo pacman-key --add ~/smdlinux/smdlinux-repo/mykey.asc
sudo pacman-key --lsign-key ABCDEF0123456789
```

The build chroot has its own pacman keyring. If the chroot installs build dependencies from your own repo, trust the key there too:

```sh
CHROOT=~/smdlinux/chroot
sudo pacman-key --gpgdir "$CHROOT/root/etc/pacman.d/gnupg" --add ~/smdlinux/smdlinux-repo/mykey.asc
sudo pacman-key --gpgdir "$CHROOT/root/etc/pacman.d/gnupg" --lsign-key ABCDEF0123456789
```

## Extending the expiry date

Before the key expires (pacman rejects signatures from an expired key):

```sh
gpg --quick-set-expire <fingerprint> 5y
gpg --quick-set-expire <fingerprint> 5y '*'      # subkeys too
gpg --armor --export ABCDEF0123456789 > ~/smdlinux/smdlinux-repo/mykey.asc
gpg --keyserver hkps://keyserver.ubuntu.com --send-keys ABCDEF0123456789
```

Clients pick up the new date with `sudo pacman-key --refresh-keys` or by re-adding `mykey.asc`. Existing signatures stay valid; nothing needs re-signing.

## Checking a signature by hand

```sh
gpg --verify foo-1.2-1-x86_64.pkg.tar.zst.sig foo-1.2-1-x86_64.pkg.tar.zst
pacman-key --verify foo-1.2-1-x86_64.pkg.tar.zst.sig      # against pacman's keyring
```
