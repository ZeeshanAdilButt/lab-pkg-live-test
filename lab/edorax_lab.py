#!/usr/bin/env python3
"""The lab helper inside your Codespace.

  lab up        start the lab machine (the Codespace does this for you; "lab ensure" starts it in the background)
  lab shell     open a root shell on the lab machine
  lab check     check every step now and say what is still missing
  lab connect   link this Codespace to your Edorax account, once
  lab submit    send your work to GitHub Actions for the final grade
  lab status    show what is running and connected

The lab machine is a Docker container inside your Codespace, started from lab/lab.yaml with
the same rules Edorax uses everywhere (scripts in lab/verify_shell_lab.py): no network while
you work, the lab's own hostname, and the same checks. While this Codespace runs, "lab watch"
(started for you) checks the steps every few seconds and ticks them on your Edorax lab page.
"""
import base64, fcntl, hashlib, json, os, secrets, subprocess, sys, tempfile, time, urllib.error, urllib.request
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
sys.path.insert(0, str(HERE))
import verify_shell_lab as vsl  # noqa: E402  (the same check code Edorax uses to prove every lab)

LAB = yaml.safe_load((HERE / "lab.yaml").read_text(encoding="utf-8"))
CONFIG = json.loads((HERE / "edorax.json").read_text(encoding="utf-8"))
HOME = Path.home() / ".edorax-lab"
STATE = HOME / "machine.json"
TOKEN = HOME / "session.json"
WATCH_LOG = Path("/tmp/edorax-lab-watch.log")
# Not part of your work: Docker's own files, caches, and the lab's own seed data that Edorax rebuilds.
SKIP_ON_SUBMIT = ("/proc", "/sys", "/dev", "/tmp", "/run", "/var/cache/apt", "/var/lib/apt/lists", "/root/.cache",
                  "/usr/sbin/docker-init", "/etc/hosts", "/etc/hostname", "/etc/resolv.conf", "/.dockerenv")


def machine_steps():
    """The steps a machine can prove. Quiz steps are answered on the Edorax page."""
    return [step for step in LAB["steps"] if not step.get("quiz")]


# ---- The lab machine ----

def load_box():
    if not STATE.exists():
        return None
    saved = json.loads(STATE.read_text())
    box = vsl.Box.__new__(vsl.Box)
    box.id, box.lab, box.network, box.containers, box.lead = saved["id"], LAB, saved["network"], saved["containers"], saved["lead"]
    running = vsl.docker("inspect", "-f", "{{.State.Running}}", box.containers[box.lead])
    return box if running.returncode == 0 and running.stdout.strip() == "true" else None


def wait_for_docker(seconds=180):
    for _ in range(seconds):
        if vsl.docker("info").returncode == 0:
            return
        time.sleep(1)
    raise SystemExit("Docker did not start in this Codespace. Rebuild the Codespace and try again.")


def up():
    box = load_box()
    if box:
        print(f"The lab machine {LAB['machine']['name']} is already running.")
        return box
    wait_for_docker()
    print(f"Starting the lab machine {LAB['machine']['name']}. The first start builds its image, which takes a minute or two.")
    box = vsl.start(LAB)
    HOME.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps({"id": box.id, "network": box.network, "containers": box.containers, "lead": box.lead}))
    print(f"Ready. Run: lab shell")
    return box


def require_box():
    box = load_box()
    if not box:
        raise SystemExit("The lab machine is not running. Run: lab up")
    return box


def shell():
    box = require_box()
    os.execvp("docker", ["docker", "exec", "-it", "-u", "root", "-w", "/root", box.containers[box.lead], "bash", "-l"])


def results(box, mistakes=True):
    out = []
    for step in machine_steps():
        passed = vsl.passes(box, step)
        ok = all(passed)
        failed = [check.get("fail") or check.get("label") or "" for check, good in zip(step["checks"], passed) if not good]
        hint = None
        if not ok and mistakes:
            index = vsl.first_mistake(box, step)
            hint = step["mistakes"][index]["say"] if index is not None else None
        out.append({"id": step["id"], "goal": step.get("goal", step["id"]), "passed": ok, "failed": failed, "hint": hint})
    return out


