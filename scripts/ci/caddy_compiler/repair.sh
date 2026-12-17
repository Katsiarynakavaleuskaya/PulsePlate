set -eu
set -o pipefail

# This supplier already carries the required fixes. Never install the old
# Alpine 3.23 repair packages over the authenticated Alpine 3.25 filesystem.
test "$(cat /etc/alpine-release)" = 3.25.1
test "$(go version)" = "go version go1.26.12 linux/amd64"
sha256sum -c /inputs/payload.pinned
inventory=$(apk --no-network --no-cache --repositories-file /dev/null info -v | LC_ALL=C sort | sha256sum | cut -d' ' -f1)
test "$inventory" = 40fdf39beffaee4b96413ea975e1e2d38f7f6cc6bee0de07ccb6b0371572c9cf
