# The online repository

pacman downloads over plain HTTP(S), so the "server" is any web server that can serve a folder of static files. This page uses a small Linux VPS with nginx, which you update over SSH with `rsync`.

Layout on the server:

```
/var/www/repo.example.com/
├── index.html                       landing page with setup instructions
├── mykey.asc                        your public key
└── archlinux/
    ├── myrepo_3party/x86_64/        mirrors smdlinux-repo/myrepo_3party/x86_64/
    └── myrepo/x86_64/               mirrors smdlinux-repo/myrepo/x86_64/
```

which pacman reaches as `https://repo.example.com/archlinux/$repo/$arch`.

## 1. A server and a domain

Any small VPS works (1 CPU, 1 GB RAM; disk space is what matters). Point a DNS `A` record for `repo.example.com` at its IP address.

Log in once as root, create your user, and give it your SSH key:

```sh
# on the server
useradd -m -G wheel you
passwd you
mkdir -p /var/www/repo.example.com/archlinux
chown -R you: /var/www/repo.example.com
```

```sh
# on your machine
ssh-keygen -t ed25519 -f ~/.ssh/repo-server        # if you don't have a key for it yet
ssh-copy-id -i ~/.ssh/repo-server.pub you@server
```

Add a host entry to `~/.ssh/config` so the scripts don't need the key path:

```
Host repo-server
    HostName <server IP or name>
    User you
    IdentityFile ~/.ssh/repo-server
```

Once key login works, set `PasswordAuthentication no` in the server's `/etc/ssh/sshd_config` and restart sshd.

Your user owns the web folder, so uploads don't need sudo.

## 2. nginx with HTTPS

On a Debian/Ubuntu server (use the equivalent packages elsewhere):

```sh
sudo apt install nginx certbot python3-certbot-nginx rsync
```

`/etc/nginx/sites-available/repo.example.com`:

```nginx
server {
    listen 80;
    listen [::]:80;
    server_name repo.example.com;

    root /var/www/repo.example.com;
    index index.html;

    location /archlinux/ {
        autoindex on;                 # browsable package list
    }

    # databases change on every publish; never let a proxy cache them
    location ~ \.(db|files)(\.tar\.gz)?(\.sig)?$ {
        add_header Cache-Control "no-cache";
    }
}
```

```sh
sudo ln -s /etc/nginx/sites-available/repo.example.com /etc/nginx/sites-enabled/
sudo nginx -t && sudo systemctl reload nginx
sudo certbot --nginx -d repo.example.com        # gets a certificate and adds the HTTPS server block
```

Signatures protect the packages either way, but HTTPS stops anyone on the path from seeing what you install or serving you an old database.

rsync must also be installed on the server, since the upload runs it at both ends.

## 3. Building the database: `repo-add`

From the repo folder:

```sh
cd ~/smdlinux/smdlinux-repo/myrepo_3party/x86_64
repo-add -s -n -R myrepo_3party.db.tar.gz *.pkg.tar.zst
```

- `-s` signs the database with your key (creates `myrepo_3party.db.tar.gz.sig`).
- `-n` only adds packages not already in the database, which is faster.
- `-R` deletes the old package file from the folder when a newer version is added. That's why the build script keeps a copy in `archives/`.

It creates `myrepo_3party.db` and `myrepo_3party.files` as symlinks to the `.tar.gz` files. Not every server setup follows symlinks, so upload with `rsync -L`, which turns them into real files.

To remove a package from the repo:

```sh
repo-remove -s myrepo_3party.db.tar.gz foo
rm foo-*.pkg.tar.zst foo-*.pkg.tar.zst.sig
```

## The upload script

`updaterepo_new.sh` sits in each published `x86_64/` folder and does the database rebuild and upload in one go. A generic version:

```bash
#!/bin/bash
set -euo pipefail

REPO_NAME="myrepo_3party"
REMOTE_USER="you"
REMOTE_HOST="repo-server"                 # Host alias from ~/.ssh/config, or an IP
REMOTE_REPO_PATH="/var/www/repo.example.com/archlinux/$REPO_NAME/x86_64/"

cd "$(dirname "$0")"

shopt -s nullglob
pkgs=(*.pkg.tar.zst)
shopt -u nullglob
(( ${#pkgs[@]} )) || { echo "no packages here"; exit 1; }

# start the database from scratch so it always matches the folder
rm -f "$REPO_NAME".{db,files}{,.sig} "$REPO_NAME".{db,files}.tar.gz{,.sig}

repo-add -s -n -R "$REPO_NAME.db.tar.gz" "${pkgs[@]}"

# repo-add -R removes old packages but leaves their signatures behind
for sig in *.pkg.tar.zst.sig; do
    [[ -f "${sig%.sig}" ]] || rm -f "$sig"
done

# --delete removes anything on the server that isn't here any more
rsync -avL --delete --stats \
    --exclude='updaterepo*.sh' \
    ./ "${REMOTE_USER}@${REMOTE_HOST}:${REMOTE_REPO_PATH}"
```

Make it executable (`chmod +x`) and keep one per repo with its own `REPO_NAME` and `REMOTE_REPO_PATH`. smanager reads the `REMOTE_*` lines from this script to run its dry run, so keep those variable names.

The author's 3party script also uploads the site files and refreshes the package list on the landing page:

```bash
rsync -avL "$SITE_DIR/index.html" "$SITE_DIR/mykey.asc" "${REMOTE_USER}@${REMOTE_HOST}:/var/www/repo.example.com/"
```

### Before you run it

`rsync --delete` makes the server match your folder exactly. If the local folder is half-empty (a wrong path, a botched build), the server loses those packages too. Preview first:

```sh
rsync -avL --delete --dry-run --exclude='updaterepo*.sh' ./ you@repo-server:/var/www/repo.example.com/archlinux/myrepo_3party/x86_64/ | grep deleting
```

smanager's **Publish** always runs this dry run and shows you the list of uploads and deletions before asking for confirmation.

## The landing page

`index.html` at the site root is optional but saves your users (and future you) some time. Put on it:

- your key fingerprint and the `pacman-key` commands,
- the `pacman.conf` lines for each repo,
- a list of packages.

The package list can be generated from the database at publish time. The author's page has two marker comments, and the upload script replaces everything between them:

```html
<!-- PACKAGE_LIST_START -->
<!-- PACKAGE_LIST_END -->
```

```bash
tar -xOf "$REPO_NAME.db.tar.gz" |
  awk '/^%NAME%$/{getline; n=$0} /^%VERSION%$/{getline; print "<li><b>" n "</b> " $0 "</li>"}' |
  sort
```

## Other hosts

Anything that serves static files works: a second folder on an existing web host, a NAS on your LAN (`Server = file:///mnt/nas/...` or HTTP), or object storage. GitHub Releases or GitHub Pages also work for small repos, but each has file size and naming limits, and the rsync-based upload won't work there.
