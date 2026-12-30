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

# Run the same contract on the runner and behind the pinned host connection.
probe_https() {
    local path
    local -a route=() statuses=()
    PROBE_REASON=INVALID_ROUTE
    case "$1" in
        origin) route=(--resolve staging.pulseplate.app:443:127.0.0.1) ;;
        edge) ;;
        *) return 1 ;;
    esac
    for path in / /health /ready; do
        if curl --disable --noproxy '*' --proto '=https' --silent --max-time 15 \
            --max-filesize 65536 "${route[@]}" --write-out '\n%{http_code} %{content_type}' \
            "https://staging.pulseplate.app$path" |
            /usr/bin/python3 -I -B -S -c '
import json, sys
data = sys.stdin.buffer.read(66001)
body, _, header = data.rpartition(b"\n")
status, _, media = header.partition(b" ")
if status in (b"401", b"403"):
    sys.exit(41)
if status.startswith(b"3"):
    sys.exit(42)
if status == b"503":
    sys.exit(43)
if status != b"200":
    sys.exit(44)
if len(data) > 66000 or len(body) > 65536:
    sys.exit(45)
mime = media.split(b";")[0].strip().lower()
if mime == b"text/html":
    sys.exit(46)
if mime != b"application/json":
    sys.exit(47)

def unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError
    return obj

try:
    doc = json.loads(body.decode("utf-8"), object_pairs_hook=unique)
    json.dumps(doc, allow_nan=False)
except (ValueError, RecursionError):
    sys.exit(48)
if not isinstance(doc, dict):
    sys.exit(49)
if sys.argv[1] == "/":
    sys.exit(0 if doc.get("service") == "pulseplate-api" and doc.get("surface") == "api" else 49)
