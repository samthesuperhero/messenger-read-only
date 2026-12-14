"""Reconcile the Fedora 43 deployment using pinned offline artifacts and a root journal."""

import argparse
import configparser
import fcntl
import grp
import hashlib
import json
import os
import platform
import pwd
import re
import runpy
import select
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

# Trusted installation paths. The repository itself may be owned by the sudo caller.
SERVICE = "messenger-read-only"
ROOT = Path(__file__).resolve().parent.parent
ETC = Path("/etc") / SERVICE
STATE = Path("/var/lib") / SERVICE
CACHE = Path("/var/cache") / SERVICE
BASE = Path("/opt") / SERVICE
LIFE = Path("/var/lib") / (SERVICE+"-lifecycle")
LOCK = Path("/run/lock") / (SERVICE+"-lifecycle.lock")
UNIT = Path("/etc/systemd/system") / (SERVICE+".service")
ENV = {"PATH":"/usr/sbin:/usr/bin","LANG":"C.UTF-8","PYTHONNOUSERSITE":"1","PIP_CONFIG_FILE":"/dev/null"}


def command(args, *, capture=False, check=True, timeout=120, cwd=None):
    """Run an argv vector in a bounded sanitized environment, returning the process result.

    :param args: Command and individual argument strings; no shell parsing.
    :param capture: Capture stdout and stderr when true; callers must sanitize results before reporting.
    :param check: Raise on nonzero exit when true.
    :param timeout: Maximum command duration in seconds.
    :param cwd: Optional trusted working directory; defaults to the current checkout location.
    """
    return subprocess.run(args,env=ENV,cwd=cwd,timeout=timeout,check=check,text=True,capture_output=capture)


def git(*arguments: str, binary: bool = False):
    """Run checkout Git operations as its owner; preserve ownership across updates.

    :param binary: Return exact output bytes for NUL-delimited Git records when true.
    :param arguments: Discrete Git command arguments, interpreted only by Git.
    """
    owner = pwd.getpwuid(ROOT.stat().st_uid)
    argv = ["/usr/bin/git","-C",str(ROOT),*arguments]
    if owner.pw_uid:
        argv = ["/usr/sbin/runuser","-u",owner.pw_name,"--",*argv]
    env = {**ENV, "HOME":owner.pw_dir,"GIT_TERMINAL_PROMPT":"0"}
    result = subprocess.run(argv,env=env,check=True,timeout=180,capture_output=True)
    return result.stdout if binary else result.stdout.decode().strip()