def check():
    box = require_box()
    for item in results(box):
        mark = "PASS" if item["passed"] else "TODO"
        print(f"[{mark}] {item['id']}: {item['goal']}")
        if not item["passed"]:
            for line in item["failed"]:
                print(f"         - {line}")
            if item["hint"]:
                print(f"         Hint: {item['hint']}")


# ---- Edorax: link once, then report passed steps ----

def api(method, path, body=None, token=None):
    request = urllib.request.Request(CONFIG["api"].rstrip("/") + path, method=method)
    request.add_header("Accept", "application/json")
    request.add_header("User-Agent", "edorax-codespaces-lab/1")
    if token:
        request.add_header("Authorization", f"Bearer {token}")
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        request.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(request, data=data, timeout=20) as response:
            return json.loads(response.read() or b"{}")
    except urllib.error.HTTPError as error:
        try:
            message = json.loads(error.read()).get("message")
        except Exception:
            message = None
        raise RuntimeError(f"{error.code} {message or error.reason}") from None


def session_token():
    if not TOKEN.exists():
        return None
    return json.loads(TOKEN.read_text()).get("token")


def connect():
    """Link this Codespace to your Edorax account. The token it gets can only tick steps of this one lab."""
    verifier = base64.urlsafe_b64encode(secrets.token_bytes(32)).rstrip(b"=").decode()
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    url = f"{CONFIG['web'].rstrip('/')}/labs/codespaces/connect?challenge={challenge}&lab={LAB['slug']}"
    print("1. Open this link in the browser where you are signed in to Edorax:\n")
    print(f"   {url}\n")
    print("2. Press Connect there, copy the code it shows, and paste it here.")
    print("   The code works for two minutes and only once.\n")
    code = input("Code: ").strip()
    try:
        answer = api("POST", "/api/v1/shell-labs/codespaces/exchange", {"code": code, "verifier": verifier})
    except RuntimeError as error:
        raise SystemExit(f"Edorax did not accept the code ({error}). Run lab connect again for a new link.")
    data = answer["data"]
    HOME.mkdir(parents=True, exist_ok=True)
    TOKEN.write_text(json.dumps({"token": data["token"], "expiresAt": data["expiresAt"]}))
    TOKEN.chmod(0o600)
    print("\nConnected. Your Edorax lab page now ticks each step the moment it passes here.")
    print("The connection lasts 12 hours. Run lab connect again after that.")


def report(token, passed):
    """Tells Edorax which steps pass. Edorax only ever adds steps, never takes one away."""
    return api("POST", "/api/v1/shell-labs/codespaces/report", {"steps": passed}, token=token)["data"]["steps"]


def watch(interval=5, heartbeat=60):
    """Runs in the background while the Codespace is up.

    It reports when the passed steps change, and again every minute even when they do not. Edorax only ever
    adds steps, so repeating a report is harmless, and it heals a step that was lost to a save made at the
    same moment from the lab page.
    """
    last, sent_at = None, 0.0
    while True:
        try:
            box = load_box()
            token = session_token()
            if box and token:
                passed = [item["id"] for item in results(box, mistakes=False) if item["passed"]]
                if passed and (passed != last or time.time() - sent_at >= heartbeat):
                    report(token, passed)
                    if passed != last:
                        print(time.strftime("%H:%M:%S"), "reported", passed, flush=True)
                    last, sent_at = passed, time.time()
        except Exception as error:  # keep watching: a network blip must not end the reporter
            print(time.strftime("%H:%M:%S"), "error:", error, flush=True)
        time.sleep(interval)


# ---- Submit: GitHub Actions rebuilds the machine, replays your changes and runs every check ----

def git(*args, env=None, input_bytes=None):
    run = subprocess.run(["git", "-C", str(REPO), *args], capture_output=True, env={**os.environ, **(env or {})}, input=input_bytes)
    if run.returncode:
        raise SystemExit(f"git {' '.join(args)} failed: {run.stderr.decode()[-300:]}")
    return run.stdout.decode().strip()


