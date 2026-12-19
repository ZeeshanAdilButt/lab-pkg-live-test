# Edorax shell lab in GitHub Codespaces

This repository runs one Edorax shell lab in your own GitHub Codespace, so you do not install anything.

1. Press **Code > Codespaces > Create codespace** (or use the button on your Edorax lab page).
2. Wait for the terminal. The lab machine starts by itself; the first start takes a minute or two.
3. Run `lab connect` once and follow the link, so your Edorax lab page ticks each step as it passes.
4. Run `lab shell` to work on the lab machine as root. Type `exit` to come back.
5. Run `lab check` any time to see what is still missing.
6. When every step passes, run `lab submit`. GitHub Actions rebuilds the lab, replays your changes and grades them.

Stop the Codespace when you finish (Codespaces > Stop), so it does not use your free hours. GitHub also stops it when it is idle.

The lab machine is a Docker container inside the Codespace with no network while you work, started from `lab/lab.yaml` by `lab/verify_shell_lab.py`, the same code Edorax uses to prove every lab.
