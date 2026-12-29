#!/bin/sh
# Put everything Stubs needs to run into $HADEPLOY_OUT. This is the one list of the files that ship.
#
# ha-deploy's release mode runs it (deploy/app.toml names it as `build`) as an unprivileged user, in a read-only
# export of the commit, with only PATH, HOME, HADEPLOY_OUT, and HADEPLOY_SHA set, and installs the result as
# /opt/stubs/releases/<sha>. installer/build.sh runs it too, for the installer's payload, so a new module cannot
# reach one install path and miss the other.
#
# There is no venv: the service runs Alpine's gunicorn and py3-* packages (apk_packages in deploy/app.toml). COMMIT
# (what /healthz reports) is not written here: ha-deploy writes it into a release, and installer/build.sh into the
# payload.
#
# Every top-level *.py ships, by glob: the app's modules, and the mcp_*.py files that the stubs-mcp service runs.
# requirements-mcp.txt is what the installer builds the stubs-mcp venv from.
set -eu
: "${HADEPLOY_OUT:?run by ha-deploy or installer/build.sh, or set HADEPLOY_OUT to an empty directory}"
cp -R ./*.py requirements-mcp.txt static "$HADEPLOY_OUT/"
