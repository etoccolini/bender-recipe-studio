"""Build the portable Windows release from a reviewed, allowlisted source tree."""
import argparse
import hashlib
from pathlib import Path
import re
import shutil
import sys
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from bender.cost_guard import PORTABLE_LICENSE, PORTABLE_NODE, verify

DISTRIBUTION_SHA = "97cde0e6f2bfc44422cdb37ea507ca06f257b8bd70852ee532d44684e46561fc"
NODE_VERSION = "24.24.0"
ROOTS = (".gitignore", "LICENSE", "README.md", "CHANGELOG.md", "RELEASE_VERSION", "cost-policy.json",
         "Collaudo-Bender.cmd", "Recupera-Collaudo.cmd", "Avvia-Studio.cmd", "Invia-Ricetta-Bender.cmd",
         "docs/api.md", "docs/design.md", "docs/home-assistant.md", "licenses/smart-recipe-MIT.txt")


def digest(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def sources():
    files = [ROOT / path for path in ROOTS]
    for name in ("bender", "bender/static", "fixtures", "tests"):
        files.extend(path for path in (ROOT / name).iterdir() if path.is_file() and not path.name.startswith("."))
    return sorted(files)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=ROOT / "outputs")
    parser.add_argument("--node-dist", type=Path, help="Archivio ufficiale Node.js per Windows x64")
    args = parser.parse_args()
    version = (ROOT / "RELEASE_VERSION").read_text().strip()
    if not re.fullmatch(r"\d+\.\d+\.\d+", version):
        parser.error("Numero release non valido.")
    verify()
    args.out.mkdir(parents=True, exist_ok=True)
    artifact = args.out / f"Bender-Recipe-Studio-v{version}-Windows-x64.zip"
    with TemporaryDirectory(dir=args.out) as temp:
        stage = Path(temp)
        for source in sources():
            member = stage / source.relative_to(ROOT)
            member.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, member)
        if args.node_dist:
            if digest(args.node_dist) != DISTRIBUTION_SHA:
                parser.error("SHA-256 del pacchetto Node.js diverso da quello ufficiale.")
            with ZipFile(args.node_dist) as archive:
                for filename, relative in (("node.exe", PORTABLE_NODE), ("LICENSE", PORTABLE_LICENSE)):
                    target = stage / relative
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with archive.open(f"node-v{NODE_VERSION}-win-x64/{filename}") as source, target.open("wb") as output:
                        shutil.copyfileobj(source, output)
        else:
            for relative in (PORTABLE_NODE, PORTABLE_LICENSE):
                target = stage / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(ROOT / relative, target)
        import subprocess
        subprocess.run([sys.executable, "-B", "-m", "bender.cost_guard", "check"], cwd=stage, check=True)
        with ZipFile(artifact, "w", ZIP_DEFLATED, compresslevel=6) as archive:
            for path in sorted(stage.rglob("*")):
                if not path.is_file():
                    continue
                target = (Path("Bender-Recipe-Studio") / path.relative_to(stage)).as_posix()
                if path.suffix == ".cmd":
                    archive.writestr(target, path.read_bytes().replace(b"\n", b"\r\n"))
                else:
                    archive.write(path, target)
    with ZipFile(artifact) as archive:
        if archive.testzip() is not None:
            raise OSError("Archivio non leggibile.")
    (args.out / "SHA256SUMS.txt").write_text(f"{digest(artifact)}  {artifact.name}\n", encoding="ascii")
    print(artifact.name)


if __name__ == "__main__":
    main()
