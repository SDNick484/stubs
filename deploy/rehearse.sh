#!/bin/sh
# CI: rehearse ha-deploy's release mode against this repo, with the real deployer, in a
# throwaway Alpine container of the deploy host's release.
#
#   docker run --rm -v "$PWD":/src:ro alpine:3.24 sh /src/deploy/rehearse.sh
#
# It installs ha-deploy (pinned below), then:
#   0. builds the one-file installer and runs it (the plain install), puts a marker in the settings
#      and in the data, and runs it again over them; /healthz reports the commit under test (A), both
#      root cron jobs run, and stubs-mcp answers from /opt/stubs
#   1. adopts the running install into release mode at A, the commit /healthz reports: the build
#      runs unprivileged, the service restarts from /opt/stubs/current, the markers survive, and
#      stubs-mcp answers from releases/A
#   2. deploys a second commit (B): /healthz reports B, and stubs-mcp answers from releases/B
#   3. deploys a commit that cannot start (C) and sees the deployer put B back by itself
#   4. removes what the plain install left in /opt/stubs: the app and stubs-mcp restart, and the
#      cron jobs run, without it; then runs the installer again, over a stubs-mcp init script from
#      before release mode, and checks that it left the releases and the app alone and put
#      stubs-mcp back on the current release
# After every step both cron jobs must be the installer's copies, unchanged.
# Prints "ALL OK" last. It tests the commit that is checked out (HEAD), not uncommitted changes, so
# /src must be a full, plain clone (a git worktree keeps its history outside itself).
#
# stubs-mcp is the real service here: the installer builds its venv from PyPI, and it is given
# made-up Access settings, enough for it to start. "Answers" means its /healthz says ok, which it
# does only while it reaches Stubs, and its endpoint refuses a caller without an Access token.
# What this cannot show: OpenRC as PID 1, the real network, a tool call through Cloudflare Access,
# and the real settings and data.
set -eu

# The ha-deploy commit this was written against (0.7.2 or later: it leaves a hand-installed cron job
# named `<id>-*`, such as this app's nightly backup, alone). Bump it with the contract.
HA_DEPLOY_REPO=https://github.com/SDNick484/ha-deploy
HA_DEPLOY_SHA=0937d9738b5f4f50d03361e2a17309cc462715c3

ID=stubs
REPO=SDNick484/stubs
SERVICE=stubs
SVC_USER=stubs
DEST=/opt/stubs
CONF=/etc/conf.d/stubs
DATA=/var/lib/stubs
APP=http://127.0.0.1:8773
HEALTH=$APP/healthz
CHECKOUT=/srv/apps/stubs
ORIGIN=/srv/origin/stubs.git
WORK=/srv/origin/work
STATE=/var/lib/ha-deploy-status/$ID.json
MCP=http://127.0.0.1:8774
MCP_USER=stubs-mcp
MCP_LOG=/var/log/stubs-mcp.log
WATCH_LOG=/var/log/stubs-watch.log
# The root cron jobs the installer installs, as "<period>/<name>"; each is a copy of ops/<name>.
CRON_JOBS="daily/stubs-backup hourly/stubs-watch"

