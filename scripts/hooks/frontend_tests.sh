#!/usr/bin/env bash
# The launcher opts in only for an admitted, fresh VPS checkout.
set -euo pipefail

if [[ ! -d frontend || ! -O frontend || -L frontend || -L frontend/node_modules ]]; then
    echo "Expected an owned frontend directory and a non-redirected dependency tree." >&2
    exit 1
fi
if [[ ! -e frontend/node_modules && "${PULSEPLATE_VPS_BOOTSTRAP:-}" == 1 ]]; then
    /usr/bin/env -u MAKEFLAGS -u GNUMAKEFLAGS -u MFLAGS -u MAKEFILES make frontend-install
fi

vitest=frontend/node_modules/.bin/vitest
if [[ -L frontend/node_modules || -L frontend/node_modules/.bin || ! -f "$vitest" || ! -x "$vitest" ]]; then
    echo "Local Vitest unavailable. Verify the owned checkout and run make frontend-install." >&2
    exit 1
fi
node -e '
    const fs = require("node:fs");
    const root = fs.realpathSync("frontend/node_modules") + "/";
    if (!fs.realpathSync(process.argv[1]).startsWith(root)) {
        console.error("Vitest must resolve inside frontend/node_modules.");
        process.exit(1);
    }
' "$vitest"
cd frontend
exec npm run test:precommit
