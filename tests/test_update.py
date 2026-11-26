"""Tests update.py without network: fetch() is replaced, every scenario gets a clean home folder.

Run: python3 -I tests/test_update.py skills/juz40-design-review
"""
import hashlib
import importlib.util
import os
import stat
import sys
import tempfile
import time
import zipfile
from pathlib import Path

SKILL = Path(sys.argv[1]).resolve()
results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print("PASS" if ok else "FAIL", name, "" if ok else str(detail)[:300])


def load_module():
    spec = importlib.util.spec_from_file_location("update_under_test", SKILL / "scripts" / "update.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


REQUIRED = load_module().REQUIRED_FILES


def files_for(version, script="print('v1')"):
    files = {name: f"{name} {version}" for name in REQUIRED if not name.startswith("scripts/")}
    files.update({name: script for name in REQUIRED if name.startswith("scripts/")})
    files["VERSION"] = version + "\n"
    files["CHANGELOG.md"] = f"# Изменения\n\n## {version}\n\n- Новое в {version}\n- Ещё пункт\n\n## 0.0.1\n\n- Старое\n"
    return files


def make_skill(folder, version, script="print('v1')"):
    for name, text in files_for(version, script).items():
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    return folder


def make_package(path, version, script="print('v1')", extra=None, skip=(), link=False):
    with zipfile.ZipFile(path, "w") as archive:
        def add(name, text, attr=None):
            info = zipfile.ZipInfo(name, date_time=(2026, 1, 1, 0, 0, 0))
            if attr is not None:
                info.external_attr = attr
            archive.writestr(info, text)
        for name, text in files_for(version, script).items():
            if name not in skip:
                add(f"juz40-design-review/{name}", text)
        for name, text in (extra or {}).items():
            add(name, text)
        if link:
            add("juz40-design-review/scripts/link.py", "/etc/passwd", (stat.S_IFLNK | 0o777) << 16)


def scenario(remote="2.1.0", package=None, own_version="2.0.0", own_script="print('v1')",
             current_version=None, offline=False, broken_current=False):
    root = Path(tempfile.mkdtemp())
    os.environ["JUZ40_REVIEW_HOME"] = str(root / "home")
    os.environ.pop("JUZ40_REVIEW_NO_UPDATE", None)
    module = load_module()
    own = make_skill(root / "bundled", own_version, own_script)
    module.HOME.mkdir(parents=True)
    if current_version:
        make_skill(module.CURRENT, current_version, own_script)
    if broken_current:
        (module.CURRENT / "SKILL.md").unlink()

    def fake_fetch(url, target):
        if offline:
            raise module.Offline("no network")
        if url == module.VERSION_URL:
            Path(target).write_text(remote + "\n")
        elif package == "garbage":
            Path(target).write_text("not a zip")
        else:
            make_package(target, **(package or {"version": remote}))

    module.fetch = fake_fetch
    return module, own, root


m, own, _ = scenario()
r = m.run(own)
check("text-only update installs without asking", r["status"] == "updated" and r["version"] == "2.1.0" and r["reread"], r)
check("changelog of the new version returned", r.get("changes") == ["Новое в 2.1.0", "Ещё пункт"], r.get("changes"))
check("staging and lock removed", not list(m.HOME.glob("staging-*")) and not m.LOCK.exists(), list(m.HOME.iterdir()))
check("run from installed copy stops the reread loop", m.run(m.CURRENT)["reread"] is False)

m, own, _ = scenario(package={"version": "2.1.0", "script": "print('v2')"})
r = m.run(own)
check("script change waits for approval", r["status"] == "needs_approval" and r["changed_scripts"] and r["version"] == "2.0.0" and not m.CURRENT.exists(), r)
wrong = m.run(own, approve="0" * 64)
check("wrong approval does not install", wrong["status"] == "needs_approval" and not m.CURRENT.exists(), wrong)
approved = m.run(own, approve=r["approve"])
check("approval installs the exact package", approved["status"] == "updated" and approved["version"] == "2.1.0", approved)

m, own, _ = scenario(remote="2.2.0", current_version="2.1.0")
r = m.run(own)
check("previous version kept for rollback", r["status"] == "updated" and (m.PREVIOUS / "VERSION").read_text().strip() == "2.1.0", r)

m, own, _ = scenario()
m.LOCK.write_text("")
r = m.run(own)
check("fresh lock skips the update", r["status"] == "skipped" and not m.CURRENT.exists(), r)
old = time.time() - 600
os.utime(m.LOCK, (old, old))
check("stale lock is ignored", m.run(own)["status"] == "updated")

m, own, _ = scenario()
os.environ["JUZ40_REVIEW_NO_UPDATE"] = "1"
r = m.run(own)
os.environ.pop("JUZ40_REVIEW_NO_UPDATE")
check("updates can be turned off", r["status"] == "disabled" and not m.CURRENT.exists(), r)

m, own, _ = scenario(offline=True)
r = m.run(own)
check("offline keeps working", r["status"] == "offline" and r["path"] == str(own), r)

m, own, _ = scenario(remote="1.9.0")
check("older remote never downgrades", m.run(own)["version"] == "2.0.0" and not m.CURRENT.exists())

m, own, _ = scenario(remote="latest")
check("bad version text is skipped", m.run(own)["status"] == "skipped")

bad = {
    "version mismatch": {"version": "2.0.5"},
    "path traversal": {"version": "2.1.0", "extra": {"juz40-design-review/../../evil.py": "x"}},
    "absolute path": {"version": "2.1.0", "extra": {"/tmp/juz40-evil.py": "x"}},
    "file outside skill": {"version": "2.1.0", "extra": {"other/evil.py": "x"}},
    "shell script": {"version": "2.1.0", "extra": {"juz40-design-review/scripts/run.sh": "x"}},
    "symlink": {"version": "2.1.0", "link": True},
    "missing file": {"version": "2.1.0", "skip": ("scripts/preflight.py",)},
}
for name, package in bad.items():
    m, own, root = scenario(package=package, current_version="2.0.1")
    before = (m.CURRENT / "VERSION").read_text()
    r = m.run(own)
    escaped = list(root.rglob("evil.py")) + list(Path("/tmp").glob("juz40-evil.py"))
    kept = (m.CURRENT / "VERSION").read_text() == before
    check(f"rejected: {name}", r["status"] == "skipped" and kept and not escaped and not list(m.HOME.glob("staging-*")), r)

m, own, _ = scenario(package="garbage")
check("rejected: corrupted archive", m.run(own)["status"] == "skipped")

m, own, _ = scenario(remote="2.0.0", own_version="2.3.0", current_version="2.1.0")
r = m.run(own)
check("newer bundled copy wins over old installed", r["path"] == str(own) and not r["reread"], r)

m, own, _ = scenario(remote="2.0.0", current_version="2.5.0", broken_current=True)
check("broken installed copy is ignored", m.run(own)["path"] == str(own))

print(f"\n{sum(results)}/{len(results)} passed")
sys.exit(0 if all(results) else 1)
