"""Single-user Studio, loopback HTTP and optional desktop browser transfer."""
import argparse
import base64
from contextlib import nullcontext
import hmac
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import logging
import os
from pathlib import Path
import sqlite3
from threading import Event, Lock, Thread
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4
import webbrowser

from .__main__ import browser_session, find_browser, private_directory, state_directory, unique_keys
from .cost_guard import verify
from .importer import fetch_recipe, import_text
from .library import Conflict, Library, scale_recipe, shopping, skynet_ingredients
from .recipe import EDIT_PATHS, LOCALES, TEMPERATURES, TIME_MODES, InvalidRecipe, compile_recipe, integer, obj, sequence
from .upload import UploadError, Vendor, sync
from .web_display import BROWSER_PATH, check_gateway, remote_display

log = logging.getLogger("bender.studio")
VERSION = "0.1.0"
STATIC = Path(__file__).with_name("static")
ASSETS = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/app.css": ("app.css", "text/css; charset=utf-8"),
    "/manifest.webmanifest": ("manifest.webmanifest", "application/manifest+json"),
    "/sw.js": ("sw.js", "text/javascript; charset=utf-8"),
    "/icon-192.png": ("icon-192.png", "image/png"),
    "/icon-512.png": ("icon-512.png", "image/png"),
    "/demo.json": ("demo.json", "application/json; charset=utf-8"),
}
MAX_BODY = 2 * 1024 * 1024
MAX_BACKUP = 16 * 1024 * 1024


class Transfer:
    def __init__(self, path, browser, web_directory=None):
        self.path = path
        self.browser = browser
        self.web_directory = web_directory
        self.lock = Lock()
        self.status = {"phase": "idle"}
        self.action = Event()

    def get(self):
        with self.lock:
            result = dict(self.status)
            if self.web_directory is not None and result["phase"] == "login":
                result["browserPath"] = BROWSER_PATH
            return result

    def start(self, recipe):
        payload, warnings = compile_recipe(recipe)
        if warnings:
            raise InvalidRecipe("Compila i carichi del boccale prima di trasferire. " + " ".join(warnings))
        with self.lock:
            if self.status["phase"] in {"opening", "login", "sending", "cancelling"}:
                raise Conflict("Un trasferimento è già in corso.")
            self.action.clear()
            self.status = {"id": uuid4().hex, "phase": "opening"}
            Thread(target=self.run, args=(payload,), daemon=True).start()
            return dict(self.status)

    def resume(self, transfer_id):
        with self.lock:
            if self.status.get("id") != transfer_id or self.status["phase"] != "login":
                raise Conflict("Questo trasferimento non attende conferma.")
            self.status["phase"] = "sending"
            self.action.set()
            return dict(self.status)

    def cancel(self, transfer_id):
        with self.lock:
            if self.status.get("id") != transfer_id or self.status["phase"] != "login":
                raise Conflict("Si può annullare solo prima dell’invio.")
            self.status["phase"] = "cancelling"
            self.action.set()
            return dict(self.status)

    def update(self, phase, **fields):
        with self.lock:
            self.status.update(phase=phase, **fields)

    def run(self, payload):
        try:
            locale = payload["languageLocale"]
            display = (remote_display(self.web_directory) if self.web_directory is not None
                       else nullcontext((None, lambda: None)))
            cancelled = False
            with display as (env, disconnect):
                with browser_session(self.browser, self.path, locale, env=env) as request:
                    self.update("login", languagePath=EDIT_PATHS.get(locale, "create-recipe"))
                    if not self.action.wait(600):
                        raise UploadError("Tempo di autenticazione terminato.")
                    cancelled = self.get()["phase"] == "cancelling"
                    # Revoke existing remote browser connections before vendor writes.
                    disconnect()
                    if not cancelled:
                        receipt = sync(Vendor(request, locale), payload, self.path, apply=True)
            if cancelled:
                self.update("cancelled")
            elif receipt.get("verified") is True and receipt.get("status") == "private-publish":
                self.update("complete", receipt=receipt)
            else:
                raise UploadError("Il salvataggio privato non è stato verificato.")
        except (UploadError, InvalidRecipe) as error:
            self.update("error", error=str(error))
        except (OSError, ValueError, sqlite3.Error):
            log.exception("Errore locale nel trasferimento")
            self.update("error", error="Errore locale nel trasferimento.")


