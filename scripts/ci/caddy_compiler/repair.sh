set -eu
cd /inputs/repo/x86_64
sha256sum -c /inputs/payload.pinned
apk verify --verbose ./*.apk
cp -p /etc/apk/world /tmp/pr2491-base-world
apk --no-logfile --no-network --no-cache --repositories-file /dev/null --repository /inputs/repo add ./busybox-1.37.0-r31.apk ./busybox-binsh-1.37.0-r31.apk ./ssl_client-1.37.0-r31.apk ./libcrypto3-3.5.10-r0.apk ./libssl3-3.5.10-r0.apk
cp -p /tmp/pr2491-base-world /etc/apk/world
rm /tmp/pr2491-base-world
