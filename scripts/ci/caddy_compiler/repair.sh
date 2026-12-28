set -eu
set -o pipefail

test "$(cat /etc/alpine-release)" = 3.25.1
test "$(go version)" = "go version go1.26.12 linux/amd64"
sha256sum -c /inputs/payload.pinned

# Install just the verified Alpine 3.25 fixes without fetching an index.
set -- /inputs/*.apk
test "$#" = 3
apk --no-network verify "$@"
cp -p /etc/apk/world /tmp/compiler-world
apk --no-logfile --no-network --no-cache --repositories-file /dev/null add --upgrade \
  /inputs/busybox-1.38.0-r13.apk /inputs/busybox-binsh-1.38.0-r13.apk /inputs/ssl_client-1.38.0-r13.apk
cp -p /tmp/compiler-world /etc/apk/world
rm /tmp/compiler-world

# The BusyBox trigger records the wall-clock day for klogd.
shadow=$(mktemp)
awk -F: -v OFS=: -v day="$((SOURCE_DATE_EPOCH / 86400))" '
  $1 == "klogd" {
    if ($3 !~ /^[0-9]+$/) exit 1
    $3 = day
    found++
  }
  { print }
  END { if (found != 1) exit 1 }
' /etc/shadow > "$shadow"
echo "60f2ec72ae6eb1407b8765eb1dc0815b468d8eaf6d5c57da16083548f35a2201  $shadow" | sha256sum -c -
cat "$shadow" > /etc/shadow
rm "$shadow"
test "$(stat -c '%a:%u:%g' /etc/shadow)" = 640:0:42
echo "061dc9aee8f82f806558d60fda09690ddc6efd495f24a7b49b2c74cc2f0c486b  /etc/apk/world" | sha256sum -c -
inventory=$(apk --no-network --no-cache --repositories-file /dev/null info -v | LC_ALL=C sort | sha256sum | cut -d' ' -f1)
test "$inventory" = 82b3c709a21a01b2a14c4b2b04a3de409552b7a70bbbbd21c3c16454893faa9c
sha256sum -c /inputs/payload.pinned
