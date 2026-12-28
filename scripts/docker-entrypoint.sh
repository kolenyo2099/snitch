#!/bin/sh
# Snitch runs as the ordinary user "snitch" (1000). But Docker creates a missing ./data as
# root, and on a server everything often belongs to root. So this starts as root, hands over
# the data directory, the only thing Snitch writes to, and becomes that user for good.
set -eu
[ "$(id -u)" = 0 ] || exec "$@"         # started as somebody else on purpose

as_snitch() { setpriv --reuid=snitch --regid=snitch --init-groups "$@"; }

for path in /data /data/snitch.db /data/settings.yaml /data/artifacts; do
    if [ -e "$path" ] && ! as_snitch test -w "$path"; then
        echo "Handing the data directory over to user 1000, as which Snitch runs."
        chown -R snitch:snitch /data
        break
    fi
done

export HOME=/home/snitch
exec setpriv --reuid=snitch --regid=snitch --init-groups --no-new-privs "$@"
