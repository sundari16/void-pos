#!/bin/sh
# Nightly logical backup of the venue database into /backups (mounted from ./backups).
#
#   BACKUP_AT         local time of day to run, HH:MM (default 03:00, in $TZ)
#   BACKUP_KEEP_DAYS  delete dumps older than this many days (default 14)
#
# Takes one backup on start so a fresh install proves it works, then one a day. A machine
# that was asleep or off at BACKUP_AT backs up as soon as it is back, so a venue that
# shuts down overnight still gets its daily backup. A dump is written under a temporary
# name and renamed when complete, so a crash never leaves a truncated file that looks
# like a good backup. Restore: see docs/self-host.md.
set -eu

AT="${BACKUP_AT:-03:00}"
KEEP_DAYS="${BACKUP_KEEP_DAYS:-14}"
CHECK_SECONDS=300
DIR=/backups
last=0 # when the last good backup was taken (epoch seconds)

backup() {
    stamp=$(date +%Y%m%d-%H%M%S)
    partial="$DIR/.void_pos-$stamp.dump.partial"
    if pg_dump --format=custom --file="$partial"; then
        mv "$partial" "$DIR/void_pos-$stamp.dump"
        last=$(date +%s)
        echo "backup: wrote void_pos-$stamp.dump"
    else
        rm -f "$partial"
        echo "backup: pg_dump failed; will try again in a few minutes" >&2
    fi
    find "$DIR" -maxdepth 1 -name 'void_pos-*.dump' -mtime +"$KEEP_DAYS" -print -delete
}

# True when the most recent BACKUP_AT has passed without a good backup since.
due() {
    now=$(date +%s)
    scheduled=$(date -d "$AT" +%s)
    if [ "$scheduled" -gt "$now" ]; then
        scheduled=$((scheduled - 86400))
    fi
    [ "$last" -lt "$scheduled" ]
}

mkdir -p "$DIR"
backup
while true; do
    sleep "$CHECK_SECONDS"
    if due; then
        backup
    fi
done