step() { printf '\n==== %s\n' "$*"; }
dump() {
	# shellcheck disable=SC2012  # newest two by mtime; the deployer names these logs
	for f in $(ls -t /var/log/ha-deploy/$ID/*.log 2>/dev/null | head -n 2); do
		printf '\n---- %s\n' "$f"; tail -n 60 "$f"
	done
	for f in /var/log/stubs.log $MCP_LOG /var/log/stubs-backup.log $WATCH_LOG; do
		[ -f "$f" ] && { printf '\n---- %s\n' "$f"; tail -n 30 "$f"; }
	done
	[ -f "$STATE" ] && { printf '\n---- %s\n' "$STATE"; cat "$STATE"; }
	return 0
}
fail() {
	printf '\nFAIL: %s\n' "$*" >&2
	echo "::error title=Release rehearsal failed::$*"
	dump
	exit 1
}
ok() { printf 'ok: %s\n' "$*"; }
as_deploy() { su -s /bin/sh deploy -c "cd / && $*"; }
git_deploy() { as_deploy "git -c user.name=Rehearsal -c user.email=rehearsal@example.com $*"; }
health_commit() {
	curl -s -m 5 "$HEALTH" 2>/dev/null |
		python3 -c 'import json, sys; print(json.load(sys.stdin).get("commit") or "")' 2>/dev/null || true
}
wait_commit() {
	for _ in $(seq 100); do [ "$(health_commit)" = "$1" ] && return 0; sleep 0.2; done
	return 1
}
state() { python3 -c 'import json, sys; print(eval(sys.argv[2], {"s": json.load(open(sys.argv[1]))}))' "$STATE" "$1"; }
# The app and stubs-mcp have the same command line in every release, so what tells the releases
# apart is the directory the process runs in (current resolved to a release when it started).
# pid_of REGEX, matched against the whole command line from /proc: busybox ps cuts long ones
# short. The supervisors' own command lines hold the same arguments, so anchor on the interpreter.
pid_of() {
	for d in /proc/[0-9]*; do
		if tr '\0' ' ' <"$d/cmdline" 2>/dev/null | grep -q "$1"; then echo "${d#/proc/}"; return 0; fi
	done
	return 0
}
server_pid() { pid_of '^[^ ]*python[^ ]* .*gunicorn.* app:app'; }
mcp_pid() { pid_of '^/opt/stubs-mcp/venv/bin/python [^ ]*/mcp_http\.py'; }
# cwd_of USER PID: read as the service user, because without CAP_SYS_PTRACE root may not read
# another user's /proc/<pid>/cwd.
cwd_of() { [ -z "$2" ] || su-exec "$1" readlink "/proc/$2/cwd" 2>/dev/null || true; }
# The value of gunicorn's --chdir argument.
server_chdir() {
	pid=$(server_pid)
	[ -z "$pid" ] || tr '\0' '\n' <"/proc/$pid/cmdline" | sed -n '/^--chdir$/{n;p;q;}'
}
runs_from() {   # runs_from CHDIR CWD
	[ "$(server_chdir)" = "$1" ] && [ "$(cwd_of $SVC_USER "$(server_pid)")" = "$2" ]
}
where() { echo "--chdir '$(server_chdir)' in '$(cwd_of $SVC_USER "$(server_pid)")'"; }
mcp_script() {
	pid=$(mcp_pid)
	[ -z "$pid" ] || tr '\0' '\n' <"/proc/$pid/cmdline" | sed -n 2p
}
mcp_where() { echo "'$(mcp_script)' in '$(cwd_of $MCP_USER "$(mcp_pid)")'"; }
# mcp_answers FILE DIRECTORY: stubs-mcp runs FILE in DIRECTORY, is healthy, and refuses a stranger.
mcp_answers() {
	for _ in $(seq 100); do
		if [ "$(mcp_where)" = "'$1' in '$2'" ] && curl -s -m 5 $MCP/healthz 2>/dev/null | grep -q '"ok"'; then
			[ "$(curl -s -m 5 -o /dev/null -w '%{http_code}' -X POST -H 'content-type: application/json' \
				-d '{"jsonrpc":"2.0","id":1,"method":"tools/list"}' $MCP/stubs/mcp)" = 403 ]
			return
		fi
		sleep 0.2
	done
	return 1
}
read_api() { curl -s -m 5 -H 'X-API-Key: rehearsal-read' "$APP$1"; }
markers() {
	grep -q '^# rehearsal marker$' $CONF || fail "$1 lost the marker in $CONF"
	[ "$(cat $DATA/marker)" = marker ] || fail "$1 lost the marker in $DATA"
	[ "$(cat $DATA/images/marker)" = marker ] || fail "$1 lost the marker in $DATA/images"
	# a row in the database, read with a key from the settings: both reach the app that is running
	read_api /admin/api/people | grep -q '"Marker"' || fail "$1 lost the marker in the database, or the read key"
}
# The backup and the concert watch need root, so they are not in the manifest: they are the
# installer's copies, and nothing the deployer does may remove or change them.
cron_jobs() {
	for j in $CRON_JOBS; do
		cmp -s "/etc/periodic/$j" "/src/ops/${j#*/}" || fail "$1 removed or changed /etc/periodic/$j"
		[ -x "/etc/periodic/$j" ] || fail "$1 left /etc/periodic/$j not executable"
	done
}
# Run each cron job once, as cron would, and check what it did.
run_jobs() {
	rm -rf /var/backups/stubs $WATCH_LOG
	/etc/periodic/daily/stubs-backup || fail "stubs-backup failed $1"
	ls /var/backups/stubs/*/stubs.db.gz >/dev/null 2>&1 || fail "stubs-backup wrote no copy $1"
	/etc/periodic/hourly/stubs-watch || fail "stubs-watch failed $1"
	grep -q 'stubs-watch: ok .*checked' $WATCH_LOG || fail "stubs-watch got no answer from the app $1"
}
# What is in /opt/stubs, as one line: "current releases " once the plain install's files are gone.
dest_holds() { find $DEST -mindepth 1 -maxdepth 1 | sed "s#^$DEST/##" | sort | tr '\n' ' '; }
# Everything about the releases that the installer must not change.
releases_print() {
	readlink $DEST/current
	find $DEST/releases -exec stat -c '%n %F %s %Y %a %U:%G' {} + | sort
}
uptime_s() { cut -d' ' -f1 /proc/uptime; }

step "What the host already has: OpenRC, git, curl"
apk add --no-cache openrc git curl su-exec python3 >/dev/null
# OpenRC in a container: it needs to believe it has booted, and that the network (which the
# service `need`s) is provided by the host
printf 'rc_sys="docker"\nrc_provide="loopback net"\n' >>/etc/rc.conf
mkdir -p /run/openrc && touch /run/openrc/softlevel

step "ha-deploy at ${HA_DEPLOY_SHA%"${HA_DEPLOY_SHA#???????}"}"
git clone -q "$HA_DEPLOY_REPO" /tmp/ha-deploy
git -C /tmp/ha-deploy -c advice.detachedHead=false checkout -q "$HA_DEPLOY_SHA"
sh /tmp/ha-deploy/install.sh >/tmp/ha-deploy-install.log 2>&1 || { cat /tmp/ha-deploy-install.log; fail "ha-deploy's install.sh failed"; }

step "The repo: A is the commit under test, B is a good change, C cannot start"
A=$(git -c safe.directory=/src -C /src rev-parse HEAD) || fail "/src is not a plain clone"
[ ! -f /src/.git/shallow ] || fail "/src is a shallow clone, which root's git fetch refuses: clone it in full"
install -d -o deploy -g deploy /srv/origin /srv/apps
git -c safe.directory='*' clone -q --bare file:///src "$ORIGIN"
chown -R deploy:deploy "$ORIGIN"
# The deployer's root helper fetches the commit it builds from GitHub by itself. In this container
# the one repository URL it asks is answered by the origin above; /etc/gitconfig is the place
# ha-deploy documents for such a rule (hadeploy/mirror.py).
cat >/etc/gitconfig <<GIT
[url "file://$ORIGIN"]
	insteadOf = https://github.com/$REPO.git
[safe]
	directory = $ORIGIN
GIT
git_deploy "clone -q $ORIGIN $WORK"
git_deploy "-C $WORK checkout -q -B main $A"
as_deploy "echo '# rehearsal: release B' >>$WORK/app.py"
git_deploy "-C $WORK commit -q -am B"
B=$(as_deploy "git -C $WORK rev-parse HEAD")
as_deploy "echo 'raise SystemExit(\"rehearsal: release C cannot start\")' >$WORK/app.py"
git_deploy "-C $WORK commit -q -am C"
C=$(as_deploy "git -C $WORK rev-parse HEAD")
git_deploy "-C $WORK push -q -f $ORIGIN $A:refs/heads/main"
git_deploy "clone -q -b main $ORIGIN $CHECKOUT"
echo "A=$A B=$B C=$C"

step "0. the plain install (dist/setup-stubs.sh), and again over a marker in the settings and in the data"
git -c safe.directory='*' clone -q file:///src /tmp/app   # the installer is built into dist/, and /src is read-only
git -C /tmp/app -c advice.detachedHead=false checkout -q "$A"
sh /tmp/app/installer/build.sh
sh /tmp/app/dist/setup-stubs.sh >/tmp/setup-0.log 2>&1 || { cat /tmp/setup-0.log; fail "the installer failed"; }
wait_commit "$A" || fail "the plain install does not report A on $HEALTH ('$(health_commit)')"
echo '# rehearsal marker' >>$CONF
# made-up settings: the two keys, what stubs-mcp wants before it starts, and a push address (never
# used: nothing is watched) without which stubs-watch does not ask the app anything
for kv in STUBS_API_KEY=rehearsal-write STUBS_READ_KEY=rehearsal-read CF_TEAM_DOMAIN=rehearsal.cloudflareaccess.com \
	CF_ACCESS_AUD=rehearsal MCP_PUBLIC_HOSTS=mcp.example.com WATCH_NOTIFY_URL=http://127.0.0.1:9/rehearsal; do
	grep -q "^${kv%%=*}=''\$" $CONF || fail "$CONF has no empty ${kv%%=*}"
	sed -i "s#^${kv%%=*}=''\$#${kv%%=*}='${kv#*=}'#" $CONF
done
su-exec $SVC_USER sh -c "echo marker >$DATA/marker && echo marker >$DATA/images/marker"
rc-service $SERVICE restart >/dev/null 2>&1
wait_commit "$A" || fail "the plain install did not come back after a restart"
curl -s -m 5 -H 'X-API-Key: rehearsal-write' -H 'content-type: application/json' -d '{"name": "Marker"}' \
	$APP/admin/api/people | grep -q '"Marker"' || fail "could not write a marker to the database"
sh /tmp/app/dist/setup-stubs.sh >/tmp/setup-0b.log 2>&1 || { cat /tmp/setup-0b.log; fail "the installer failed over its own install"; }
wait_commit "$A" || fail "the second plain install does not report A on $HEALTH ('$(health_commit)')"
markers "the installer"
runs_from $DEST $DEST || fail "the plain install runs gunicorn with $(where)"
cmp -s /etc/init.d/$SERVICE /src/deploy/stubs.initd || fail "/etc/init.d/$SERVICE is not deploy/stubs.initd"
mcp_answers $DEST/mcp_http.py $DEST || { tail -n 20 /tmp/setup-0b.log; fail "after the plain install stubs-mcp runs $(mcp_where), or does not answer"; }
# A host that was installed before this change has the installer's older init script, which
# differs from the tracked one: adoption has to replace it.
echo '# rehearsal: an older init script' >>/etc/init.d/$SERVICE
cron_jobs "the installer"
run_jobs "after the plain install"
ok "the installer's service runs from $DEST and reports A; the cron jobs run; stubs-mcp answers from $DEST"

step "1. adopt at A, over the running plain install"
cat >/etc/ha-deploy/projects.conf <<REG
$ID name="Stubs" mode=release repo=$REPO src=$CHECKOUT dest=$DEST service=$SERVICE user=$SVC_USER health=$HEALTH checks="release"
REG
/opt/ha-deploy/bin/ha-deploy-root sync-doas
as_deploy "ha-deploy manifest-check $CHECKOUT/deploy/app.toml" || fail "deploy/app.toml is not a valid manifest"
as_deploy "ha-deploy manifest-check $CHECKOUT/deploy/app.toml --project $ID" || fail "deploy/app.toml is outside the registry pins"
# no --sha: it reads the commit the plain install reports
as_deploy "ha-deploy adopt $ID" >/tmp/adopt.log 2>&1 || { cat /tmp/adopt.log; fail "adopt failed"; }
cat /tmp/adopt.log
grep -q "as deploy-build-$ID: sh deploy/build.sh" /tmp/adopt.log || fail "the build did not run as deploy-build-$ID"
wait_commit "$A" || fail "health reports '$(health_commit)' after adopt, expected A"
[ "$(readlink -f $DEST/current)" = "$DEST/releases/$A" ] || fail "current points at $(readlink -f $DEST/current)"
runs_from $DEST/current "$DEST/releases/$A" || fail "after adopt gunicorn runs with $(where)"
[ "$(state 's["result"]')" = adopted ] || fail "state file result is $(state 's["result"]')"
markers adopt
cron_jobs adopt
[ "$(sed -n 1p $DEST/current/COMMIT)" = "$A" ] || fail "COMMIT in the release is not A"
for f in app.py mcp_http.py mcp_server.py mcp_remote.py requirements-mcp.txt static/js/main.js; do
	[ -f "$DEST/current/$f" ] || fail "the release has no $f"
done
cmp -s /etc/init.d/$SERVICE $DEST/current/deploy/stubs.initd || fail "adopt did not install the release's init script"
[ -e /etc/runlevels/default/$SERVICE ] || fail "$SERVICE is not in the default runlevel after adopt"
# stubs-mcp is not in the manifest, but it needs stubs, so OpenRC restarted it with the app
mcp_answers $DEST/current/mcp_http.py "$DEST/releases/$A" || fail "after adopt stubs-mcp runs $(mcp_where), or does not answer"
ok "adopted: the service runs releases/A, health reports A, the markers survive, and stubs-mcp answers from releases/A"

step "2. deploy B"
git_deploy "-C $WORK push -q $ORIGIN $B:refs/heads/main"
as_deploy "ha-deploy run $ID deploy" >/dev/null || fail "deploy of B failed"
wait_commit "$B" || fail "health reports '$(health_commit)', expected B"
runs_from $DEST/current "$DEST/releases/$B" || fail "after B gunicorn runs with $(where)"
[ "$(state '(s["result"], s["running"], s["previous"])')" = "('deployed', '$B', '$A')" ] || fail "state file after B: $(state 's')"
loose=$(find $DEST/releases $DEST/current ! -type l \( ! -user root -o -perm -0020 -o -perm -0002 \) | head -n 5)
[ -z "$loose" ] || fail "not root-owned, or writable by others, in a release: $loose"
markers "the deploy of B"
cron_jobs "the deploy of B"
mcp_answers $DEST/current/mcp_http.py "$DEST/releases/$B" || fail "after the deploy of B stubs-mcp runs $(mcp_where), or does not answer"
ok "deployed B: health reports B from releases/B, and stubs-mcp answers from releases/B"

step "3. deploy C, which cannot start: the deployer must put B back"
git_deploy "-C $WORK push -q $ORIGIN $C:refs/heads/main"
if as_deploy "ha-deploy run $ID deploy" >/dev/null; then fail "deploy of C reported success"; fi
wait_commit "$B" || fail "health reports '$(health_commit)' after the rollback, expected B"
runs_from $DEST/current "$DEST/releases/$B" || fail "after the rollback gunicorn runs with $(where)"
[ "$(state 's["result"]')" = rolled_back ] || fail "state file result is $(state 's["result"]')"
[ "$(state '"'"$C"'" in s["bad"]')" = True ] || fail "C is not on the state file's bad list"
markers "the rollback"
cron_jobs "the rollback"
# Not checked, only shown: the deployer restarts the services in the manifest, and stubs-mcp is not
# one. After a rollback it is stopped, or still running the release that failed (which of the two
# differs from run to run), until someone restarts it.
echo "note: after the rollback stubs-mcp runs $(mcp_where)"
rc-service stubs-mcp restart >/dev/null 2>&1 || fail "stubs-mcp did not restart after the rollback"
mcp_answers $DEST/current/mcp_http.py "$DEST/releases/$B" || fail "after the rollback and a restart stubs-mcp runs $(mcp_where), or does not answer"
ok "C was rolled back: health reports B, C is marked bad, the markers survive, and stubs-mcp restarts onto releases/B"

step "4. without what the plain install left in $DEST: a restart, the cron jobs, and then the installer again"
find $DEST -mindepth 1 -maxdepth 1 ! -name releases ! -name current -exec rm -rf {} +
[ "$(dest_holds)" = "current releases " ] || fail "$DEST holds: $(dest_holds)"
rc-service $SERVICE stop >/dev/null 2>&1
t0=$(uptime_s)
rc-service $SERVICE start >/dev/null 2>&1
wait_commit "$B" || fail "after a restart health reports '$(health_commit)', expected B"
echo "cold start: $(echo "$t0 $(uptime_s)" | awk '{ printf "%.1f", $2 - $1 }') s until /healthz answered (health_timeout_s is $(sed -n 's/^health_timeout_s = //p' $DEST/current/.ha-deploy/app.toml))"
runs_from $DEST/current "$DEST/releases/$B" || fail "after a restart gunicorn runs with $(where)"
rc-service stubs-mcp restart >/dev/null 2>&1 || fail "stubs-mcp did not restart"
mcp_answers $DEST/current/mcp_http.py "$DEST/releases/$B" || fail "without the leftovers stubs-mcp runs $(mcp_where), or does not answer"
markers "removing the leftovers"
cron_jobs "removing the leftovers"
run_jobs "without the leftovers"
ok "the service, stubs-mcp, and the cron jobs need only $DEST/current"

# An installer from before release mode wrote a stubs-mcp init script that names /opt/stubs itself.
cp /etc/init.d/stubs-mcp /tmp/stubs-mcp.initd
# shellcheck disable=SC2016  # the init script's own variable, not this shell's
sed -i 's#${stubs_dir}#/opt/stubs#g' /etc/init.d/stubs-mcp
grep -q '^command_args="/opt/stubs/mcp_http.py"$' /etc/init.d/stubs-mcp || fail "could not write the older stubs-mcp init script"
before=$(releases_print)
pid=$(server_pid)
sh /tmp/app/dist/setup-stubs.sh >/tmp/setup-4.log 2>&1 || { cat /tmp/setup-4.log; fail "the installer failed on an adopted host"; }
grep -q 'deployed by ha-deploy' /tmp/setup-4.log || { cat /tmp/setup-4.log; fail "the installer did not say the app is deployed by ha-deploy"; }
[ "$(releases_print)" = "$before" ] || fail "the installer changed $DEST/releases or $DEST/current"
[ "$(dest_holds)" = "current releases " ] || fail "the installer unpacked into $DEST: $(dest_holds)"
[ ! -e $DEST.new ] && [ ! -e $DEST.old ] || fail "the installer left $DEST.new or $DEST.old"
cmp -s /etc/init.d/$SERVICE $DEST/current/deploy/stubs.initd || fail "the installer replaced the init script"
[ "$(server_pid)" = "$pid" ] || fail "the installer restarted the service"
cmp -s /etc/init.d/stubs-mcp /tmp/stubs-mcp.initd || fail "the installer did not update the stubs-mcp init script"
mcp_answers $DEST/current/mcp_http.py "$DEST/releases/$B" || { tail -n 20 /tmp/setup-4.log; fail "after the installer stubs-mcp runs $(mcp_where), or does not answer"; }
wait_commit "$B" || fail "after the installer health reports '$(health_commit)', expected B"
markers "the installer, on an adopted host,"
cron_jobs "the installer, on an adopted host,"
ok "the installer left the releases, the init script, and the running service alone, and stubs-mcp answers from releases/B"

rc-service stubs-mcp stop >/dev/null 2>&1 || true
rc-service $SERVICE stop >/dev/null
printf '\nALL OK\n'
