#!/bin/sh
set -eu
root=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
cd "$root"
python=${OBS_INSTALL_PYTHON:-python3.11}
"$python" -c 'import sys; assert sys.version_info[:2] == (3, 11), "release requires Python 3.11"'
venv=${OBS_INSTALL_VENV:-.venv}
npm=${OBS_NPM:-npm}
if [ -e "$venv" ] || [ -L "$venv" ]; then
    printf '%s\n' 'Installation requires a new virtual environment directory.' >&2
    exit 78
fi
"$python" -m venv "$venv"
"$venv/bin/python" -m pip install --require-hashes --only-binary=:all: -r deploy/requirements.lock
export NEXT_TELEMETRY_DISABLED=1
"$npm" --prefix dashboard ci
"$npm" --prefix dashboard run build
"$venv/bin/python" -m pip check
"$venv/bin/python" -m observation.production version
