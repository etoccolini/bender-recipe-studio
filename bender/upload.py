"""Private-only authoring with reconciliation after ambiguous writes."""
from contextlib import closing, contextmanager
import hashlib
import json
import logging
import os
from pathlib import Path
import sqlite3
import unicodedata
from urllib.parse import quote

RECIPES = "api/v3/auth/user/recipes"
PRIVATE = "private-publish"
# The five filters used by the vendor's "My recipes" list (MCP lifecycle.py).
STATES = ("draft", "private-publish", "pending", "publish", "rejected")
log = logging.getLogger(__name__)


class UploadError(RuntimeError):
    """Sanitized failure that can be shown to an operator."""


class VendorError(UploadError):
    def __init__(self, message, *, status=None, code=None):
        super().__init__(message)
        self.status = status
        self.code = code


class Vendor:
    def __init__(self, request, locale):
        self.request = request
        self.locale = locale

    def call(self, endpoint, method="GET", payload=None):
        data = self.request(endpoint, method, self.locale, payload)
        if not isinstance(data, dict):
            raise UploadError("Risposta Monsieur Cuisine imprevista.")
        return data

    def account_key(self):
        data = self.call("api/v1/users")
        identifier = (data.get("user") or data)
        if not isinstance(identifier, dict) or type(identifier.get("id")) not in (int, str) or not identifier["id"]:
            raise UploadError("Identità dell’account non verificabile. Accedi dal browser ufficiale.")
        return hashlib.sha256(f"monsieur-cuisine:{identifier['id']}".encode()).hexdigest()

    def by_title(self, title, *, full_scan=False):
        statuses = "".join(f"&filters[status][]={state}" for state in STATES)
        search = "" if full_scan else f"&q={quote(title, safe='')}"
        matches = set()
        seen = set()
        baseline = None
        for page in range(1, 21):
            data = self.call(f"{RECIPES}?size=50&page={page}{statuses}{search}")
            rows = data.get("recipes")
            pages = data.get("totalPage")
            if not isinstance(rows, list) or type(pages) is not int or pages < 0:
                raise UploadError("Impossibile verificare i duplicati: elenco inatteso.")
            if full_scan:
                total = data.get("total")
                reported_page = data.get("currentPage", page)
                if total == 0 and not rows and page == 1 and reported_page in (None, 0):
                    reported_page = 1
                if (type(total) is not int or total < 0
                        or reported_page != page
                        or (baseline is not None and baseline != (pages, total))):
                    raise UploadError("Impossibile confermare l’elenco completo delle ricette.")
                baseline = (pages, total)
            for row in rows:
                if not isinstance(row, dict) or not isinstance(row.get("title"), str):
                    raise UploadError("Voce dell’elenco ricette inattesa.")
                identifier = recipe_id(row)
                seen.add(identifier)
                if normalize(row["title"]) == normalize(title):
                    matches.add(identifier)
            if page >= pages:
                if full_scan and len(seen) != total:
                    raise UploadError("L’elenco completo è cambiato durante la lettura.")
                return matches
        raise UploadError("Impossibile completare la ricerca dei duplicati.")

    def get(self, identifier):
        recipe = self.call(f"{RECIPES}/{identifier}").get("recipe")
        if not isinstance(recipe, dict) or recipe_id(recipe) != identifier:
            raise UploadError("Rilettura della ricetta non riuscita.")
        return recipe

    def create(self, base):
        recipe = self.call(f"{RECIPES}/", "POST", base).get("recipe")
        return recipe_id(recipe)

    def complete(self, identifier, payload):
        endpoint = f"{RECIPES}/{identifier}"
        try:
            self.call(endpoint, "PUT", payload)
        except VendorError as error:
            if error.code != 40008 or not payload.get("categoryIds"):
                raise
            log.info("Categoria rifiutata da Monsieur Cuisine (40008). Aggiorno la stessa bozza senza categoria.")
            independent_payload = {key: value for key, value in payload.items() if key != "categoryIds"}
            self.call(endpoint, "PUT", independent_payload)

    def make_private(self, identifier):
        self.call(f"{RECIPES}/{identifier}", "PATCH", {"status": PRIVATE})


