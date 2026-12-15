#!/usr/bin/env bash
set -euo pipefail
umask 077

# prepare/build accept an optional directory containing the five retained Alpine APKs.
# materialize reopens an existing canonical archive without starting Docker.
if [[ $# -lt 2 || $# -gt 3 || $2 != /* ]]; then
  echo "usage: produce.sh prepare|build FRESH_ABSOLUTE_DIR [APK_DIR] | materialize FRESH_ABSOLUTE_DIR ARCHIVE" >&2
  exit 2
fi
mode=$1
case "$mode" in
  prepare|build) ;;
  materialize) [[ $# == 3 ]] || { echo "expected retained OCI archive" >&2; exit 2; } ;;
  *) echo "unknown compiler operation: $mode" >&2; exit 2 ;;
esac
source_dir=$(cd -P -- "$(dirname -- "$0")" && pwd)
destination=$2
retained=${3-}
# Resolve optional relative inputs before changing working directories.
if [[ -n "$retained" && "$retained" != /* ]]; then retained="$PWD/$retained"; fi
mkdir -- "$destination"
cd -P -- "$destination"
out=$PWD
verify_file() {
  local digest=$1 path=$2
  printf '%s  %s\n' "$digest" "$path" | sha256sum -c -
}

archive_sha=7d8fb4fc70f2c8252e5d935efed7a0e889fb8129ed62601a3ce6b555c9e76f75
manifest_sha=b07c4ffeb19edb75ab2d5e367aaa288abae4d7735cfe6f171d2f06166bee6bb3
config_sha=34870505a15069ffdbff5ec7e2a4c68bf2af439dd99265d00dc27e48d35d7e59
go_layer=6dbc954da649613d4c282586205a0e44ab2d9d17be5dfde8d18d13f7461fad21

materialize() {
  # Check the complete, previously inspected archive before extracting any member.
  verify_file "$archive_sha" compiler.partial.tar
  mkdir layout
  tar -xf compiler.partial.tar -C layout oci-layout index.json blobs
  verify_file "$manifest_sha" "layout/blobs/sha256/$manifest_sha"
  verify_file "$config_sha" "layout/blobs/sha256/$config_sha"
  jq -e --arg digest "sha256:$manifest_sha" \
    '.manifests | length == 1 and .[0].digest == $digest and .[0].platform == {"os":"linux","architecture":"amd64"}' \
    layout/index.json >/dev/null
  jq -e --arg config "sha256:$config_sha" \
    '.config.digest == $config and (.layers | length == 6)' "layout/blobs/sha256/$manifest_sha" >/dev/null
  tar -xzOf "layout/blobs/sha256/$go_layer" usr/local/go/bin/go | sha256sum > go.sha256
  grep -Fx '95499375c24b610cdc9e3684cec920174ec4c4f3f66d35b4332107f0f7d3d27d  -' go.sha256
  mv compiler.partial.tar compiler.oci.tar
}

if [[ "$mode" == materialize ]]; then
  [[ -f "$retained" && ! -L "$retained" && $(wc -c < "$retained") -eq 74647552 ]] || {
    echo "expected a regular 74647552-byte compiler archive" >&2; exit 1;
  }
  cp -- "$retained" compiler.partial.tar
  materialize
  exit 0
fi

mkdir -p context/repo/x86_64
install -m 0644 "$source_dir"/{Dockerfile,repair.sh,payload.pinned} context
repo=https://dl-cdn.alpinelinux.org/alpine/v3.23/main/x86_64
if [[ -n "$retained" && ( ! -d "$retained" || -L "$retained" ) ]]; then
  echo "expected regular retained APK input directory" >&2; exit 1
fi
while read -r digest name; do
  target="context/repo/x86_64/$name"
  if [[ -n "$retained" ]]; then
    [[ -f "$retained/$name" && ! -L "$retained/$name" ]] || {
      echo "missing regular retained compiler input: $name" >&2; exit 1;
    }
    install -m 0644 "$retained/$name" "$target"
  else
    /usr/bin/env -i PATH=/usr/bin:/bin /usr/bin/curl --disable --fail --silent --show-error \
      --proto '=https' --tlsv1.2 --max-time 45 --max-filesize 2097152 --output "$target" "$repo/$name"
  fi
  verify_file "$digest" "$target"
done < context/payload.pinned
if [[ "$mode" == prepare ]]; then exit 0; fi

# The qualified build has no registry write, engine load or tag on the host daemon.
# The empty private client config excludes any runner registry credentials.
private=$(mktemp -d "$out/.compiler-client.XXXXXXXX")
mkdir "$private/docker"
builder="pp-caddy-compiler-${private##*.}"
builder=$(printf '%s' "$builder" | tr '[:upper:]' '[:lower:]')
owned=0
client() {
  env -i PATH="$PATH" HOME="$private" DOCKER_CONFIG="$private/docker" \
    timeout --kill-after=10s "$1" docker "${@:2}"
}
cleanup() {
  local result=$? cleanup_status=0
  trap - EXIT
  if [[ "$owned" == 1 || -f "$private/docker/buildx/instances/$builder" ]]; then
    client 60s buildx rm "$builder" || cleanup_status=$?
  fi
  if [[ "$cleanup_status" == 0 ]]; then rm -r -- "$private" || cleanup_status=$?; fi
  if [[ "$cleanup_status" != 0 ]]; then
    echo "private compiler build cleanup failed: $builder $private" >&2
    if [[ "$result" == 0 ]]; then result=$cleanup_status; fi
  fi
  exit "$result"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
client 60s buildx create --name "$builder" --driver docker-container \
  --driver-opt image=moby/buildkit@sha256:baf6138eb8c37644800c7c913fba051e840ebb9ba13eaf92d92ef9a1712d0b4c \
  --driver-opt cpu-period=100000 --driver-opt cpu-quota=100000 --driver-opt memory=1024m
owned=1
client 120s buildx inspect --bootstrap "$builder" > buildkit.txt
client 300s buildx build --builder "$builder" --network=none --no-cache --platform linux/amd64 \
  --provenance=false --sbom=false --build-arg SOURCE_DATE_EPOCH=1796169600 --progress=plain \
  --output type=oci,dest=compiler.partial.tar,rewrite-timestamp=true --metadata-file build-metadata.json \
  --tag pp2491-compiler-feas:201735 context
jq -e --arg digest "sha256:$manifest_sha" '."containerimage.digest" == $digest' build-metadata.json >/dev/null
materialize
