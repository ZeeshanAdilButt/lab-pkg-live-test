#!/usr/bin/env python3
"""Proves a shell lab on a real Docker machine. Usage: python3 scripts/verify-shell-lab.py labs/shell/<slug>.yaml

For every step it checks that
  1. the checks fail before the learner does anything (so a step cannot pass by itself),
  2. running the step's `solution` makes every check pass,
  3. every listed `mistake` with a `repro` fires: after the repro commands the step still fails and
     that mistake is the first one whose `when` matches (so the message the learner sees is the right one),
  4. every command example prints exactly the `output` written in the lab (when an output is given).
The machine mirrors the app: no network while the lab runs, the same capabilities, the lab's hostname.
Packages are installed first, with network, like the app's image build. Needs Docker and PyYAML.
"""
import fcntl, os, subprocess, sys, time, uuid
import os
import yaml

_SLOT = None

def take_slot(n=3, prefix='edorax-verify-slot'):
    """At most n verifiers run at once on a machine, so many writers cannot use up its memory."""
    global _SLOT
    files = [open(f'/tmp/{prefix}-{i}', 'a') for i in range(n)]
    while True:
        for f in files:
            try:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB); _SLOT = f; return
            except OSError:
                pass
        time.sleep(3)

def docker(*args, **kw):
    return subprocess.run(['docker', *args], capture_output=True, text=True, **kw)

_IMAGES = {}

def lab_image(lab, m=None):
    """The machine image: the base image, or one built once with the lab's packages and build script (with network), like the app does."""
    m = m or lab['machine']
    pk = ' '.join(sorted(set(m.get('packages') or [])))
    build = (m.get('build') or '').strip()
    if not pk and not build: return m['image']
    key = m['image'] + '|' + pk + '|' + build
    if key in _IMAGES: return _IMAGES[key]
    import hashlib
    tag = 'verify-lab-image:' + hashlib.sha256(key.encode()).hexdigest()[:16]
    if docker('image', 'inspect', tag).returncode == 0:
        _IMAGES[key] = tag; return tag
    # One writer builds an image at a time: the others wait here, then find it built.
    lock = open('/tmp/edorax-verify-build-' + tag.split(':')[1] + '.lock', 'a')
    fcntl.flock(lock, fcntl.LOCK_EX)
    if docker('image', 'inspect', tag).returncode == 0:
        _IMAGES[key] = tag; return tag
    name = 'verify-build-' + uuid.uuid4().hex[:8]
    r = docker('run', '-d', '--name', name, m['image'], 'sleep', 'infinity')
    if r.returncode: raise SystemExit('could not start the build machine: ' + r.stderr)
    try:
        script = ('if command -v apt-get >/dev/null; then export DEBIAN_FRONTEND=noninteractive; apt-get update -qq && apt-get install -y -qq --no-install-recommends %s; '
                  'elif command -v dnf >/dev/null; then dnf install -y -q --setopt=install_weak_deps=False %s; fi' % (pk, pk)) if pk else 'true'
        if build: script += '\n' + build
        r = subprocess.run(['docker', 'exec', '-u', 'root', name, 'bash', '-c', script], capture_output=True, text=True, timeout=1500)
        if r.returncode: raise SystemExit('could not install the lab packages: ' + (r.stdout + r.stderr)[-400:])
        docker('commit', '-c', 'CMD ["sleep", "infinity"]', name, tag)
    finally:
        docker('rm', '-f', name)
    _IMAGES[key] = tag
    return tag

class Box:
    """The whole lab: the main machine and any extra machines on one private network with no way out."""
    def __init__(self, lab):
        self.id = 'verify-' + uuid.uuid4().hex[:8]
        self.lab = lab
        extras = lab.get('machines') or []
        self.network = self.id + '-net' if extras else None
        self.containers = {}
        if self.network:
            r = docker('network', 'create', '--internal', self.network)
            if r.returncode: raise SystemExit('could not create the network: ' + r.stderr)
        for i, m in enumerate([lab['machine']] + extras):
            name = self.id if i == 0 else f"{self.id}-{m['name']}"
            caps = ['CHOWN', 'DAC_OVERRIDE', 'FOWNER', 'FSETID', 'SETUID', 'SETGID', 'KILL'] + list(m.get('capabilities') or [])
            net = ['--network', self.network, '--network-alias', m['name']] if self.network else ['--network', 'none']
            if m.get('vm'):
                kvm = os.stat('/dev/kvm').st_gid
                args = ['run', '-d', '--name', name, '--hostname', m['name'], '--network', 'none', '--device', '/dev/kvm', '--group-add', str(kvm), '--cap-drop=ALL', '--security-opt', 'no-new-privileges:true', '--read-only', '--tmpfs', '/tmp:rw,exec,nosuid,size=32m', '--tmpfs', '/run/labvm:size=16m,uid=10001,mode=0700', '-v', '/var/lib/labvm', '--pids-limit', str(m.get('pids', 256)), '--memory', str(m.get('memoryMb', 2800)) + 'm', '--memory-swap', str(m.get('memoryMb', 2800)) + 'm', '--cpus', str(m.get('cpus', 2))]
                r = docker(*args, m['image'])
                if r.returncode:
                    self.rm(); raise SystemExit('could not start the machine: ' + r.stderr)
                self.containers[m['name']] = name
                w = subprocess.run(['docker', 'exec', name, 'labvm-wait', '240'], capture_output=True, text=True)
                if w.returncode:
                    self.rm(); raise SystemExit('the virtual machine did not start: ' + (w.stdout + w.stderr)[-400:])
                continue
            args = ['run', '-d', '--name', name, '--hostname', m['name'], *net, '--init', '--tmpfs', '/tmp:rw,exec,nosuid,size=32m', '--cap-drop=ALL', *([] if m.get('sudo') else ['--security-opt', 'no-new-privileges:true']), '--pids-limit', str(m.get('pids', 128)), '--memory', str(m.get('memoryMb', 256)) + 'm', '--cpus', str(m.get('cpus', 1))]
            for c in caps: args += ['--cap-add', c]
            r = docker(*args, lab_image(lab, m), 'sleep', 'infinity')
            if r.returncode:
                self.rm(); raise SystemExit('could not start the machine: ' + r.stderr)
            self.containers[m['name']] = name
        self.lead = lab['machine']['name']
    def sh(self, cmd, timeout=90, on=None):
        try:
            vm = self.lab['machine'].get('vm') and (on or self.lead) == self.lead
            argv = ['docker', 'exec', self.containers[on or self.lead], 'labvm-exec', '-t', str(timeout), cmd] if vm else ['docker', 'exec', '-u', 'root', '-w', '/root', self.containers[on or self.lead], 'bash', '-c', cmd]
            r = subprocess.run(argv, capture_output=True, text=True, timeout=timeout + 5)
        except subprocess.TimeoutExpired:
            return 124, f'timed out after {timeout} seconds'
        return r.returncode, (r.stdout + r.stderr).rstrip('\n')
    def rm(self):
        for name in reversed(list(self.containers.values())): docker('rm', '-f', '-v', name)
        if self.network: docker('network', 'rm', self.network)

