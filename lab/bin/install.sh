#!/usr/bin/env bash
# Runs once when the Codespace is created.
set -e
sudo apt-get update -qq
sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends python3 python3-yaml >/dev/null
chmod +x lab/bin/lab
sudo ln -sf "$PWD/lab/bin/lab" /usr/local/bin/lab
cat >> ~/.bashrc <<'BANNER'

if [ -z "$EDORAX_LAB_BANNER" ]; then
  export EDORAX_LAB_BANNER=1
  lab ensure >/dev/null 2>&1
  echo ""
  echo "  Edorax lab: $(lab status 2>/dev/null | head -1)"
  echo "  lab shell     open the lab machine as root (type exit to come back)"
  echo "  lab check     see which steps pass and what is missing"
  echo "  lab connect   link this Codespace to Edorax once, so your lab page ticks steps"
  echo "  lab submit    send your work to GitHub Actions for the final grade"
  echo ""
fi
BANNER