def atomic(path: Path, data: bytes, mode: int = 0o600, gid: int = 0) -> None:
    """Durably replace a file in a trusted root-owned parent without following destination links.

    :param path: Filesystem path owned by this operation.
    :param data: Exact bytes to publish.
    :param mode: Final POSIX permission bits.
    :param gid: Numeric owning group ID.
    """
    if path.is_symlink():
        raise ValueError(f"unexpected symlink {path}")
    with tempfile.NamedTemporaryFile(dir=path.parent,delete=False) as temp:
        staged = Path(temp.name)
        try:
            os.fchown(temp.fileno(),0,gid)
            os.fchmod(temp.fileno(),mode)
            temp.write(data)
            temp.flush()
            os.fsync(temp.fileno())
            temp.close()
            staged.replace(path)
            fd = os.open(path.parent,os.O_RDONLY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
        finally:
            staged.unlink(missing_ok=True)


def save(path: Path, obj: dict) -> None:
    """Persist a root-only JSON journal or manifest atomically.

    :param path: Filesystem path owned by this operation.
    :param obj: Secret-free, JSON-serializable state or report.
    """
    atomic(path,(json.dumps(obj,sort_keys=True,indent=2)+"\n").encode())


def read(path: Path) -> dict:
    """Return a persisted JSON object, or an empty record for a fresh installation.

    :param path: Filesystem path owned by this operation.
    """
    return json.loads(path.read_bytes()) if path.exists() else {}


def directory(path: Path, uid=0, gid=0, mode=0o700) -> None:
    """Create one known directory, rejecting links, foreign ownership and unsafe replacements.

    :param path: Filesystem path owned by this operation.
    :param uid: Expected numeric directory owner UID.
    :param gid: Numeric owning group ID.
    :param mode: Final POSIX permission bits.
    """
    if path.is_symlink():
        raise ValueError(f"unsafe path {path}")
    if not path.exists():
        path.mkdir(mode=mode)
        os.chown(path,uid,gid)
    if not path.is_dir() or path.stat().st_uid != uid:
        raise ValueError(f"ownership conflict {path}")
    os.chown(path,uid,gid)
    os.chmod(path,mode)


@contextmanager
def locked():
    """Exclude other lifecycle operations using a root-owned regular lock inode."""
    fd = os.open(LOCK,os.O_NOFOLLOW | os.O_CREAT | os.O_RDWR,0o600)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid or info.st_mode & 0o077:
            raise ValueError("unsafe lifecycle lock")
        fcntl.flock(fd,fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield
    finally:
        os.close(fd)


def identity(journal: dict, manifest: dict):
    """Create or verify the journaled non-login account; reject pre-existing collisions.

    :param journal: Mutable root-owned pending run record preserved across interruptions.
    :param manifest: Last successfully verified release and identity inventory.
    """
    expected = manifest.get("uid",journal.get("uid"))
    try:
        user = pwd.getpwnam(SERVICE)
    except KeyError:
        if expected is not None:
            raise ValueError("recorded service identity missing")
        try:
            grp.getgrnam(SERVICE)
        except KeyError:
            pass
        else:
            raise ValueError("unowned group collision")
        journal["creating_user"] = True
        save(LIFE/"state.json",journal)
        command(["/usr/sbin/useradd","--system","--user-group","--no-create-home","--home-dir",str(STATE),"--shell","/usr/sbin/nologin",SERVICE])
        user = pwd.getpwnam(SERVICE)
    if (expected is None and not journal.get("creating_user")) or (expected is not None and expected != user.pw_uid):
        raise ValueError("unowned service account")
    if not user.pw_uid or not user.pw_gid or grp.getgrgid(user.pw_gid).gr_name != SERVICE or user.pw_shell != "/usr/sbin/nologin" or user.pw_gid != manifest.get("gid",user.pw_gid) or set(os.getgrouplist(SERVICE,user.pw_gid)) != {user.pw_gid}:
        raise ValueError("unsafe runtime identity")
    journal["uid"] = user.pw_uid
    save(LIFE/"state.json",journal)
    return user


def as_service(argv, **kwargs):
    """Run an installed command with the dedicated service privileges.

    :param argv: Command and individual argument strings; no shell parsing.
    :param kwargs: Keyword arguments forwarded to the underlying command or supplied by the fixture caller.
    """
    return command(["/usr/sbin/runuser","-u",SERVICE,"--",*argv],**kwargs)


def display(record: dict) -> None:
    """Render status words and conditional ANSI color without exposing arbitrary diagnostic output.

    :param record: Sanitized check ID and PASSED, FAILED or WARNING outcome.
    """
    state = record["state"]
    color = {"PASSED":"32","WARNING":"33","FAILED":"31"}[state]
    word = f"\033[{color}m{state}\033[0m" if sys.stdout.isatty() and "NO_COLOR" not in os.environ else state
    print(word,record["id"],flush=True)


def warning_decision() -> str:
    """Read one bounded controlling-terminal decision. Timeout, EOF and empty input abort."""
    try:
        fd = os.open("/dev/tty",os.O_RDWR)
        try:
            os.write(fd,b"WARNING cache-headroom: cache free space is below 256 MiB. Downloads may fail. Free space and retry. [c]ontinue this run, [r]etry, [a]bort (default) > ")
            if select.select([fd],[],[],60)[0]:
                answer = os.read(fd,64)
                return answer.decode("ascii",errors="replace").strip().lower() or ("a" if answer else "missing")
        finally:
            os.close(fd)
    except OSError:
        pass
    return "missing"


def checks(release: Path, phase: str, journal: dict) -> None:
    """Run installed checks as the runtime identity and persist each phase and warning decision.

    :param release: Immutable absolute release directory selected for this operation.
    :param phase: Installed preflight or smoke probe group.
    :param journal: Mutable root-owned pending run record preserved across interruptions.
    """
    while True:
        started = time.monotonic()
        probe = as_service([release/"venv/bin/python","-I",release/"host-tests/check.py",phase],capture=True,check=False,timeout=30)
        records = json.loads(probe.stdout) if probe.stdout else []
        if probe.returncode or not records:
            records.append(dict(id="required-"+phase,state="FAILED"))
        for record in records:
            display(record)
        report_path = LIFE/"reports"/(journal["run"]+".json")
        report = read(report_path)
        result = dict(phase=phase,checks=records,revision=journal["revision"],identity=SERVICE,duration_ms=round((time.monotonic()-started)*1000))
        report.setdefault("phases",[]).append(result)
        save(report_path,report)
        if any(r["state"] == "FAILED" for r in records):
            report.update(outcome="failed",exit_code=1)
            save(report_path,report)
            raise ValueError("required host check failed")
        retry = False
        for item in records:
            if item["state"] == "WARNING":
                answer = warning_decision()
                item["decision"] = answer if answer in ("r","c") else "a"
                save(report_path,report)
                if answer == "r":
                    retry = True
                    break
                if answer != "c":
                    code = 3 if answer == "missing" else 2
                    report.update(outcome="aborted",exit_code=code)
                    save(report_path,report)
                    raise SystemExit(code)
                journal["warnings"] = True
        if not retry:
            print(" ".join(f"{state}={sum(r['state']==state for r in records)}" for state in ("PASSED","WARNING","FAILED")))
            report.update(outcome="checks_completed",exit_code=0)
            save(report_path,report)
            return


def retire_checkout(before: str, after: str, journal: dict) -> None:
    """Protect Git-tracked paths removed by fast-forward, including links and renamed files.

    :param before: Full verified original Git commit ID.
    :param after: Full verified incoming Git commit ID.
    :param journal: Mutable root-owned pending run record preserved across interruptions.
    """
    version = git("show",after+":VERSION")
    match = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)(?:[-+][a-zA-Z0-9.+-]+)?",version)
    if not match:
        raise ValueError("invalid incoming version")
    suffix = ".removed-in-v-"+"-".join(match.groups())+".backup"
    files = git("diff","--no-renames","--diff-filter=D","--name-only","-z",before,after,binary=True).split(b"\0")
    for name in filter(None,files):
        relative = Path(os.fsdecode(name))
        source = ROOT/relative
        backup = LIFE/"backups"/journal["run"]/"checkout"/relative.parent/(relative.name+suffix)
        backup.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
        is_link = source.is_symlink()
        data = os.fsencode(os.readlink(source)) if is_link else source.read_bytes()
        if os.path.lexists(backup):
            old = os.fsencode(os.readlink(backup)) if backup.is_symlink() else backup.read_bytes()
            if old != data or backup.is_symlink() != is_link:
                raise ValueError("retirement collision")
        elif is_link:
            backup.symlink_to(os.fsdecode(data))
        else:
            atomic(backup,data)
        info = source.lstat()
        journal.setdefault("retired",{})[str(source)] = dict(backup=str(backup),sha256=hashlib.sha256(data).hexdigest(),mode=stat.S_IMODE(info.st_mode),uid=info.st_uid,gid=info.st_gid,previous=before,revision=after)
        save(LIFE/"state.json",journal)


def bootstrap_wheel() -> Path:
    """Verify the offline pip artifact before any code from it can execute.

    :returns: The exact universal wheel pinned by the reviewed build lock.
    :raises ValueError: If the lock is ambiguous or the wheel fails verification.
    """
    lock = (ROOT/"requirements-build.lock").read_text(encoding="utf8")
    pins = re.findall(r"^pip==([0-9.]+) --hash=sha256:([0-9a-f]{64})$",lock,re.MULTILINE)
    if len(pins) != 1:
        raise ValueError("expected one pinned pip wheel in requirements-build.lock")
    version, digest = pins[0]
    wheel = ROOT/"wheelhouse"/f"pip-{version}-py3-none-any.whl"
    if hashlib.sha256(wheel.read_bytes()).hexdigest() != digest:
        raise ValueError("offline pip wheel checksum mismatch")
    return wheel


def bootstrap(python: Path) -> None:
    """Seed a new virtual environment using only the verified offline build lock.

    :param python: Interpreter inside the candidate environment created without pip.
    """
    # Execute pip in isolated mode. Ignore the visible zip distribution when installing pip itself.
    launch = "import runpy,sys; sys.path.insert(0,sys.argv.pop(1)); runpy.run_module('pip',run_name='__main__')"
    command([python,"-I","-c",launch,bootstrap_wheel(),"--disable-pip-version-check","install","--no-index","--ignore-installed","--no-deps","--only-binary=:all:","--require-hashes","--find-links",ROOT/"wheelhouse","-r",ROOT/"requirements-build.lock"])


def stage(release: Path, revision: str) -> None:
    """Prepare an offline release from approved wheels. Incomplete attempts can be resumed.

    :param release: Immutable absolute release directory selected for this operation.
    :param revision: Full verified checkout commit ID.
    """
    if (release/"READY").exists():
        if (release/"REVISION").read_text().strip() != revision:
            raise ValueError("release identity mismatch")
        return
    directory(release,mode=0o755)
    command([sys.executable,"-I","-m","venv","--without-pip",release/"venv"])
    python = release/"venv/bin/python"
    bootstrap(python)
    shutil.copyfile(ROOT/"requirements-build.lock",release/"requirements-build.lock")
    for locks in ("requirements-runtime.lock","requirements-product.lock"):
        command([python,"-I","-m","pip","--disable-pip-version-check","install","--no-index","--no-deps","--only-binary=:all:","--require-hashes","--find-links",ROOT/"wheelhouse","-r",ROOT/locks])
        shutil.copyfile(ROOT/locks,release/locks)
    command([python,"-I","-m","pip","check"])
    directory(release/"host-tests",mode=0o755)
    directory(release/"bin",mode=0o755)
    atomic(release/"bin/messenger-read-only",(ROOT/"messenger-read-only").read_bytes(),0o755)
    atomic(release/"host-tests/check.py",(ROOT/"tests/host/check.py").read_bytes(),0o644)
    atomic(release/"REVISION",(revision+"\n").encode(),0o644)
    # venv contents are immutable to the service but its interpreter and modules must be readable.
    for path in (release/"venv").rglob("*"):
        if not path.is_symlink():
            os.chmod(path,0o755 if path.is_dir() or path.stat().st_mode & 0o100 else 0o644)
    os.chmod(release/"venv",0o755)
    atomic(release/"READY",b"complete\n",0o644)


def migrate_state(exe: Path, manifest: dict, revision: str) -> None:
    """Stop the old writer before introducing delivery settlement timestamps.

    :param exe: Staged executable after validation of the configuration and unit.
    :param manifest: Last successful installation record, empty on first installation.
    :param revision: Target Git revision. Unchanged reruns keep the running service.
    :raises subprocess.CalledProcessError: Stop or migration failed. Retry before activation.
    """
    if manifest and manifest.get("revision") != revision and UNIT.exists():
        command(["/usr/bin/systemctl","stop",UNIT.name])
    as_service([exe,"migrate"])


def reconcile(action: str, revision: str) -> None:
    """Journal provisioning, prepare compatible schema, activate and verify before completion.

    :param action: One of install, update or host-check.
    :param revision: Full verified checkout commit ID.
    """
    directory(LIFE)
    for sub in ("backups","reports","staging"):
        directory(LIFE/sub)
    manifest = read(LIFE/"manifest.json")
    journal = read(LIFE/"state.json")
    if action == "host-check":
        if not manifest:
            raise ValueError("no completed installation")
        check_run = dict(run=uuid.uuid4().hex,revision=manifest["revision"])
        for phase in ("preflight","smoke"):
            checks(BASE/"current",phase,check_run)
        print("Completed with accepted warnings" if check_run.get("warnings") else "All checks passed")
        return
    if not journal or journal.get("phase") == "complete":
        journal = dict(run=uuid.uuid4().hex,revision=revision,phase="prepare",retired={},previous=manifest.get("revision"))
    save(LIFE/"state.json",journal)
    if action == "update":
        if not manifest:
            raise ValueError("run install first")
        git("fetch","--no-tags")
        target = journal.get("target") or git("rev-parse","@{upstream}")
        git("merge-base","--is-ancestor",revision,target)
        if revision != target:
            journal["target"] = target
            retire_checkout(revision,target,journal)
            git("merge","--ff-only",target)
            # Re-enter the new wrapper; OS closes the old close-on-exec lock descriptor.
            os.execv(ROOT/"update",["update",*sys.argv[2:]])
    journal["revision"] = revision
    user = identity(journal,manifest)
    directory(BASE,mode=0o755)
    directory(BASE/"releases",mode=0o755)
    directory(ETC,gid=user.pw_gid,mode=0o750)
    directory(ETC/"secrets",gid=user.pw_gid,mode=0o750)
    for root in (STATE,CACHE):
        directory(root,user.pw_uid,user.pw_gid,0o750)
    # Create descendants under service-writable parents only as the service identity.
    as_service(["/usr/bin/install","-d","-m","0700",STATE/"sessions",CACHE/"attachments"])
    release = BASE/"releases"/revision
    stage(release,revision)
    cfg = ETC/"config.ini"
    if cfg.is_symlink() or (cfg.exists() and (not cfg.is_file() or cfg.stat().st_uid or stat.S_IMODE(cfg.stat().st_mode) != 0o640 or cfg.stat().st_gid != user.pw_gid)):
        raise ValueError("unsafe config ownership or mode")
    original = cfg.read_bytes() if cfg.exists() else b""
    merge = runpy.run_path(str(ROOT/"scripts/config_migration.py"))["merged"]
    candidate = merge(original,(ROOT/"config.example.ini").read_bytes())
    exe = release/"venv/bin/messenger-read-only"
    staged_cfg = ETC/("config-"+journal["run"]+".pending")
    atomic(staged_cfg,candidate,0o640,user.pw_gid)
    as_service([exe,"--config",staged_cfg,"config-check"])
    unit = (ROOT/"deploy"/UNIT.name).read_bytes()
    unit_changed = not UNIT.exists() or UNIT.read_bytes() != unit
    if UNIT.is_symlink() or (unit_changed and UNIT.exists() and hashlib.sha256(UNIT.read_bytes()).hexdigest() not in (manifest.get("unit_sha256"),journal.get("unit_sha256"))):
        raise ValueError("unit ownership or local modification conflict")
    stage_dir = LIFE/"staging"/journal["run"]
    directory(stage_dir)
    atomic(stage_dir/UNIT.name,unit.replace(os.fsencode(BASE/"current"),os.fsencode(release)))
    command(["/usr/bin/systemd-analyze","verify",stage_dir/UNIT.name])
    confighash = hashlib.sha256(candidate).hexdigest()
    restart = manifest.get("revision") != revision or manifest.get("config_sha256") != confighash or unit_changed
    journal.update(phase="activation_pending",restart=restart or journal.get("restart",False),unit_sha256=hashlib.sha256(unit).hexdigest(),reload=unit_changed or journal.get("reload",False))
    save(LIFE/"state.json",journal)
    if candidate != original:
        backup_dir = LIFE/"backups"/journal["run"]
        directory(backup_dir)
        if original and not (backup_dir/"config.ini").exists():
            atomic(backup_dir/"config.ini",original)
        atomic(cfg,candidate,0o640,user.pw_gid)
    staged_cfg.unlink()
    migrate_state(exe,manifest,revision)
    checks(release,"preflight",journal)
    if unit_changed:
        atomic(UNIT,unit,0o644)
    if journal["reload"]:
        command(["/usr/bin/systemctl","daemon-reload"])
    link = BASE/"current"
    if link.exists() and not link.is_symlink():
        raise ValueError("unmanaged release path")
    if not link.is_symlink() or link.resolve() != release:
        staged = BASE/("switch-"+journal["run"])
        staged.unlink(missing_ok=True)
        staged.symlink_to(release,target_is_directory=True)
        staged.replace(link)
    command(["/usr/bin/systemctl","enable",UNIT.name])
    command(["/usr/bin/systemctl","restart" if journal["restart"] else "start",UNIT.name])
    for _ in range(20):
        # Wait for HTTP startup before the required smoke phase. Each request has its own deadline.
        import urllib.request
        settings = configparser.ConfigParser(interpolation=None)
        settings.read(cfg)
        port = settings.getint("server","port",fallback=8765)
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/ready",timeout=1) as response:
                if response.status == 200:
                    break
        except OSError:
            time.sleep(0.5)
    checks(release,"smoke",journal)
    as_service([exe,"status"],capture=True)
    pid = int(command(["/usr/bin/systemctl","show","--property=MainPID","--value",UNIT.name],capture=True).stdout)
    if pid <= 0 or Path(f"/proc/{pid}").stat().st_uid != user.pw_uid:
        raise ValueError("unexpected running identity")
    inventory = [str(p) for p in (BASE,ETC,STATE,CACHE,LIFE,UNIT,LOCK,Path("/run")/SERVICE)]
    installed = {}
    for path in (cfg,UNIT,link,*release.rglob("*")):
        info = path.lstat()
        installed[str(path)] = dict(uid=info.st_uid,gid=info.st_gid,mode=stat.S_IMODE(info.st_mode),target=os.readlink(path) if path.is_symlink() else None)
    save(LIFE/"manifest.json",dict(revision=revision,uid=user.pw_uid,gid=user.pw_gid,paths=inventory,installed=installed,config_sha256=confighash,unit_sha256=journal["unit_sha256"],retired={**manifest.get("retired",{}),**journal["retired"]}))
    journal.update(phase="complete",restart=False,reload=False)
    save(LIFE/"state.json",journal)
    print("Completed with accepted warnings" if journal.get("warnings") else "All checks passed",revision)


def host_packages() -> str:
    """Inventory installed platform dependencies and their exact repository provenance.

    :returns: Sorted NEVRA, repository and license records for operator review.
    :raises ValueError: An inventory query fails or omits a required package.
    """
    tools = ["/usr/bin/bash","/usr/bin/git","/usr/bin/systemctl","/usr/bin/rpm","/usr/bin/dnf5","/usr/bin/ls","/usr/sbin/runuser","/usr/sbin/useradd","/usr/bin/python3.14"]
    ownership = command(["/usr/bin/rpm","-qf","--qf",r"%{NAME}\n",*tools],capture=True,check=False)
    if ownership.returncode:
        raise ValueError(f"RPM tool ownership query failed: {ownership.stdout.strip()} {ownership.stderr.strip()}")
    packages = sorted(set([*ownership.stdout.splitlines(),"sqlite-libs","tzdata","ca-certificates","python3-libs"]))
    installed = command(["/usr/bin/rpm","-q","--qf",r"%{NAME}\n",*packages],capture=True,check=False)
    if installed.returncode:
        details = [line for line in installed.stdout.splitlines() if line not in packages]
        details.append(installed.stderr.strip())
        message = " ".join(filter(None,details)) or "no diagnostic output"
        raise ValueError(f"RPM inventory failed: {message}. Recheck with: rpm -q {' '.join(packages)}")
    records = command(["/usr/bin/dnf5","--cacheonly","repoquery","--installed","--queryformat",r"%{name}|%{full_nevra}|%{from_repo}|%{license}\n",*packages],capture=True).stdout.splitlines()
    if {line.partition("|")[0] for line in records} != set(packages):
        missing = set(packages) - {line.partition("|")[0] for line in records}
        raise ValueError(f"DNF inventory mismatch. Missing packages: {sorted(missing)}")
    return "\n".join(sorted(records))+"\n"


def approve_packages(inventory: str) -> None:
    """Record explicit target RPM approval; unchanged reruns reuse the exact reviewed set.

    :param inventory: Package versions and repository origins observed on this host.
    """
    directory(LIFE)
    path = LIFE/"rpm-inventory.txt"
    if path.is_file() and path.read_text() == inventory:
        return
    print("Target Fedora package inventory for full dependency review before approval",inventory,sep="\n",flush=True)
    if not sys.stdin.isatty() or input("Approve these installed RPM versions and sources? [yes/no] ").strip().lower() != "yes":
        raise ValueError("target RPM inventory requires operator approval")
    atomic(path,inventory.encode())


def main() -> None:
    """Validate invocation, host, checkout and target prerequisites before provisioning."""
    parser = argparse.ArgumentParser()
    parser.add_argument("action",choices=["install","update","host-check"])
    parser.add_argument("--dry-run",action="store_true")
    parser.add_argument("--verbose",action="store_true")
    args = parser.parse_args()
    os.umask(0o077)
    if os.geteuid() or Path.cwd().resolve() != (ROOT/"scripts" if args.action == "host-check" else ROOT):
        raise ValueError("root and physical checkout working directory required")
    os_info = platform.freedesktop_os_release()
    if (os_info["ID"],os_info["VERSION_ID"],platform.machine()) != ("fedora","43","x86_64") or sys.version_info[:2] != (3,14):
        raise ValueError("requires Fedora 43 x86_64 and CPython 3.14")
    if ROOT.stat().st_mode & 0o022 or git("status","--porcelain"):
        raise ValueError("requires trusted clean checkout")
    owner = ROOT.stat().st_uid
    seen = set()
    for name in filter(None,git("ls-files","-z",binary=True).split(b"\0")):
        path = ROOT/os.fsdecode(name)
        while path != ROOT and path not in seen:
            info = path.lstat()
            if info.st_uid not in (0,owner) or (not path.is_symlink() and info.st_mode & 0o022) or not path.resolve().is_relative_to(ROOT):
                raise ValueError("unsafe tracked file or parent directory")
            seen.add(path)
            path = path.parent
    revision = git("rev-parse","HEAD")
    if not re.fullmatch(r"[a-f0-9]{40,64}",revision):
        raise ValueError("invalid revision")
    bootstrap_wheel()
    rpms = host_packages()
    if args.verbose or args.dry_run:
        print(revision,rpms,sep="\n")
    if args.dry_run:
        print("Plan: validate configuration and migrations, preflight, activate, then smoke test.")
        return
    with locked():
        approve_packages(rpms)
        reconcile(args.action,revision)


if __name__ == "__main__":
    try:
        main()
    except (OSError,ValueError,subprocess.SubprocessError) as exc:
        print("Lifecycle failed:",exc,file=sys.stderr)
        sys.exit(1)