def submit():
    box = require_box()
    name = box.containers[box.lead]
    changed, deleted = [], []
    for line in vsl.docker("diff", name).stdout.splitlines():
        kind, path = line[0], line[2:]
        if path.startswith(SKIP_ON_SUBMIT):
            continue
        (deleted if kind == "D" else changed).append(path)
    if not changed and not deleted:
        raise SystemExit("Nothing changed on the lab machine yet, so there is nothing to grade.")
    with tempfile.TemporaryDirectory() as tmp:
        tar = Path(tmp) / "changes.tar.gz"
        listing = "\n".join(changed) + "\n"
        made = subprocess.run(["docker", "exec", "-i", "-u", "root", name, "tar", "-czf", "-", "--no-recursion", "-C", "/", "-T", "-"],
                              input=listing.replace("\n/", "\n").lstrip("/").encode(), capture_output=True)
        if made.returncode:
            raise SystemExit("Could not pack your changes: " + made.stderr.decode()[-300:])
        tar.write_bytes(made.stdout)
        meta = {"lab": LAB["slug"], "submittedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                "passedHere": [item["id"] for item in results(box, mistakes=False) if item["passed"]]}
        files = {
            "submission/changes.tar.gz": tar.read_bytes(),
            "submission/deleted.txt": ("\n".join(deleted) + "\n").encode(),
            "submission/meta.json": (json.dumps(meta, indent=2) + "\n").encode(),
        }
        # Commit on the submission branch without touching your working files.
        index = Path(tmp) / "index"
        env = {"GIT_INDEX_FILE": str(index)}
        git("read-tree", "HEAD", env=env)
        for path, data in files.items():
            blob = git("hash-object", "-w", "--stdin", input_bytes=data)
            git("update-index", "--add", "--cacheinfo", f"100644,{blob},{path}", env=env)
        tree = git("write-tree", env=env)
        commit = git("commit-tree", tree, "-p", "HEAD", "-m", f"Submit {LAB['slug']}", env=env)
        # Codespace terminals have GITHUB_TOKEN for this repository; use it when git has no login of its own.
        helper = ["-c", "credential.helper=", "-c", 'credential.helper=!f() { echo username=x-access-token; echo "password=$GITHUB_TOKEN"; }; f'] if os.environ.get("GITHUB_TOKEN") else []
        run = subprocess.run(["git", "-C", str(REPO), *helper, "push", "-f", "origin", f"{commit}:refs/heads/submission"], capture_output=True)
        if run.returncode:
            raise SystemExit("Could not send your work to GitHub: " + run.stderr.decode()[-300:])
    remote = git("remote", "get-url", "origin").removesuffix(".git")
    print(f"Submitted. GitHub Actions is grading it now: {remote}/actions")
    print("Your Edorax lab page shows the grade when it is done.")


def boot():
    """Start the machine, then keep reporting. One copy only: a second one finds the lock taken and leaves."""
    HOME.mkdir(parents=True, exist_ok=True)
    lock = open(HOME / "boot.lock", "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return
    up()
    watch()


def ensure():
    """Make sure the machine and the reporter are running, without waiting for them."""
    HOME.mkdir(parents=True, exist_ok=True)
    probe = open(HOME / "boot.lock", "w")
    try:
        fcntl.flock(probe, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return  # already running
    fcntl.flock(probe, fcntl.LOCK_UN)
    log = open(WATCH_LOG, "a")
    subprocess.Popen([sys.executable, "-u", str(HERE / "edorax_lab.py"), "boot"], stdout=log, stderr=log,
                     stdin=subprocess.DEVNULL, start_new_session=True, cwd=str(REPO))


def status():
    box = load_box()
    print("Lab machine:", f"{LAB['machine']['name']} running" if box else "not running (run: lab up)")
    print("Edorax:", "connected" if session_token() else "not connected (run: lab connect)")
    print("Reporter:", WATCH_LOG if WATCH_LOG.exists() else "not started")


COMMANDS = {"boot": boot, "ensure": ensure, "up": up, "shell": shell, "check": check, "connect": connect, "watch": watch, "submit": submit, "status": status}

if __name__ == "__main__":
    command = sys.argv[1] if len(sys.argv) > 1 else "status"
    if command not in COMMANDS:
        print(__doc__)
        sys.exit(2)
    COMMANDS[command]()
