"""Local command line entry point for the private-upload proof of concept."""
import argparse
from contextlib import contextmanager
import json
import logging
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys

from .recipe import EDIT_PATHS, InvalidRecipe, compile_recipe
from .cost_guard import PORTABLE_NODE, ROOT, verify
from .upload import UploadError, Vendor, VendorError, private_directory, sync

MAX_RECIPE_BYTES = 512 * 1024
MESSAGES = {
    "browser_closed": "Browser chiuso o non avviabile.",
    "browser_start_failed": "Avvio browser non riuscito.",
    "browser_protocol_error": "Connessione locale al browser interrotta.",
    "login_required": "Accedi dal browser con l’account del robot e torna all’editor ufficiale.",
    "login_or_challenge": "Il sito richiede nuovamente accesso o verifica nel browser.",
    "vendor_http_error": "Il server Monsieur Cuisine ha restituito un errore HTTP.",
    "vendor_business_error": "Monsieur Cuisine ha rifiutato la richiesta.",
    "vendor_format": "Formato di risposta Monsieur Cuisine inatteso.",
    "browser_request_failed": "Richiesta interrotta o bloccata dal sito.",
    "unsupported_operation": "Operazione fuori dal perimetro di caricamento privato.",
}


def unique_keys(items):
    result = {}
    for key, value in items:
        if key in result:
            raise InvalidRecipe("Il JSON contiene una chiave ripetuta.")
        result[key] = value
    return result


def read_recipe(path):
    with path.open("rb") as source:
        raw = source.read(MAX_RECIPE_BYTES + 1)
    if len(raw) > MAX_RECIPE_BYTES:
        raise InvalidRecipe("Dimensione massima del JSON: 512 KiB.")
    try:
        return compile_recipe(json.loads(raw, object_pairs_hook=unique_keys))
    except (UnicodeError, RecursionError, json.JSONDecodeError):
        raise InvalidRecipe("Il file deve contenere JSON valido codificato in UTF-8.") from None


def state_directory():
    home = Path.home()
    if sys.platform == "win32":
        return Path(os.environ.get("LOCALAPPDATA", home / "AppData" / "Local")) / "BenderRecipeStudio"
    if sys.platform == "darwin":
        return home / "Library" / "Application Support" / "BenderRecipeStudio"
    return Path(os.environ.get("XDG_STATE_HOME", home / ".local" / "state")) / "bender-recipe-studio"


def find_browser(override):
    if override:
        return override
    for name in ("chromium", "chromium-browser", "google-chrome", "google-chrome-stable", "chrome", "msedge"):
        if binary := shutil.which(name):
            return binary
    options = [
        Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
        Path("/Applications/Chromium.app/Contents/MacOS/Chromium"),
    ]
    if sys.platform == "win32":
        for variable in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA"):
            if location := os.environ.get(variable):
                options.extend([
                    Path(location) / "Google" / "Chrome" / "Application" / "chrome.exe",
                    Path(location) / "Microsoft" / "Edge" / "Application" / "msedge.exe",
                ])
    for option in options:
        if option.is_file():
            return str(option)
    raise UploadError("Chrome o Chromium non trovato. Indica l’eseguibile con --browser.")


def find_node():
    bundled = ROOT / PORTABLE_NODE
    if sys.platform == "win32" and bundled.is_file():
        return str(bundled)
    if installed := shutil.which("node"):
        return installed
    raise UploadError("Runtime Node.js assente. Su Windows x64 usa il pacchetto portatile completo.")


def read_browser(process):
    line = process.stdout.readline(12_000_000)
    if not line:
        raise UploadError(MESSAGES["browser_closed"])
    try:
        reply = json.loads(line)
    except (UnicodeError, json.JSONDecodeError):
        raise UploadError(MESSAGES["browser_protocol_error"]) from None
    if "error" in reply:
        message = MESSAGES.get(reply["error"], MESSAGES["browser_protocol_error"])
        status = reply.get("status") if type(reply.get("status")) is int else None
        code = reply.get("code") if type(reply.get("code")) is int else None
        if status is not None:
            message += f" HTTP {status}."
        if code is not None:
            message += f" Codice servizio {code}."
        raise VendorError(message, status=status, code=code)
    return reply


