#!/bin/sh
# Back up everything that matters: the database, the stored imagery and the settings.
# Run it on the host; Snitch can keep running. Credentials in .env are not included.
#
#   ./scripts/backup.sh /path/to/backups
#
# To restore: stop Snitch, move ./data out of the way (a left-over snitch.db-wal would
# damage the restored database), unpack the archive, and put its snitch.db and artifacts/
# into a new ./data and its config.yaml next to docker-compose.yml. Then start Snitch.
set -eu

repo="$(cd "$(dirname "$0")/.." && pwd)"
data="$(cd "${SNITCH_DATA_DIR:-$repo/data}" && pwd)"
dest="${1:?usage: backup.sh <destination-dir>}"
[ -f "$data/snitch.db" ] || { echo "there is no snitch.db in $data" >&2; exit 1; }

mkdir -p "$dest"
dest="$(cd "$dest" && pwd)"
name="snitch-backup-$(date +%Y%m%d-%H%M%S)"
tmp="$(mktemp -d "$dest/.$name.XXXXXX")"
trap 'rm -rf "$tmp"' EXIT
trap 'exit 1' HUP INT TERM
mkdir "$tmp/$name"

# The database first: whatever it refers to is then already on disk.
if command -v sqlite3 >/dev/null 2>&1; then
    sqlite3 "$data/snitch.db" ".backup '$tmp/$name/snitch.db'"
elif command -v python3 >/dev/null 2>&1; then
    python3 -c 'import sqlite3, sys
src, dst = (sqlite3.connect(p) for p in sys.argv[1:])
src.backup(dst)
dst.close()' "$data/snitch.db" "$tmp/$name/snitch.db"
else
    echo "this needs sqlite3 or python3 on the host" >&2
    exit 1
fi
[ ! -d "$data/artifacts" ] || ln -s "$data/artifacts" "$tmp/$name/artifacts"
[ ! -f "$repo/config.yaml" ] || cp "$repo/config.yaml" "$tmp/$name/config.yaml"

# Under its final name only once it is whole. -h packs what the link points at.
tar -chzf "$tmp/$name.tar.gz" -C "$tmp" "$name"
mv "$tmp/$name.tar.gz" "$dest/$name.tar.gz"
echo "$dest/$name.tar.gz"
