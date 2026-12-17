#!/usr/bin/env bash
set -euo pipefail
umask 077

# The supplier contains the complete verified Alpine inventory. No APK overlay.
if [[ $# -lt 2 || $2 != /* || ( $1 == materialize && $# != 3 ) || ( $1 != materialize && $# != 2 ) ]]; then
  echo "usage: produce.sh prepare|build FRESH_ABSOLUTE_DIR | materialize FRESH_ABSOLUTE_DIR ARCHIVE" >&2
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

archive_sha=9a8d9932f37e5c29329020adf79039633440c3ca1e3b1f91e8278765127e825e
manifest_sha=7a98818e36855681dc116d5166b30aa4efb7d8f6f7ece6d37d9653ab7e4bd215
config_sha=2dbac8dc2b997911a9fd53e07708bdb3f69676cb1ad5149f3a5446837fe69ded
go_layer=c47c3303b1366b81636a10ea5346d0373fdfc43f512a0221b170c41406674d1c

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
  grep -Fx '1ab3b2ed59d179838467f14adbbbb9d0a852b203653aead268356465c3d4039f  -' go.sha256
  mv compiler.partial.tar compiler.oci.tar
}

if [[ "$mode" == materialize ]]; then
  [[ -f "$retained" && ! -L "$retained" && $(wc -c < "$retained") -eq 71666176 ]] || {
    echo "expected a regular 71666176-byte compiler archive" >&2; exit 1;
  }
  cp -- "$retained" compiler.partial.tar
  materialize
  exit 0
fi

mkdir context
install -m 0644 "$source_dir"/{Dockerfile,repair.sh,payload.pinned} context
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
  --provenance=false --sbom=false --build-arg SOURCE_DATE_EPOCH=1797465600 --progress=plain \
  --output type=oci,dest=compiler.partial.tar,rewrite-timestamp=true --metadata-file build-metadata.json \
  --tag pp2508-caddy-compiler:go1.26.12-alpine3.25 context
jq -e --arg digest "sha256:$manifest_sha" '."containerimage.digest" == $digest' build-metadata.json >/dev/null
materialize
