#!/usr/bin/env bash
set -e

if [ -f /config/keepup.env ]; then
  set -a
  . /config/keepup.env
  set +a
fi

# Home Assistant Supervisor exposes validated add-on options here.
if [ -f /data/options.json ]; then
  export KEEPUP_EXPOSE_LAN="$(python3 -c 'import json; from pathlib import Path; options = json.loads(Path("/data/options.json").read_text()); print("true" if options.get("expose_lan") is True else "false")')"
else
  export KEEPUP_EXPOSE_LAN="${KEEPUP_EXPOSE_LAN:-false}"
fi

exec uvicorn app.main:app --host 0.0.0.0 --port 11446