def recipe_id(value):
    identifier = value.get("id") if isinstance(value, dict) else None
    if isinstance(identifier, str) and identifier.isascii() and identifier.isdecimal() and len(identifier) <= 16:
        identifier = int(identifier)
    if type(identifier) is not int or not 1 <= identifier <= 9_007_199_254_740_991:
        raise UploadError("Identificativo ricetta assente o non valido.")
    return identifier


def normalize(title):
    return " ".join(unicodedata.normalize("NFC", title).casefold().split())


def matches_fields(expected, actual):
    """Compare fields we authored, ignoring server-generated attributes."""
    if isinstance(expected, dict):
        return isinstance(actual, dict) and all(
            (key not in actual and value is None) or matches_fields(value, actual.get(key))
            for key, value in expected.items()
        )
    if isinstance(expected, list):
        return isinstance(actual, list) and len(expected) == len(actual) and all(
            matches_fields(left, right) for left, right in zip(expected, actual)
        )
    return expected == actual and (type(expected) is not bool or type(actual) is bool)


def matches_content(payload, actual):
    if actual.get("allowSocialSharing") is not False:
        return False
    if actual.get("status") not in {"draft", PRIVATE}:
        return False
    # Some reads omit relationship IDs and expose the corresponding records.
    serving = payload["servingSizes"][0]
    expected_groups = [{
        "name": group["name"],
        "ingredients": [{key: row[key] for key in ("name", "amount", "unit", "isOptional")}
                        for row in group["ingredients"]],
    } for group in serving["ingredientGroups"]]
    expected_steps = [{key: row[key] for key in ("title", "description", "mode")} for row in serving["steps"]]
    summary = {key: payload[key] for key in ("title", "description", "languageLocale")}
    summary["servingSizes"] = [{
        **{key: serving[key] for key in ("amount", "unit", "preparationTime", "readyInTime")},
        "steps": expected_steps, "ingredientGroups": expected_groups,
    }]
    if "deviceTypeIds" in actual:
        if actual["deviceTypeIds"] != payload["deviceTypeIds"]:
            return False
    else:
        device_types = actual.get("deviceTypes")
        if not isinstance(device_types, list) or len(device_types) != 1 or not isinstance(device_types[0], dict):
            return False
        if device_types[0].get("id") != payload["deviceTypeIds"][0]:
            return False
    return matches_fields(summary, actual)


def private_directory(path):
    path = Path(path)
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    metadata = path.lstat()
    if not path.is_dir() or path.is_symlink():
        raise UploadError("Usare una directory di stato privata.")
    if os.name == "posix" and (metadata.st_uid != os.getuid() or metadata.st_mode & 0o077):
        raise UploadError("Usare una directory di stato privata (0700), di proprietà dell’utente corrente.")
    return path


