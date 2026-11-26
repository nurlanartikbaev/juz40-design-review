#!/usr/bin/env python3
"""Проверяет репозиторий фронтенда до и после правок.

Команды:
  check [--root DIR] [--out FILE]   профиль проекта и препятствия
  diff --base SHA [--root DIR]      какие изменённые файлы можно оставить

Печатает JSON. Только стандартная библиотека Python 3.9+.
"""
import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

SKIP_DIRS = {"node_modules", "dist", ".angular", ".git", ".nx", "coverage", "tmp", ".cache", "out-tsc"}
PROTECTED_BRANCH = re.compile(r"^(main|master|develop|dev|release/.+|hotfix/.+)$")
UI_LIBRARIES = ["@angular/material", "@angular/cdk", "primeng", "ng-zorro-antd", "@taiga-ui/core", "@ionic/angular"]
I18N_LIBRARIES = ["@ngx-translate/core", "@jsverse/transloco", "@ngneat/transloco", "@angular/localize"]
STYLE_SUFFIXES = {".scss", ".css", ".sass", ".less"}
CODE_SUFFIXES = {".html", ".ts", ".scss", ".css", ".sass", ".less"}
I18N_SUFFIXES = {".json", ".xlf", ".xliff", ".po"}
FORBIDDEN_NAMES = {
    "package.json", "package-lock.json", "yarn.lock", "pnpm-lock.yaml", "bun.lockb", "npm-shrinkwrap.json",
    "angular.json", "nx.json", "project.json", "workspace.json", ".npmrc", ".yarnrc", ".yarnrc.yml",
}
FORBIDDEN_PARTS = {".github", ".gitlab", ".claude", ".husky", ".vscode", "environments"}
GLOBAL_STYLE = re.compile(r"(^|/)(styles?|theme|themes|tokens|variables|_variables|_tokens|abstracts)(/|\.|$)", re.I)
MAX_FILES = 6000


def run_git(root, *args):
    done = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, timeout=30)
    return done.returncode, done.stdout.strip()


def walk(root, suffixes):
    count = 0
    stack = [root]
    while stack:
        folder = stack.pop()
        try:
            entries = sorted(folder.iterdir())
        except OSError:
            continue
        for entry in entries:
            if entry.is_dir():
                if entry.name not in SKIP_DIRS and not entry.name.startswith("."):
                    stack.append(entry)
            elif entry.suffix in suffixes:
                count += 1
                if count > MAX_FILES:
                    return
                yield entry


def read(path):
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def load_json(path):
    try:
        return json.loads(read(path))
    except ValueError:
        return None


def clean_version(spec):
    match = re.search(r"\d+(\.\d+){0,2}", spec or "")
    return match.group(0) if match else None


def normalize_color(value):
    value = value.strip().lower()
    match = re.fullmatch(r"#([0-9a-f]{3})", value)
    if match:
        return "#" + "".join(c * 2 for c in match.group(1))
    return value


def collect_tokens(root):
    by_value = {}
    names = 0
    pattern = re.compile(r"(--[A-Za-z0-9_-]+|\$[A-Za-z0-9_-]+)\s*:\s*([^;{}\n]+);")
    for path in walk(root, STYLE_SUFFIXES):
        for name, value in pattern.findall(read(path)):
            value = normalize_color(value.replace("!default", "").strip())
            if not value or len(value) > 80:
                continue
            bucket = by_value.setdefault(value, [])
            if name not in bucket and len(bucket) < 20:
                bucket.append(name)
                names += 1
            if names >= 3000:
                return by_value, names
    return by_value, names


def detect_apps(root, angular):
    apps = []
    if angular:
        for name, project in (angular.get("projects") or {}).items():
            if project.get("projectType") == "application":
                serve = (project.get("architect") or project.get("targets") or {}).get("serve") or {}
                options = serve.get("options") or {}
                apps.append({"name": name, "root": project.get("root", ""), "port": options.get("port", 4200)})
    for path in walk(root, {".json"}):
        if path.name != "project.json":
            continue
        project = load_json(path) or {}
        if project.get("projectType") == "application":
            serve = (project.get("targets") or {}).get("serve") or {}
            options = serve.get("options") or {}
            apps.append({
                "name": project.get("name", path.parent.name),
                "root": str(path.parent.relative_to(root)),
                "port": options.get("port", 4200),
            })
    return apps


