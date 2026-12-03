set -eu
cd /inputs/repo/x86_64
sha256sum -c /inputs/payload.pinned
apk verify --verbose ./*.apk
cp -p /etc/apk/world /tmp/pr2491-base-world
apk --no-logfile --no-network --no-cache --repositories-file /dev/null --repository /inputs/repo add ./busybox-1.37.0-r31.apk ./busybox-binsh-1.37.0-r31.apk ./ssl_client-1.37.0-r31.apk ./libcrypto3-3.5.10-r0.apk ./libssl3-3.5.10-r0.apk
cp -p /tmp/pr2491-base-world /etc/apk/world
rm /tmp/pr2491-base-world

# BusyBox creates klogd with today's UTC day. Reproduce the qualified account database.
build_day=$((SOURCE_DATE_EPOCH / 86400))
shadow=$(mktemp)
awk -F: -v OFS=: -v day="$build_day" '
  $1 == "klogd" {
    if ($3 !~ /^[0-9]+$/) exit 1
    $3 = day
    found++
  }
  { print }
  END { if (found != 1) exit 1 }
' /etc/shadow > "$shadow"
echo "2d860daee2b439f4ee3398871721dbb2140846410d0550ae4f7d1ff9b96e5a26  $shadow" | sha256sum -c -
cat "$shadow" > /etc/shadow
rm "$shadow"