@contextmanager
def browser_session(binary, directory, locale, env=None):
    node = find_node()
    profile = private_directory(directory / "profile")
    argv = [node, str(Path(__file__).with_name("browser.mjs")), binary, str(profile),
            locale, EDIT_PATHS.get(locale, "create-recipe")]
    with subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, text=True, encoding="utf-8", env=env) as process:
        try:
            if read_browser(process).get("ready") is not True:
                raise UploadError(MESSAGES["browser_start_failed"])

            def request(endpoint, method, lang, payload):
                data = {"endpoint": endpoint, "method": method, "lang": lang, "payload": payload}
                try:
                    process.stdin.write(json.dumps(data, ensure_ascii=False) + "\n")
                    process.stdin.flush()
                except OSError:
                    raise UploadError(MESSAGES["browser_closed"]) from None
                return read_browser(process).get("data")

            yield request
        finally:
            try:
                process.stdin.close()
                process.wait(timeout=4)
            except BrokenPipeError:
                pass
            except subprocess.TimeoutExpired:
                process.terminate()


def main(argv=None):
    parser = argparse.ArgumentParser(description="Bender Recipe Studio · PoC Monsieur Cuisine Smart")
    parser.add_argument("action", choices=("validate", "check", "upload", "recover"))
    parser.add_argument("json_file", type=Path)
    parser.add_argument("--browser", help="Percorso dell’eseguibile Chromium o Chrome")
    parser.add_argument("--state-dir", type=Path, default=state_directory(), help="Directory di stato privata")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    try:
        payload, warnings = read_recipe(args.json_file)
        if args.action == "validate":
            print(json.dumps({"valid": True, "warnings": warnings}, ensure_ascii=False))
            return 0
        if warnings and args.action in {"upload", "recover"}:
            raise UploadError("Verifica il carico dei passaggi e compila bowlMl prima di caricare. " + " ".join(warnings))
        try:
            verify()
        except (OSError, ValueError, TypeError, KeyError) as error:
            raise UploadError(f"Cost Guard · {error}") from None
        binary = find_browser(args.browser)
        directory = private_directory(args.state_dir)
        locale = payload["languageLocale"]
        with browser_session(binary, directory, locale) as request:
            print("Accedi a Lidl nel browser aperto, torna all’editor ufficiale, poi premi Invio qui.",
                  file=sys.stderr, flush=True)
            input()
            recover = args.action == "recover"
            response = sync(Vendor(request, locale), payload, directory,
                            apply=args.action != "check", confirm_missing=confirm_recovery if recover else None)
        print(json.dumps(response, ensure_ascii=False))
        return 0 if args.action == "check" or response.get("verified") is True else 1
    except (InvalidRecipe, UploadError) as error:
        print(f"Bender · {error}", file=sys.stderr)
    except (EOFError, KeyboardInterrupt):
        print("Bender · sessione chiusa.", file=sys.stderr)
    except (OSError, sqlite3.Error) as error:
        print(f"Bender · errore locale ({type(error).__name__}).", file=sys.stderr)
    return 1


def confirm_recovery(title):
    print(f"Ho cercato «{title}» in tutte le pagine dell’account. Nessuna corrispondenza.",
          file=sys.stderr, flush=True)
    print("Controlla «Le mie ricette», comprese le bozze. Se il titolo è assente, torna all’editor "
          "e digita RIPROVA per autorizzare un singolo nuovo invio. Invio da solo interrompe.",
          file=sys.stderr, flush=True)
    return input().strip() == "RIPROVA"


if __name__ == "__main__":
    sys.exit(main())
