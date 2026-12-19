#!/usr/bin/env python3
"""The final grade, run by GitHub Actions on the submission branch.

It starts a fresh lab machine from lab/lab.yaml with the same code Edorax uses to prove the lab
(lab/verify_shell_lab.py), replays the learner's changes (submission/changes.tar.gz and
submission/deleted.txt, made by "lab submit"), then runs every step's checks. The job fails
unless every step passes, and the summary lists each step.

The machine is NOT set up again: the change list is everything that differs from the lab's image,
which already includes what the lab's setup did, and a file the learner put back to how the image
had it is simply not in the list. Running setup again would undo that.
"""
import os, subprocess, sys
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
sys.path.insert(0, str(HERE))
import verify_shell_lab as vsl  # noqa: E402

LAB = yaml.safe_load((HERE / "lab.yaml").read_text(encoding="utf-8"))
SUBMISSION = REPO / "submission"


def summary(lines):
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    text = "\n".join(lines) + "\n"
    print(text)
    if path:
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(text)


def main():
    changes = SUBMISSION / "changes.tar.gz"
    if not changes.exists():
        summary(["## No submission", "Run `lab submit` in your Codespace."])
        return 1
    box = vsl.Box(LAB)  # the lab's image, with no setup: see the note above
    try:
        name = box.containers[box.lead]
        for path in filter(None, (SUBMISSION / "deleted.txt").read_text().splitlines()):
            box.sh(f"rm -rf -- {path!r}")
        replay = subprocess.run(["docker", "exec", "-i", "-u", "root", name, "tar", "-xzf", "-", "-C", "/"],
                                input=changes.read_bytes(), capture_output=True)
        if replay.returncode:
            summary(["## Could not replay the submission", "```", replay.stderr.decode()[-1000:], "```"])
            return 1
        lines = [f"## {LAB['title']}", "", "| Step | Result |", "| --- | --- |"]
        all_ok = True
        for step in LAB["steps"]:
            if step.get("quiz"):
                lines.append(f"| {step.get('goal', step['id'])} | answered on Edorax |")
                continue
            ok = all(vsl.passes(box, step))
            all_ok = all_ok and ok
            lines.append(f"| {step.get('goal', step['id'])} | {'pass' if ok else 'not yet'} |")
        lines += ["", "**Grade: pass**" if all_ok else "**Grade: not yet.** Fix the steps above and run `lab submit` again."]
        summary(lines)
        return 0 if all_ok else 1
    finally:
        box.rm()


if __name__ == "__main__":
    sys.exit(main())
# tampered
