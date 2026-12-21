#!/usr/bin/env bash
# Invoked only by the protected manual staging job. Never print SSH or registry output.
set -euo pipefail
umask 077
export LC_ALL=C

[[ $# == 1 && ( $1 == preflight || $1 == apply ) ]]
[[ $GITHUB_EVENT_NAME == workflow_dispatch && $GITHUB_RUN_ATTEMPT == 1 ]]
[[ $GITHUB_REPOSITORY == Katsiarynakavaleuskaya/PulsePlate && $GITHUB_REF == refs/heads/main ]]
[[ $GITHUB_REPOSITORY_ID == 1043311030 && $GITHUB_REF_PROTECTED == true ]]
[[ $GITHUB_ACTOR_ID == 169792616 && $GITHUB_ACTOR == Katsiarynakavaleuskaya ]]
[[ $GITHUB_TRIGGERING_ACTOR == "$GITHUB_ACTOR" ]]
[[ $GITHUB_RUN_ID =~ ^[1-9][0-9]*$ && $SOURCE_RUN == 50776573645 ]]
[[ $SSH_USER == pulseplate-ops && $STAGING_DOMAIN == staging.pulseplate.app ]]
[[ $SSH_HOST_STAGING =~ ^[a-zA-Z0-9][a-zA-Z0-9.-]*$ ]]
[[ $SSH_HOST_STAGING_FINGERPRINT =~ ^SHA256:[a-zA-Z0-9+/]{43}$ ]]
[[ $BUNDLE_SHA256 =~ ^[A-Za-z0-9+/]+={0,2}$ && ${#BUNDLE_SHA256} -lt 8192 ]]
for image in "$BACKEND_REF" "$CADDY_REF"; do
    [[ $image =~ ^ghcr\.io/katsiarynakavaleuskaya/pulseplate@sha256:[a-f0-9]{64}$ ]]
done
[[ $BACKEND_REF != "$CADDY_REF" ]]

# Neither credential is inherited by keyscan, ssh, or the diagnostic subprocess.
registry_token=${GHCR_READ_TOKEN-}
identity=${SSH_KEY:?missing staging key}
unset GHCR_READ_TOKEN SSH_KEY
if [[ $1 == apply ]]; then
    [[ -n $registry_token && $registry_token != *$'\n'* && $registry_token != *$'\r'* ]]
else
    [[ -z $registry_token ]]
fi
workspace=$(mktemp -d "${RUNNER_TEMP:?}/staging.XXXXXXXX")
trap 'rm -r -- "$workspace"' EXIT
export HOME="$workspace"
mkdir -m 700 "$HOME/.ssh"
key="$HOME/.ssh/pulseplate_staging_obs1_20260824"
known="$HOME/.ssh/known_hosts_pulseplate_staging_obs1_20260824"
printf '%s\n' "$identity" >"$key"
unset identity
# Accept a single key only after comparing it to the independently provisioned pin.
ssh-keyscan -4 -T 10 -t ed25519 "$SSH_HOST_STAGING" >"$known" 2>/dev/null
[[ $(wc -l <"$known") == 1 ]]
[[ $(ssh-keygen -E sha256 -lf "$known" | awk '{print $2}') == "$SSH_HOST_STAGING_FINGERPRINT" ]]
ssh_args=(-F /dev/null -i "$key" -o BatchMode=yes -o IdentitiesOnly=yes
          -o StrictHostKeyChecking=yes -o UserKnownHostsFile="$known"
          -o GlobalKnownHostsFile=/dev/null -o UpdateHostKeys=no
          -o ClearAllForwardings=yes -o ForwardAgent=no -o ConnectionAttempts=1
          -o ConnectTimeout=10 -o ServerAliveInterval=15 -o ServerAliveCountMax=3
          -T -l pulseplate-ops -- "$SSH_HOST_STAGING")

# No run input is executable shell. Each argument has a closed alphabet above.
remote=$(cat <<'REMOTE'
set -euo pipefail
umask 077
export PATH=/usr/sbin:/usr/bin:/sbin:/bin
exec 8<&0 </dev/null
# Keep the credential stream in the parent until every host check succeeds.
{
[[ $(id -u) == 0 && $(hostname -s) == pulseplate-staging-fra1-01 ]]
[[ $(cat /var/lib/cloud/data/instance-id) == 594869239 ]]
cd /srv/pulseplate-staging
[[ $PWD == "$(pwd -P)" && $(stat -c %u:%g .) == 0:0 ]]
[[ ! -L .attested-digest-deploy-v1 && -f .attested-digest-deploy-v1 ]]
[[ $(stat -c %u:%g:%a:%s:%h .attested-digest-deploy-v1) == 0:0:644:37:1 ]]
[[ $(cat .attested-digest-deploy-v1) == pulseplate-staging-attested-digest-v1 ]]
grep -Fqx 'STAGING_DEPLOY_CONTRACT_VERSION="6"' ./deploy.sh
export STAGING_DOMAIN=staging.pulseplate.app COMPOSE_PROFILES=alerting
backend=$2
caddy=$3
receipt=/var/lib/pulseplate-manual-staging-50776573645
[[ ! -e $receipt && ! -L $receipt ]]
lock=/run/pulseplate-premium-alias-checkpoint/checkpoint.lock
[[ $(realpath "$lock") == "$lock" && -f $lock && $(stat -c %u:%g:%h "$lock") == 0:0:1 ]]
[[ $(stat -c %u:%g:%a "${lock%/*}") == 0:0:700 ]]
exec 9<>"$lock"
flock --nonblock 9
require_window() {
    # Keep the 45-minute apply budget clear of the backup and checkpoint timers.
    local timer next epoch now
    now=$(date -u +%s)
    for timer in pulseplate-postgres-backup pulseplate-premium-alias-checkpoint; do
        systemctl is-active --quiet "$timer.timer"
        [[ $(systemctl show "$timer.service" -p ActiveState --value) == inactive ]]
        next=$(systemctl show "$timer.timer" -p NextElapseUSecRealtime --value)
        [[ -n $next ]]
        epoch=$(date -u -d "$next" +%s)
        (( epoch - now > 3600 ))
    done
}
require_existing_postgres() {
    local pg
    pg=$(docker ps -a --no-trunc -q --filter label=com.docker.compose.project=pulseplate-staging \
        --filter label=com.docker.compose.service=postgres)
    [[ $pg =~ ^[a-f0-9]{64}$ ]]
    [[ $(docker inspect -f '{{.State.Status}} {{.State.Health.Status}}' "$pg") == 'running healthy' ]]
    [[ $(docker inspect -f '{{range .Mounts}}{{if eq .Destination "/var/lib/postgresql/data"}}{{.Type}} {{.Name}} {{.RW}}{{end}}{{end}}' "$pg") \
        == 'volume pulseplate-staging_postgres_data_v5 true' ]]
}
require_monitoring() {
    local am
    am=$(docker ps --no-trunc -q --filter label=com.docker.compose.project=pulseplate-staging \
        --filter label=com.docker.compose.service=alertmanager)
    [[ $am =~ ^[a-f0-9]{64}$ ]]
    [[ $(docker inspect -f '{{.Config.Image}}' "$am") == \
        ghcr.io/katsiarynakavaleuskaya/pulseplate@sha256:d0b41c49b0aae987524941941ae154e99505baf94a75ff842e479dde2b321d96 ]]
    [[ $(docker inspect -f '{{.State.Health.Status}}' "$am") == healthy ]]
    docker exec "$am" /bin/wget -q -T 5 -O /dev/null http://127.0.0.1:9093/-/ready
    docker cp "$am:/etc/alertmanager/alertmanager.yml" - | /usr/bin/python3 -I -B -S -c '
import pathlib, sys, tarfile
expected = pathlib.Path("alertmanager/alertmanager.yml").read_bytes()
with tarfile.open(fileobj=sys.stdin.buffer, mode="r|") as archive:
    member = archive.next()
    if member is None or not member.isfile() or member.size != len(expected):
        sys.exit(1)
    if archive.extractfile(member).read() != expected or archive.next() is not None:
        sys.exit(1)
'
    docker exec "$am" /bin/wget -q -T 5 -O - http://127.0.0.1:9093/api/v2/status |
        /usr/bin/python3 -I -B -S -c '
import json, sys
status = json.load(sys.stdin)
target = "https://github.com/Katsiarynakavaleuskaya/PulsePlate/blob/main/docs/deploy/OPERATIONAL_SIGNALS.md#daily-checkpoint"
if status["versionInfo"]["version"] != "0.34.2" or status["config"]["original"].count(target) != 2:
    sys.exit(1)
'
}
printf %s "$4" | base64 -d | /usr/bin/python3 -I -B -S -c '
import hashlib, pathlib, re, stat, sys
paths = set()
for row in sys.stdin.read().splitlines():
    digest, name = row.split("  ")
    path = pathlib.Path(name)
    if (not re.fullmatch("[a-zA-Z0-9_./-]+", name) or path.is_absolute() or ".." in path.parts
            or path.as_posix() != name
            or path.resolve() != pathlib.Path.cwd() / name or name in paths):
        sys.exit(1)
    for part in (path, *path.parents):
        st = part.lstat()
        if st.st_uid != 0 or st.st_mode & 0o022 or stat.S_ISLNK(st.st_mode):
            sys.exit(1)
    if not path.is_file() or path.stat().st_nlink != 1 or hashlib.sha256(path.read_bytes()).hexdigest() != digest:
        sys.exit(1)
    paths.add(name)
if len(paths) != 25:
    sys.exit(1)
'
/bin/bash ./deploy.sh --preflight-only "$backend" "$caddy" </dev/null 8<&- 9>&-
require_window
require_monitoring
require_existing_postgres
export STAGING_IMAGE_REF="$backend" STAGING_CADDY_IMAGE_REF="$caddy"
PROMETHEUS_RUNTIME_REF=$(/usr/bin/python3 -B scripts/ci/prometheus_source_image.py \
    --operation read-manifest --manifest prometheus/image-manifest.json --field runtime_ref)
export PROMETHEUS_RUNTIME_REF
registry_images=$(docker compose --env-file .env -f docker-compose.staging.yaml --profile '*' config --format json |
    /usr/bin/python3 -I -B -S -c '
import json, re, sys
services = json.load(sys.stdin)["services"]
if any(services[k]["environment"]["FOOD_UPDATE_SCHEDULER_MODE"] != "external" for k in ("app", "worker")):
    sys.exit(1)
images = [services[k]["image"] for k in ("app", "caddy", "postgres", "prometheus", "alertmanager")]
if services["worker"]["image"] != images[0] or len(set(images)) != 5:
    sys.exit(1)
for image in images:
    if not re.fullmatch(r"ghcr\.io/katsiarynakavaleuskaya/pulseplate(?::[\w.-]+)?@sha256:[0-9a-f]{64}", image):
        sys.exit(1)
    print(image)
')
} 8<&-
if [[ $1 == preflight ]]; then exit 0; fi
[[ $1 == apply ]]
# A second dispatch cannot consume this release even after a lost connection.
IFS= read -r GHCR_TOKEN <&8
exec 8<&-
[[ -n $GHCR_TOKEN ]]
# Do not spend the durable receipt on denied access. Use an ephemeral config,
# keep the lock in the parent and leave the original driver checks in place.
(
    auth=$(mktemp -d /run/pulseplate-registry.XXXXXXXX)
    trap 'rm -f -- "$auth/config.json" && rmdir -- "$auth" || exit 1' EXIT
    printf '%s' "$GHCR_TOKEN" |
        timeout --kill-after=5s 30s docker --config "$auth" login ghcr.io \
            -u Katsiarynakavaleuskaya --password-stdin
    count=0
    while IFS= read -r image; do
        timeout --kill-after=5s 30s docker --config "$auth" manifest inspect "$image"
        count=$((count + 1))
    done <<<"$registry_images"
    [[ $count == 5 ]]
) 9>&- >/dev/null 2>&1
require_window
mkdir -m 700 -- "$receipt"
printf '%s\n' "$5" > "$receipt/run-id"
phase=driver
trap 'rc=$?; unset GHCR_TOKEN; printf "%s %s\n" "$phase" "$rc" >"$receipt/host-status"; exit "$rc"' EXIT
record_backup() {
    # The driver emits metadata on stderr and a private path on stdout.
    /usr/bin/python3 -I -B -S -c '
import re, sys
metadata = transitions = 0
valid = True
for line in sys.stdin.buffer:
    if line.startswith(b"Verified PostgreSQL backup metadata: "):
        metadata += 1
        if re.fullmatch(rb"Verified PostgreSQL backup metadata: size=[1-9][0-9]* sha256=[0-9a-f]{64}\n", line):
            sys.stdout.buffer.write(line)
            sys.stdout.buffer.flush()
        else:
            valid = False
    if line.startswith(b"Verified pre-transition backup receipt: "):
        transitions += 1
        if metadata != 1 or not re.fullmatch(rb"Verified pre-transition backup receipt: /mnt/pulseplate-staging-data/backups/pulseplate_[0-9]{8}_[0-9]{6}_[a-zA-Z0-9]+\.dump\n", line):
            valid = False
sys.exit(0 if valid and metadata == transitions == 1 else 1)
'
}
run_driver() {
    local -a statuses
    if GHCR_USER=Katsiarynakavaleuskaya GHCR_TOKEN="$GHCR_TOKEN" \
        /bin/bash ./deploy.sh "$backend" "$caddy" </dev/null 9>&- 2>&1 | record_backup 9>&- >"$receipt/backup"; then
        return 0
    else
        statuses=("${PIPESTATUS[@]}")
        if (( statuses[0] != 0 )); then return "${statuses[0]}"; fi
        phase=receipt
        return "${statuses[1]}"
    fi
}
run_driver
unset GHCR_TOKEN
phase=postflight
require_monitoring
for service in app worker caddy postgres prometheus alertmanager; do
    id=$(docker ps --no-trunc -q --filter label=com.docker.compose.project=pulseplate-staging \
        --filter "label=com.docker.compose.service=$service")
    [[ $id =~ ^[a-f0-9]{64}$ ]]
    [[ $(docker inspect -f '{{.State.Status}}' "$id") == running ]]
    ref=$(docker inspect -f '{{.Config.Image}}' "$id")
    case "$service" in
        app|worker) [[ $ref == "$backend" ]] ;;
        caddy) [[ $ref == "$caddy" ]] ;;
        prometheus) [[ $ref == "$PROMETHEUS_RUNTIME_REF" ]] ;;
    esac
done
date -u +%FT%TZ >"$receipt/driver-completed"
phase=host-complete
REMOTE
)
# Quote the fixed script as one argument to the remote login shell. Only the
# apply call supplies a single opaque line on stdin. It never appears in argv.
# Encode the fixed program and each checked argument at the SSH shell boundary.
invocation=$(python3 -I -S -c 'import shlex,sys; print(shlex.join(sys.argv[1:]))' \
    sudo -n /bin/bash -c "$remote" manual "$1" "$BACKEND_REF" "$CADDY_REF" "$BUNDLE_SHA256" "$GITHUB_RUN_ID")
ssh_args+=("$invocation")
if ! printf '%s\n' "$registry_token" | ssh "${ssh_args[@]}" \
    >"$workspace/host.log" 2>&1; then
    echo "Staging $1 failed or connection lost. Inspect the staging receipt before any recovery." >&2
    exit 1
fi
unset registry_token
if [[ $1 == apply ]]; then
    python3 -B scripts/ops/staging_runtime_diagnostics.py --environment staging --format json \
        >"$workspace/report.json"
    # Store only the finite outcome, never the host body or database metadata.
    jq -ce '{
        complete: (.status == "complete"),
        consistent: (.errors == [] and .unknowns == []),
        database: (.database.tls and .database.database_match and .database.role_match),
        healthy: (.http.ready.code == 200 and .http.health.code == 200)
    }' "$workspace/report.json" >>"${GITHUB_STEP_SUMMARY:?}"
    jq -e '.schema == "pulseplate.staging-runtime-diagnostics.v1"
        and .environment == "staging" and .status == "complete"
        and .errors == [] and .unknowns == [] and .database.tls == true
        and .database.database_match == true and .database.role_match == true
        and .http.ready.code == 200 and .http.health.code == 200' "$workspace/report.json" >/dev/null
    for path in / /health /ready; do
        code=$(curl --disable --proto '=https' --silent --show-error --fail --max-time 15 \
            --output /dev/null --write-out '%{http_code}' "https://staging.pulseplate.app$path")
        [[ $code == 200 ]]
    done
    sha256sum "$workspace/report.json" | cut -d ' ' -f 1
fi
echo "Staging $1 succeeded"