def start(lab):
    box = Box(lab)
    extras = lab.get('machines') or []
    # Extra machines are prepared first, so the main machine's setup can already reach them.
    for m in extras:
        if m.get('setup'):
            rc, out = box.sh(m['setup'], 420, on=m['name'])
            if rc: box.rm(); raise SystemExit(f"setup failed on {m['name']}: " + out[-400:])
    rc, out = box.sh(lab['setup'], 420)
    if rc: box.rm(); raise SystemExit('setup failed: ' + out[-400:])
    for m in extras:
        if m.get('boot'): box.sh(m['boot'], 180, on=m['name'])
    if lab.get('boot'): box.sh(lab['boot'], 180)
    return box

def passes(box, step): return [box.sh(c['run'], on=c.get('on'))[0] == 0 for c in step['checks']]

def first_mistake(box, step):
    for i, m in enumerate(step.get('mistakes') or []):
        if box.sh(m['when'], on=m.get('on'))[0] == 0: return i
    return None

def main(path):
    take_slot()
    # A virtual machine lab holds about 2.8 GB, so only one runs at a time.
    if yaml.safe_load(open(path)).get('machine', {}).get('vm'): take_slot(1, 'edorax-verify-vm-slot')
    lab = yaml.safe_load(open(path)); ok = True; slug = lab['slug']
    steps = [st for st in lab['steps'] if not st.get('quiz')]  # a quiz step has no machine state to prove
    def fail(msg):
        nonlocal ok; ok = False; print('  FAIL', msg)
    print(f'== {slug}: {len(lab["steps"])} steps')
    box = start(lab)
    try:
        for step in steps:
            sid = step['id']
            if all(passes(box, step)): fail(f'{sid}: every check already passes before the solution')
            box.sh(step['solution'], 120); time.sleep(1.2)
            after = passes(box, step)
            print(f'  {sid}: solution -> checks {after}')
            if not all(after): fail(f'{sid}: the solution does not make every check pass')
            for note in step.get('commands') or []:
                if note.get('example') and note.get('output') is not None:
                    pass  # outputs are verified below on a fresh machine, so earlier steps cannot change them
    finally:
        box.rm()
    # command examples: run on a fresh machine at the state of the step's start
    for si, step in enumerate(steps):
        notes = [n for n in step.get('commands') or [] if n.get('example') and n.get('output') is not None]
        if not notes: continue
        b = start(lab)
        try:
            for prev in steps[:si]: b.sh(prev['solution'], 120)
            for n in notes:
                rc, out = b.sh(n['example'])
                if out.strip() != str(n['output']).strip(): fail(f'{step["id"]}: example `{n["example"]}` printed\n{out}\n  but the lab says\n{n["output"]}')
        finally:
            b.rm()
    # mistakes
    for si, step in enumerate(steps):
        for mi, m in enumerate(step.get('mistakes') or []):
            if not m.get('repro'): fail(f'{step["id"]}: mistake #{mi} has no "repro" to prove it'); continue
            b = start(lab)
            try:
                for prev in steps[:si]: b.sh(prev['solution'], 120)
                b.sh(m['repro'], 120); time.sleep(0.5)
                failing = not all(passes(b, step)); got = first_mistake(b, step)
                good = failing and got == mi
                print(f'  mistake {step["id"]}#{mi}: step failing={failing}, first match={got} -> {"OK" if good else "WRONG"}')
                if not good: fail(f'{step["id"]}: mistake #{mi} ("{m["say"][:50]}...") does not fire first after its repro')
            finally:
                b.rm()
    print('ALL OK' if ok else 'PROBLEMS')
    return 0 if ok else 1

if __name__ == '__main__':
    sys.exit(main(sys.argv[1]))