sys.exit(0 if doc.get("status") == "ok" else 49)
' "$path" 2>/dev/null; then
            continue
        else
            statuses=("${PIPESTATUS[@]}")
        fi
        if (( statuses[0] != 0 )); then
            case "${statuses[0]}" in
                6) PROBE_REASON=DNS ;;
                28) PROBE_REASON=TIMEOUT ;;
                35|51|58|59|60|77|83|90|91) PROBE_REASON=TLS ;;
                63) PROBE_REASON=OVERSIZE ;;
                *) PROBE_REASON=TRANSPORT ;;
            esac
            return "${statuses[0]}"
        fi
        case "${statuses[1]}" in
            41) PROBE_REASON=ACCESS ;;
            42) PROBE_REASON=REDIRECT ;;
            43) PROBE_REASON=HTTP_503 ;;
            44) PROBE_REASON=HTTP_STATUS ;;
            45) PROBE_REASON=OVERSIZE ;;
            46) PROBE_REASON=HTML ;;
            47) PROBE_REASON=CONTENT_TYPE ;;
            48) PROBE_REASON=JSON ;;
            49) PROBE_REASON=API_CONTRACT ;;
            *) PROBE_REASON=CHECK_FAILED ;;
        esac
        return "${statuses[1]}"
    done
    PROBE_REASON=OK
}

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
verify_postgres_registry() {
    # Docker's combined tag@digest lookup cannot attest the tag to child edge.
    # Read both original representations over TLS, without following redirects.
    timeout --kill-after=5s 30s /usr/bin/python3 -I -B -S - "$1/config.json" "$2" <<'PY'
import hashlib, http.client, json, pathlib, re, sys

repo = "katsiarynakavaleuskaya/pulseplate"
index_types = ("application/vnd.oci.image.index.v1+json",
               "application/vnd.docker.distribution.manifest.list.v2+json")
image_types = ("application/vnd.oci.image.manifest.v1+json",
               "application/vnd.docker.distribution.manifest.v2+json")
config_types = ("application/vnd.oci.image.config.v1+json",
                "application/vnd.docker.container.image.v1+json")
limit = 1024 * 1024

def require(condition, reason="PG_INVALID"):
    if not condition:
        raise SystemExit(reason)

def unique(pairs):
    result = dict(pairs)
    require(len(result) == len(pairs))
    return result

def decode(raw):
    obj = json.loads(raw.decode("utf-8"), object_pairs_hook=unique)
    json.dumps(obj, allow_nan=False)
    return obj

def fetch(path, auth, accepted):
    conn = http.client.HTTPSConnection("ghcr.io", timeout=7)
    try:
        conn.request("GET", path, headers={"Authorization": auth, "Accept": ", ".join(accepted)})
        reply = conn.getresponse()
        require(reply.status == 200, "PG_HTTP_STATUS")
        require(reply.headers.get_content_type() in accepted, "PG_CONTENT_TYPE")
        data = reply.read(limit + 1)
        require(0 < len(data) <= limit)
        obj = decode(data)
        if accepted != ("application/json",):
            require(obj["mediaType"] == reply.headers.get_content_type())
            require(type(obj["schemaVersion"]) is int and obj["schemaVersion"] == 2)
        return data, obj
    finally:
        conn.close()

def digest(value):
    return re.fullmatch(r"sha256:[0-9a-f]{64}", value)

def verify(pin, auth, image):
    tag = pin["tag"]
    expected = pin["platform_manifest_digest"]
    require(pin["schema"] == "pulseplate.postgres_pgvector_image_manifest.v1")
    require(pin["repository"] == "ghcr.io/" + repo and pin["platform"] == "linux/amd64")
    require(re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}", tag))
    require(digest(expected) and digest(pin["config_digest"]))
    require(image == pin["runtime_ref"] == pin["repository"] + ":" + tag + "@" + expected,
            "PG_RUNTIME_REF")
    require(re.fullmatch(r"[A-Za-z0-9+/]+=*", auth))
    _, issued = fetch("/token?service=ghcr.io&scope=repository:" + repo + ":pull",
                      "Basic " + auth, ("application/json",))
    token = issued["token"]
    require(isinstance(token, str) and token and token.isprintable())
    bearer = "Bearer " + token
    stem = "/v2/" + repo + "/manifests/"
    _, index = fetch(stem + tag, bearer, index_types)
    require(isinstance(index["manifests"], list))
    matches = []
    for item in index["manifests"]:
        platform = item["platform"]
        require(digest(item["digest"]) and type(item["size"]) is int and item["size"] > 0)
        require(item["mediaType"] in image_types)
        if platform == {"os": "unknown", "architecture": "unknown"}:
            meta = item["annotations"]
            require(meta["vnd.docker.reference.type"] == "attestation-manifest")
            require(meta["vnd.docker.reference.digest"] == expected and item["digest"] != expected,
                    "PG_ATTESTATION")
            continue
        require(platform == {"os": "linux", "architecture": "amd64"}, "PG_PLATFORM")
        matches.append(item)
    require(len(matches) == 1, "PG_PLATFORM_COUNT")
    require(matches[0]["digest"] == expected, "PG_PLATFORM_DIGEST")
    selected = matches[0]
    raw, child = fetch(stem + expected, bearer, image_types)
    require(len(raw) == selected["size"], "PG_CHILD_SIZE")
    require("sha256:" + hashlib.sha256(raw).hexdigest() == expected, "PG_CHILD_DIGEST")
    require(child["mediaType"] == selected["mediaType"] and isinstance(child["layers"], list))
    config = child["config"]
    require(config["mediaType"] == config_types[image_types.index(child["mediaType"])])
    require(type(config["size"]) is int and config["size"] > 0)
    require(config["digest"] == pin["config_digest"], "PG_CONFIG_DIGEST")

pin = decode(pathlib.Path("postgres-pgvector/image-manifest.json").read_bytes())
auth = decode(pathlib.Path(sys.argv[1]).read_bytes())["auths"]["ghcr.io"]["auth"]
try:
    verify(pin, auth, sys.argv[2])
except TimeoutError:
    sys.exit("PG_TIMEOUT")
PY
}
PROMETHEUS_RUNTIME_REF=$(/usr/bin/python3 -B scripts/ci/prometheus_source_image.py \
    --operation read-manifest --manifest "/srv/pulseplate-staging/prometheus/image-manifest.json" --field runtime_ref)