@contextmanager
def journal(directory):
    directory = private_directory(directory)
    with closing(sqlite3.connect(directory / "lock.sqlite", timeout=0)) as lock:
        try:
            lock.execute("BEGIN IMMEDIATE")
        except sqlite3.OperationalError as error:
            if error.sqlite_errorcode != sqlite3.SQLITE_BUSY:
                raise
            raise UploadError("Un altro caricamento Bender è in corso.") from None
        with closing(sqlite3.connect(directory / "uploads.sqlite", isolation_level=None)) as db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS uploads (
                    account_key TEXT NOT NULL, digest TEXT NOT NULL, remote_id INTEGER,
                    PRIMARY KEY (account_key, digest)
                )
            """)
            db.execute("""
                CREATE TABLE IF NOT EXISTS recovery_attempts (
                    account_key TEXT NOT NULL, digest TEXT NOT NULL,
                    PRIMARY KEY (account_key, digest)
                )
            """)
            yield db


def sync(vendor, payload, state_dir, apply=False, confirm_missing=None):
    packed = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    digest = hashlib.sha256(packed.encode()).hexdigest()
    marker = f"Riferimento importazione Bender {digest}"
    with journal(state_dir) as db:
        account = vendor.account_key()
        key = (account, digest)
        row = db.execute("SELECT remote_id FROM uploads WHERE account_key=? AND digest=?", key).fetchone()
        pending = row is not None and row[0] is None
        candidates = vendor.by_title(payload["title"], full_scan=pending or confirm_missing is not None)
        if row and row[0] is not None:
            candidates.add(row[0])
        if len(candidates) > 1:
            raise UploadError("Trovate più ricette con questo titolo. Riconciliazione necessaria.")
        if candidates:
            identifier = candidates.pop()
            current = vendor.get(identifier)
            if matches_content(payload, current):
                if current["status"] == PRIVATE or not apply:
                    return result(identifier, current["status"])
                if row is None:
                    raise UploadError("Esiste una bozza identica fuori dal registro Bender. Aprila nell’editor ufficiale.")
            elif current.get("status") != "draft" or current.get("description") != marker:
                raise UploadError("Esiste una ricetta omonima con contenuto diverso. Nessuna sovrascrittura.")
        elif not apply:
            if pending:
                return {"status": "uncertain", "verified": False}
            return {"status": "absent", "verified": False}
        else:
            if pending:
                recover_missing(vendor, payload["title"], account, key, db, confirm_missing)
            else:
                if confirm_missing is not None:
                    raise UploadError("Il registro non contiene un tentativo da recuperare per questo account.")
                db.execute("INSERT INTO uploads (account_key, digest) VALUES (?, ?)", key)
            base = {name: payload[name] for name in ("status", "source", "languageLocale", "deviceTypeIds",
                                                     "title", "allowSocialSharing")}
            base.update(description=marker, nutrients=[])
            log.info("Invio creazione bozza")
            try:
                identifier = vendor.create(base)
            except UploadError as error:
                raise UploadError(f"Creazione senza conferma. {error} Il tentativo resta registrato.") from None
            current = None
        if not apply:
            return result(identifier, "incomplete-draft")
        db.execute("INSERT OR REPLACE INTO uploads VALUES (?, ?, ?)", (*key, identifier))
        if current is None or not matches_content(payload, current):
            log.info("Aggiornamento bozza")
            vendor.complete(identifier, payload)
            current = vendor.get(identifier)
        if current.get("status") != "draft" or not matches_content(payload, current):
            raise UploadError("La bozza riletta non corrisponde al JSON. Salvataggio privato sospeso.")
        log.info("Salvataggio riservato")
        vendor.make_private(identifier)
        current = vendor.get(identifier)
        if current.get("status") != PRIVATE or not matches_content(payload, current):
            raise UploadError("Stato privato o contenuto non confermati dalla rilettura.")
        return result(identifier, PRIVATE)


def recover_missing(vendor, title, account, key, db, confirm):
    if confirm is None:
        raise UploadError("Esito della precedente creazione incerto. Usa il comando di recupero.")
    if db.execute("SELECT 1 FROM recovery_attempts WHERE account_key=? AND digest=?", key).fetchone():
        raise UploadError("Il nuovo invio di recupero è già stato tentato. Usa l’editor ufficiale.")
    if not confirm(title):
        raise UploadError("Recupero fermato prima dell’invio.")
    if vendor.account_key() != account:
        raise UploadError("L’account è cambiato durante il recupero.")
    if vendor.by_title(title, full_scan=True):
        raise UploadError("La ricetta è comparsa nell’elenco. Riapri il recupero per rileggerla.")
    db.execute("INSERT INTO recovery_attempts VALUES (?, ?)", key)


def result(identifier, status):
    return {"recipeId": identifier, "status": status, "verified": status == PRIVATE}
