"""Bender adaptation of ToccoForge Cost Guard, with zero extra budget."""
import ast
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
EFFECTS = {"bender/browser.mjs", "bender/upload.py", "bender/__main__.py",
           "bender/studio.py", "bender/importer.py", "bender/static/app.js", "bender/static/sw.js",
           "bender/web_display.py"}
OPTIONAL_WEB_PACKAGES = ["nginx", "novnc", "tigervnc-standalone-server", "websockify", "x11-utils", "xauth"]
NODE_IMPORTS = {"node:child_process", "node:crypto", "node:readline", "node:string_decoder"}
MONSIEUR_ORIGIN = "https://www.monsieur-cuisine.com"
PORTABLE_NODE = Path("runtime/win-x64/node.exe")
PORTABLE_LICENSE = Path("licenses/nodejs-LICENSE.txt")
URLS = re.compile(r'https?://[^\s\x22\x27`<>]+')
CONFIG_NAMES = {"package.json", "pyproject.toml", "Pipfile", "Dockerfile", "compose.yaml", "compose.yml",
                "wrangler.toml", "wrangler.json", "wrangler.jsonc"}


def check_portable_runtime(entry):
    if (not isinstance(entry, dict)
            or set(entry) != {"version", "sha256", "license_sha256"}
            or not re.fullmatch(r"24\.\d+\.\d+", entry["version"])):
        raise ValueError("Versione del runtime Node.js portatile non approvata.")
    if not (ROOT / "runtime").exists():
        return
    for path, digest in ((PORTABLE_NODE, entry["sha256"]), (PORTABLE_LICENSE, entry["license_sha256"])):
        target = ROOT / path
        if target.is_symlink() or not target.is_file():
            raise ValueError(f"File del runtime portatile assente: {path.name}.")
        with target.open("rb") as source:
            if hashlib.file_digest(source, "sha256").hexdigest() != digest:
                raise ValueError(f"Impronta del runtime portatile non valida: {path.name}.")


def verify():
    policy = json.loads((ROOT / "cost-policy.json").read_text(encoding="utf-8"))
    if (type(policy.get("budget_eur")) is not int or policy["budget_eur"] != 0
            or policy.get("dependencies") != {}
            or policy.get("optional_web_system_packages") != OPTIONAL_WEB_PACKAGES
            or policy.get("runtime_origins") != [MONSIEUR_ORIGIN]
            or set(policy.get("reviewed_files", {})) != EFFECTS):
        raise ValueError("Politica di spesa Bender non valida.")
    check_portable_runtime(policy.get("portable_node_win_x64"))
    for name in ROOT.iterdir():
        if name.name in CONFIG_NAMES or name.name.startswith("requirements") or name.suffix == ".tf":
            raise ValueError(f"Configurazione o dipendenza da revisionare: {name.name}.")
    for relative, expected in policy["reviewed_files"].items():
        target = ROOT / relative
        if target.is_symlink() or hashlib.sha256(target.read_bytes()).hexdigest() != expected:
            raise ValueError(f"Effetti di rete o scrittura da revisionare: {relative}.")
    for path in (ROOT / "bender").iterdir():
        if path.suffix not in {".py", ".mjs", ".js"}:
            continue
        if path.is_symlink():
            raise ValueError(f"Link simbolico da revisionare: {path.name}.")
        src = path.read_text(encoding="utf-8")
        for url in URLS.findall(src):
            parts = urlsplit(url)
            if parts.scheme == "http" and (parts.hostname in {"localhost", "127.0.0.1"}
                                          or (path.name in {"studio.py", "cost_guard.py"} and url == "http://{host}")):
                continue
            if f"{parts.scheme}://{parts.netloc}" != MONSIEUR_ORIGIN:
                raise ValueError(f"Origine esterna da revisionare: {path.name}.")
        if path.suffix == ".py":
            for node in ast.walk(ast.parse(src)):
                if isinstance(node, ast.Import):
                    names = [entry.name for entry in node.names]
                elif isinstance(node, ast.ImportFrom) and node.level == 0:
                    names = [node.module]
                else:
                    continue
                if any(name.split(".")[0] not in sys.stdlib_module_names for name in names):
                    raise ValueError(f"Dipendenza esterna da revisionare: {path.name}.")
        elif path.name == "browser.mjs":
            imports = set(re.findall(r'^import .*? from "([^"]+)"', src, re.MULTILINE))
            if imports != NODE_IMPORTS:
                raise ValueError("Dipendenze browser da revisionare.")
        else:
            raise ValueError(f"Nuovo sorgente browser da revisionare: {path.name}.")


def main():
    if sys.argv[1:] not in (["check"], ["ci"]):
        print("Uso: python -m bender.cost_guard check | ci", file=sys.stderr)
        return 2
    try:
        verify()
    except (OSError, ValueError, TypeError, KeyError) as error:
        print(f"Cost Guard · BLOCCO: {error}", file=sys.stderr)
        return 2
    print("Cost Guard · budget aggiuntivo 0,00 €.", flush=True)
    if sys.argv[1] == "ci":
        return subprocess.run([sys.executable, "-B", "-m", "unittest", "discover", "-s", "tests"],
                              cwd=ROOT, check=False).returncode
    return 0


if __name__ == "__main__":
    sys.exit(main())
