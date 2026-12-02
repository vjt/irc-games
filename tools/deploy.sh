#!/usr/bin/env bash
# Deploy irc-games from this checkout (nowhere) into the convento jail on m42.
#
#   tools/deploy.sh [-n] [-r REF] [SERVICE...]
#
#   -n        dry run: list what would change, touch nothing
#   -r REF    git ref to deploy (default: origin/main, fetched first)
#   SERVICE   rc.d name under deploy/ (e.g. mikebongiorno_duello): its script
#             is installed in the jail, enabled, and (re)started
#
# The jail's /opt/irc-games is a plain copy, not a checkout: only the
# top-level runtime files (*.py, *.json, *.txt) are shipped, each one only
# when it differs from what is live. Nothing is deleted on the jail side.
set -euo pipefail

JAIL=convento
ROOT=/usr/local/bastille/jails/$JAIL/root
DEST=/opt/irc-games
HOST=root@m42

dry=0
ref=origin/main
while getopts nr: opt; do
	case $opt in
	n) dry=1 ;;
	r) ref=$OPTARG ;;
	*) sed -n '4,9p' "$0"; exit 2 ;;
	esac
done
shift $((OPTIND - 1))

cd "$(git rev-parse --show-toplevel)"
git fetch -q origin
sha=$(git rev-parse --short "$ref^{commit}")
for svc in "$@"; do
	git cat-file -e "$sha:deploy/$svc" 2>/dev/null ||
		{ echo "deploy/$svc not in $sha" >&2; exit 1; }
done

stage=$(mktemp -d)
trap 'rm -rf "$stage"' EXIT
git archive "$sha" | tar -x -C "$stage"
cd "$stage"
echo "deploying $ref ($sha) to $HOST:$JAIL$DEST"

# Three trips because root's login shell on m42 is not sh: mktemp, the
# payload, then the installer fed to sh on stdin.
rdir=$(ssh -A "$HOST" mktemp -d)
tar -cf - ./*.py ./*.json ./*.txt "${@/#/deploy/}" |
	ssh -A "$HOST" tar -xf - -C "$rdir"
ssh -A "$HOST" sh -s -- "$dry" "$rdir" "$ROOT" "$DEST" "$JAIL" "$@" <<'INSTALL'
set -eu
DRY=$1 in=$2 ROOT=$3 DEST=$4 JAIL=$5
shift 5
trap 'rm -rf "$in"' EXIT

ship() { # ship SRC DST MODE GROUP
	if [ -f "$2" ] && cmp -s "$1" "$2"; then return; fi
	if [ -f "$2" ]; then echo "  changed $2"; else echo "  new     $2"; fi
	[ "$DRY" = 1 ] || install -o root -g "$4" -m "$3" "$1" "$2"
}

for f in "$in"/*; do
	[ -f "$f" ] && ship "$f" "$ROOT$DEST/${f##*/}" 644 1200
done
for svc in "$@"; do
	ship "$in/deploy/$svc" "$ROOT/usr/local/etc/rc.d/$svc" 755 wheel
	if [ "$DRY" = 1 ]; then echo "  would enable + restart $svc"; continue; fi
	sysrc -f "$ROOT/etc/rc.conf" "${svc}_enable=YES" >/dev/null
	jexec "$JAIL" service "$svc" restart
done
INSTALL