export PROMETHEUS_RUNTIME_REF
registry_images=$(docker compose --env-file .env -f docker-compose.staging.yaml --profile '*' config --format json |
    /usr/bin/python3 -I -B -S -c '
import json, os, pathlib, re, sys
services = json.load(sys.stdin)["services"]
pg = json.loads(pathlib.Path("postgres-pgvector/image-manifest.json").read_text())
expected = {
    "app": os.environ["STAGING_IMAGE_REF"],
    "worker": os.environ["STAGING_IMAGE_REF"],
    "caddy": os.environ["STAGING_CADDY_IMAGE_REF"],
    "postgres": pg["runtime_ref"],
    "prometheus": os.environ["PROMETHEUS_RUNTIME_REF"],
    "alertmanager": "ghcr.io/katsiarynakavaleuskaya/pulseplate@sha256:d0b41c49b0aae987524941941ae154e99505baf94a75ff842e479dde2b321d96",
}
if set(services) != set(expected):
    sys.exit("COMPOSE_ROLES")
if {key: svc.get("image") for key, svc in services.items()} != expected:
    sys.exit("COMPOSE_ROLE_IMAGE")
if pg["platform"] != "linux/amd64" or services["postgres"]["platform"] != pg["platform"]:
    sys.exit("COMPOSE_PG_PLATFORM")
if pg["runtime_ref"] != pg["repository"] + ":" + pg["tag"] + "@" + pg["platform_manifest_digest"]:
    sys.exit("COMPOSE_PG_REF")
if any(services[k]["environment"]["FOOD_UPDATE_SCHEDULER_MODE"] != "external" for k in ("app", "worker")):
    sys.exit("COMPOSE_SCHEDULER")
images = [services[k]["image"] for k in ("app", "caddy", "postgres", "prometheus", "alertmanager")]
if services["worker"]["image"] != images[0] or len(set(images)) != 5:
    sys.exit("COMPOSE_UNIQUE_IMAGES")
for image in images:
    if not re.fullmatch(r"ghcr\.io/katsiarynakavaleuskaya/pulseplate(?::[\w.-]+)?@sha256:[0-9a-f]{64}", image):
        sys.exit("COMPOSE_IMAGE_SYNTAX")
    print(image)
')
selected_refs=()
while IFS= read -r ref; do
    selected_refs+=("$ref")
done <<<"$registry_images"
[[ ${#selected_refs[@]} == 5 ]]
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
        if (( count == 2 )); then
            verify_postgres_registry "$auth" "$image"
        else
            timeout --kill-after=5s 30s docker --config "$auth" manifest inspect "$image"
        fi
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
        postgres) [[ $ref == "${selected_refs[2]}" ]] ;;
        alertmanager) [[ $ref == "${selected_refs[4]}" ]] ;;
    esac
done
phase=origin
probe_https origin 9>&- || {
    rc=$?
    phase="origin-$PROBE_REASON"
    exit "$rc"
}
date -u +%FT%TZ >"$receipt/driver-completed"
phase=host-complete
REMOTE
)
remote="$(declare -f probe_https)"$'\n'"$remote"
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
    echo 'Staging origin verified' >> "$GITHUB_STEP_SUMMARY"
    probe_https edge || {
        rc=$?
        printf 'HOLD: edge %s (exit %d). Do not replay apply.\n' "$PROBE_REASON" "$rc" \
            >> "$GITHUB_STEP_SUMMARY"
        exit "$rc"
    }
    sha256sum "$workspace/report.json" | cut -d ' ' -f 1
fi
echo "Staging $1 succeeded"