def profile():
    modes = {"none": {}, "scale": {"grams": 5}, "precleaning": {"duration": "short"},
             "cookingEggs": {"size": "medium", "texture": "soft"}}
    for name, (_, low, _) in TIME_MODES.items():
        fields = {"seconds": low % 60}
        if name != "turbo":
            fields["minutes"] = low // 60
        if name in TEMPERATURES:
            fields["temperature"] = next(iter(TEMPERATURES[name]))
        if name == "manualCooking":
            fields.update(speed=1, rotationDirection="right")
        modes[name] = fields
    return {"modes": modes, "locales": LOCALES, "temperatures": {name: list(values) for name, values in TEMPERATURES.items()}}


class StudioServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address, library, token=None, origin=None, transfer=None):
        self.library = library
        self.token = token
        self.origin = origin
        self.transfer = transfer
        super().__init__(address, Handler)

    @property
    def hosts(self):
        port = self.server_address[1]
        local = {f"localhost:{port}", f"127.0.0.1:{port}"}
        return local | ({urlsplit(self.origin).netloc} if self.origin else set())


class Handler(BaseHTTPRequestHandler):
    server_version = "BenderRecipeStudio/" + VERSION
    sys_version = ""

    def setup(self):
        super().setup()
        self.connection.settimeout(15)

    def log_message(self, _format, *args):
        log.info("HTTP %s %s", self.command, args[1] if len(args) > 1 else "")

    def do_GET(self):
        self.handle_request()

    def do_POST(self):
        self.handle_request()

    def do_PUT(self):
        self.handle_request()

    def do_DELETE(self):
        self.handle_request()

    def write(self, status, data, mime, filename=None):
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'")
        if filename:
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        if status == 401 and self.server.origin and self.headers.get("Host") == urlsplit(self.server.origin).netloc:
            self.send_header("WWW-Authenticate", 'Basic realm="Bender Recipe Studio", charset="UTF-8"')
        self.end_headers()
        self.wfile.write(data)

    def json(self, status, value, filename=None):
        self.write(status, json.dumps(value, ensure_ascii=False, allow_nan=False).encode(), "application/json; charset=utf-8", filename)

    def authorize(self, path):
        host = self.headers.get("Host", "")
        if host not in self.server.hosts:
            return 403
        token = self.server.token
        remote = self.server.origin and urlsplit(self.server.origin).netloc == host
        authorization = self.headers.get("Authorization", "")
        if authorization.startswith("Bearer "):
            if not token or not hmac.compare_digest(authorization[7:].encode(), token):
                return 401
            readable = path in {"/api/v1/status", "/api/v1/profile", "/api/v1/recipes"} or path.startswith("/api/v1/recipes/")
            if self.command == "GET" and readable:
                return 0
            if self.command == "POST" and path in {"/api/v1/shopping", "/api/v1/validate", "/api/v1/scale",
                                                   "/api/v1/skynet/ingredients"}:
                return 0
            return 403
        if remote:
            expected = "Basic " + base64.b64encode(b"bender:" + token).decode()
            if not hmac.compare_digest(authorization.encode(), expected.encode()):
                return 401
        if self.command != "GET":
            origin = self.headers.get("Origin")
            if origin != (self.server.origin if remote else f"http://{host}"):
                return 403
        return 0

    def body(self, maximum=MAX_BODY):
        media_type = self.headers.get_content_type()
        if media_type != "application/json" or self.headers.get("Transfer-Encoding"):
            raise InvalidRecipe("È richiesto un documento application/json.")
        try:
            length = int(self.headers.get("Content-Length", "-1"))
            if not 0 <= length <= maximum:
                raise ValueError()
            value = json.loads(self.rfile.read(length), object_pairs_hook=unique_keys)
        except (ValueError, RecursionError, UnicodeError):
            raise InvalidRecipe("Il corpo JSON è invalido o supera il limite.") from None
        return value

    def handle_request(self):
        try:
            parsed = urlsplit(self.path)
            path = parsed.path
            if denied := self.authorize(path):
                return self.json(denied, {"error": "Accesso non autorizzato."})
            if path in ASSETS and self.command == "GET":
                name, mime = ASSETS[path]
                return self.write(200, (STATIC / name).read_bytes(), mime)
            query = parse_qs(parsed.query, max_num_fields=12)
            if path.startswith("/api/v1/"):
                return self.route(path[8:].strip("/").split("/"), query)
            self.json(404, {"error": "Percorso inesistente."})
        except KeyError:
            self.json(404, {"error": "Risorsa inesistente."})
        except Conflict as error:
            self.json(409, {"error": str(error)})
        except (InvalidRecipe, ValueError) as error:
            message = str(error) if isinstance(error, InvalidRecipe) else "Parametro non valido."
            self.json(422, {"error": message})
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            pass
        except Exception:
            log.exception("Errore interno Studio")
            self.json(500, {"error": "Errore locale dello Studio."})

    def route(self, resource, query):
        method = self.command
        library = self.server.library
        route = "/".join(resource)
        if method == "GET" and route == "status":
            return self.json(200, {"status": "ok", "version": VERSION,
                                   "desktopTransfer": self.server.transfer is not None and self.server.transfer.web_directory is None,
                                   "webTransfer": self.server.transfer is not None and self.server.transfer.web_directory is not None})
        if method == "GET" and route == "profile":
            return self.json(200, profile())
        if route == "recipes":
            if method == "GET":
                search = query.get("q", [""])[0][:200]
                category = query.get("category", [""])[0][:45]
                page = integer(int(query.get("page", ["1"])[0]), 1, 100, "Pagina")
                result = library.list(search, category, query.get("favorite") == ["1"], page)
                return self.json(200, result)
            if method == "POST":
                data = obj(self.body(), ("recipe",), ("categories", "favorite"))
                record, created = library.save(data["recipe"], data.get("categories", []), data.get("favorite", False))
                return self.json(201 if created else 200, {"record": record, "duplicate": not created})
        if resource[0] == "recipes" and len(resource) in (2, 3):
            recipe_id = resource[1]
            if len(resource) == 3 and resource[2] == "export" and method == "GET":
                return self.json(200, library.get(recipe_id)["recipe"], "bender-recipe.json")
            if len(resource) == 2:
                if method == "GET":
                    return self.json(200, library.get(recipe_id))
                if method == "PUT":
                    data = obj(self.body(), ("recipe", "categories", "favorite", "version"))
                    record, _ = library.save(data["recipe"], data["categories"], data["favorite"], recipe_id, data["version"])
                    return self.json(200, {"record": record})
                if method == "DELETE":
                    library.delete(recipe_id, obj(self.body(), ("version",))["version"])
                    return self.json(200, {"deleted": True})
        if method == "POST" and route == "import":
            data = obj(self.body(), ("kind", "value"))
            if data["kind"] not in ("text", "url"):
                raise InvalidRecipe("Tipo di importazione sconosciuto.")
            result = fetch_recipe(data["value"]) if data["kind"] == "url" else import_text(data["value"])
            return self.json(200, result)
        if method == "POST" and route == "validate":
            recipe = obj(self.body(), ("recipe",))["recipe"]
            _, warnings = compile_recipe(recipe)
            return self.json(200, {"valid": True, "warnings": warnings})
        if method == "POST" and route == "scale":
            data = obj(self.body(), ("recipe", "portions"))
            return self.json(200, scale_recipe(data["recipe"], data["portions"]))
        if method == "POST" and route == "shopping":
            data = obj(self.body(), ("ids",), ("includeOptional",))
            include = data.get("includeOptional", False)
            if type(include) is not bool:
                raise InvalidRecipe("includeOptional deve essere booleano.")
            ids = sequence(data["ids"], 1, 50)
            if any(not isinstance(value, str) for value in ids):
                raise InvalidRecipe("Identificativo ricetta non valido.")
            recipes = [library.get(value)["recipe"] for value in dict.fromkeys(ids)]
            return self.json(200, {"items": shopping(recipes, include)})
        if method == "POST" and route == "skynet/ingredients":
            data = obj(self.body(), ("id",), ("includeOptional",))
            include = data.get("includeOptional", False)
            if type(include) is not bool:
                raise InvalidRecipe("includeOptional deve essere booleano.")
            return self.json(200, skynet_ingredients(library.get(data["id"])["recipe"], include))
        if route == "backup" and method == "GET":
            return self.json(200, library.backup(), "bender-backup.json")
        if route == "backup/restore" and method == "POST":
            return self.json(200, library.restore(self.body(MAX_BACKUP)))
        transfer = self.server.transfer
        if route == "transfers/browser-auth" and method == "GET":
            # Never grant this gate to loopback callers or integration Bearer tokens.
            remote = self.server.origin and self.headers.get("Host") == urlsplit(self.server.origin).netloc
            allowed = (remote and transfer and transfer.web_directory is not None
                       and transfer.get()["phase"] == "login"
                       and self.headers.get("Authorization", "").startswith("Basic "))
            return self.json(200 if allowed else 403, {"allowed": bool(allowed)})
        if transfer and route == "transfers":
            if method == "GET":
                return self.json(200, transfer.get())
            if method == "POST":
                data = obj(self.body(), ("id",))
                return self.json(202, transfer.start(library.get(data["id"])["recipe"]))
        if transfer and route == "transfers/continue" and method == "POST":
            return self.json(202, transfer.resume(obj(self.body(), ("id",))["id"]))
        if transfer and route == "transfers/cancel" and method == "POST":
            return self.json(202, transfer.cancel(obj(self.body(), ("id",))["id"]))
        return self.json(404, {"error": "Endpoint inesistente."})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8734)
    parser.add_argument("--state-dir", type=Path, default=state_directory())
    parser.add_argument("--token-file", type=Path)
    parser.add_argument("--origin", help="Origine HTTPS privata gestita dal reverse proxy")
    parser.add_argument("--desktop-transfer", action="store_true")
    parser.add_argument("--web-transfer-dir", type=Path, help="Gateway Unix privato del browser remoto (Linux)")
    parser.add_argument("--open", action="store_true", help="Apri lo Studio nel browser locale")
    parser.add_argument("--browser")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    token = None
    if args.token_file:
        if os.name == "posix" and args.token_file.stat().st_mode & 0o077:
            parser.error("Il file del token deve essere privato (0600).")
        token = args.token_file.read_bytes().strip()
        if len(token) < 32 or not token.isascii():
            parser.error("Il token deve avere almeno 32 caratteri ASCII.")
    if args.origin:
        parsed = urlsplit(args.origin)
        if (not token or parsed.scheme != "https" or not parsed.hostname or parsed.path or parsed.query
                or parsed.fragment or parsed.username or parsed.password):
            parser.error("--origin richiede un’origine HTTPS senza percorso e --token-file.")
    if not 1 <= args.port <= 65535:
        parser.error("Porta non valida.")
    if args.desktop_transfer and (args.origin or args.web_transfer_dir):
        parser.error("Il trasferimento desktop è riservato al loopback locale.")
    if args.web_transfer_dir:
        if not args.origin or not token:
            parser.error("Il trasferimento web richiede un’origine HTTPS privata e un token.")
        try:
            check_gateway(args.web_transfer_dir)
        except (OSError, UploadError) as error:
            parser.error(str(error))
    verify()
    directory = private_directory(args.state_dir)
    transfer = (Transfer(directory, find_browser(args.browser), args.web_transfer_dir)
                if args.desktop_transfer or args.web_transfer_dir else None)
    with StudioServer(("127.0.0.1", args.port), Library(directory), token, args.origin, transfer) as server:
        log.info("Studio pronto su http://127.0.0.1:%s", args.port)
        if args.open:
            webbrowser.open(f"http://127.0.0.1:{args.port}")
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            return


if __name__ == "__main__":
    main()
