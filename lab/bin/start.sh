#!/usr/bin/env bash
# Runs every time the Codespace starts, and again from each new terminal: start the lab machine and
# the step reporter in the background, once.
cd "$(dirname "$0")/../.."
lab ensure