def cmd_check(args):
    root = Path(args.root).resolve()
    profile = {"root": str(root), "blockers": [], "warnings": []}
    code, top = run_git(root, "rev-parse", "--show-toplevel")
    profile["git"] = code == 0
    if code != 0:
        profile["blockers"].append("Папка не является git-репозиторием")
    else:
        _, branch = run_git(root, "rev-parse", "--abbrev-ref", "HEAD")
        _, head = run_git(root, "rev-parse", "HEAD")
        _, status = run_git(root, "status", "--porcelain")
        dirty = [line[3:] for line in status.splitlines() if line.strip()]
        profile.update({
            "branch": branch,
            "head": head,
            "protected_branch": bool(PROTECTED_BRANCH.match(branch)),
            "clean": not dirty,
            "dirty_files": dirty[:20],
        })
        if dirty:
            profile["blockers"].append("Есть незакоммиченные изменения")

    package = load_json(root / "package.json") or {}
    deps = {**package.get("dependencies", {}), **package.get("devDependencies", {})}
    angular = load_json(root / "angular.json")
    nx = (root / "nx.json").exists()
    angular_version = clean_version(deps.get("@angular/core"))
    profile["angular"] = None
    if angular_version or angular or nx:
        mains = [p for p in walk(root, {".ts"}) if p.name == "main.ts"]
        html = list(walk(root, {".html"}))
        ts_files = [p for p in walk(root, {".ts"}) if not p.name.endswith(".spec.ts")]
        new_flow = sum(len(re.findall(r"@(if|for|switch)\s*\(", read(p))) for p in html)
        old_flow = sum(len(re.findall(r"\*ng(If|For|Switch)", read(p))) for p in html)
        signal_inputs = sum(len(re.findall(r"=\s*input(\.required)?\s*[<(]", read(p))) for p in ts_files)
        decorator_inputs = sum(len(re.findall(r"@Input\(", read(p))) for p in ts_files)
        if new_flow and old_flow:
            flow = "mixed"
        elif new_flow:
            flow = "@if"
        elif old_flow:
            flow = "*ngIf"
        else:
            flow = None
        profile["angular"] = {
            "version": angular_version,
            "nx": nx,
            "standalone": any("bootstrapApplication" in read(p) for p in mains),
            "control_flow": flow,
            "inputs": "signal" if signal_inputs > decorator_inputs else ("decorator" if decorator_inputs else None),
            "apps": detect_apps(root, angular),
        }
    else:
        profile["blockers"].append("Angular не найден: нет angular.json, nx.json и @angular/core")

    profile["ui_libraries"] = [f"{name}@{clean_version(deps[name])}" for name in UI_LIBRARIES if name in deps]
    i18n_files = [str(p.relative_to(root)) for p in walk(root, I18N_SUFFIXES)
                  if re.search(r"(^|/)(i18n|locale|locales|translations)(/|$)", str(p.relative_to(root)))]
    profile["i18n"] = {
        "libraries": [name for name in I18N_LIBRARIES if name in deps],
        "files": i18n_files[:30],
    }

    manager = "npm"
    for lock, name in (("pnpm-lock.yaml", "pnpm"), ("yarn.lock", "yarn"), ("bun.lockb", "bun")):
        if (root / lock).exists():
            manager = name
    scripts = package.get("scripts", {})

    def command(*names):
        for name in names:
            if name in scripts:
                return f"{manager} run {name}"
        return None

    profile["commands"] = {
        "serve": command("start", "serve"),
        "build": command("build"),
        "lint": command("lint"),
        "test": command("test"),
    }
    apps = (profile["angular"] or {}).get("apps") or []
    port = apps[0]["port"] if apps else 4200
    profile["dev_server"] = f"http://localhost:{port}"
    if nx and not profile["commands"]["serve"] and apps:
        profile["commands"]["serve"] = f"npx nx serve {apps[0]['name']}"
    if not profile["commands"]["build"]:
        profile["warnings"].append("В package.json нет скрипта build")
    if not profile["commands"]["lint"]:
        profile["warnings"].append("В package.json нет скрипта lint")
    if len(apps) > 1:
        profile["warnings"].append("В репозитории несколько приложений: спросите, какое проверять")

    tokens, count = collect_tokens(root)
    profile["tokens"] = {"count": count}
    full = dict(profile, tokens={"count": count, "by_value": tokens})
    if args.out:
        Path(args.out).expanduser().parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).expanduser().write_text(json.dumps(full, ensure_ascii=False, indent=2), encoding="utf-8")
        profile["profile_file"] = str(Path(args.out).expanduser())
    print(json.dumps(profile, ensure_ascii=False, indent=2))


def classify(path):
    parts = Path(path).parts
    name = Path(path).name
    suffix = Path(path).suffix
    if name in FORBIDDEN_NAMES or name.startswith(("tsconfig", ".env")) or FORBIDDEN_PARTS.intersection(parts):
        return "forbidden"
    if suffix in {".sh", ".yml", ".yaml", ".js", ".mjs", ".cjs"} and "app" not in parts:
        return "forbidden"
    if suffix in I18N_SUFFIXES and re.search(r"(^|/)(i18n|locale|locales|translations)(/|$)", path):
        return "i18n"
    if suffix in CODE_SUFFIXES and {"app", "lib", "libs"}.intersection(parts) and not GLOBAL_STYLE.search(path):
        return "libs" if "libs" in parts else "component"
    if suffix in STYLE_SUFFIXES or GLOBAL_STYLE.search(path) or "tailwind" in name:
        return "global"
    return "other"


def cmd_diff(args):
    root = Path(args.root).resolve()
    code, changed = run_git(root, "diff", "--name-only", args.base)
    if code != 0:
        print(json.dumps({"error": "Не удалось сравнить с базовым коммитом"}, ensure_ascii=False))
        sys.exit(1)
    _, untracked = run_git(root, "ls-files", "--others", "--exclude-standard")
    files = sorted(set(filter(None, changed.splitlines() + untracked.splitlines())))
    result = [{"path": path, "kind": classify(path)} for path in files]
    print(json.dumps({
        "base": args.base,
        "files": result,
        "forbidden": [f["path"] for f in result if f["kind"] == "forbidden"],
        "needs_confirmation": [f["path"] for f in result if f["kind"] in ("global", "libs", "other")],
    }, ensure_ascii=False, indent=2))


def main():
    if sys.version_info < (3, 9):
        print(json.dumps({"error": "Нужен Python 3.9 или новее"}, ensure_ascii=False))
        sys.exit(1)
    parser = argparse.ArgumentParser(description="Проверка репозитория фронтенда")
    commands = parser.add_subparsers(dest="command", required=True)
    check = commands.add_parser("check")
    check.add_argument("--root", default=".")
    check.add_argument("--out")
    diff = commands.add_parser("diff")
    diff.add_argument("--base", required=True)
    diff.add_argument("--root", default=".")
    args = parser.parse_args()
    {"check": cmd_check, "diff": cmd_diff}[args.command](args)


if __name__ == "__main__":
    main()
