"""Recipe repository and portions/shopping operations for the local Studio."""
from contextlib import closing, contextmanager
from copy import deepcopy
from fractions import Fraction
import hashlib
import json
from math import ceil
from pathlib import Path
import re
import sqlite3
import unicodedata
from uuid import uuid4

from .recipe import InvalidRecipe, compile_recipe, integer, sequence, text
from .upload import private_directory

MAX_RECIPES = 2500
FRACTIONS = dict(zip("½⅓⅔¼¾⅛⅜⅝⅞", ("1/2", "1/3", "2/3", "1/4", "3/4", "1/8", "3/8", "5/8", "7/8")))
UNITS = {"kg": ("g", 1000), "g": ("g", 1), "l": ("ml", 1000), "ml": ("ml", 1)}


class Conflict(ValueError):
    """The recipe was edited concurrently or already exists."""


def identifier(value):
    if not isinstance(value, str) or not re.fullmatch(r"[a-f0-9]{32}", value):
        raise KeyError("Ricetta inesistente.")
    return value


def normalized(value):
    decomposed = unicodedata.normalize("NFKD", value.casefold())
    return "".join(char for char in decomposed if not unicodedata.combining(char))


def as_json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def ingredient_rows(recipe):
    for group in recipe["servingSize"]["ingredientGroups"]:
        yield from group["ingredients"]


def record_fields(recipe, categories, favorite):
    compile_recipe(recipe)
    if type(favorite) is not bool:
        raise InvalidRecipe("Il valore preferito deve essere booleano.")
    categories = [text(value, 45, 1) for value in sequence(categories, 0, 20)]
    categories = list({normalized(category): category for category in categories}.values())
    serialized = as_json(recipe)
    digest = hashlib.sha256(serialized.encode()).hexdigest()
    search = " ".join((recipe["title"], recipe.get("description", ""), *categories,
                       *(row["name"] for row in ingredient_rows(recipe))))
    return serialized, digest, as_json(categories), normalized(search), int(favorite)


class Library:
    def __init__(self, directory):
        self.database = private_directory(directory) / "studio.sqlite"
        with self.connect() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("""
                CREATE TABLE IF NOT EXISTS recipes (
                    id TEXT PRIMARY KEY, version INTEGER NOT NULL,
                    document TEXT NOT NULL, digest TEXT NOT NULL UNIQUE,
                    categories TEXT NOT NULL, search_text TEXT NOT NULL,
                    favorite INTEGER NOT NULL CHECK (favorite IN (0,1)),
                    updated TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
                )
            """)

    @contextmanager
    def connect(self):
        with closing(sqlite3.connect(self.database, timeout=5)) as db, db:
            db.row_factory = sqlite3.Row
            yield db

    @staticmethod
    def display(row):
        return {"id": row["id"], "version": row["version"], "recipe": json.loads(row["document"]),
                "categories": json.loads(row["categories"]), "favorite": bool(row["favorite"]), "updated": row["updated"]}

    def list(self, query="", category="", favorite=False, page=1, size=30):
        params = (normalized(query.strip()), bool(favorite), normalized(category))
        filters = """WHERE instr(search_text, ?) > 0 AND (? = 0 OR favorite = 1)
                     AND (? = '' OR EXISTS (SELECT 1 FROM json_each(categories) WHERE normalized(value) = ?))"""
        with self.connect() as db:
            db.create_function("normalized", 1, normalized, deterministic=True)
            params = (*params, params[-1])
            count = db.execute("SELECT COUNT(*) FROM recipes " + filters, params).fetchone()[0]
            rows = db.execute("SELECT * FROM recipes " + filters + " ORDER BY favorite DESC, updated DESC, id LIMIT ? OFFSET ?",
                              (*params, size, (page - 1) * size)).fetchall()
            category_rows = db.execute("SELECT DISTINCT value FROM recipes, json_each(categories) ORDER BY value").fetchall()
        return {"items": [self.display(row) for row in rows], "total": count,
                "categories": [row[0] for row in category_rows]}

    def get(self, recipe_id):
        with self.connect() as db:
            row = db.execute("SELECT * FROM recipes WHERE id=?", (identifier(recipe_id),)).fetchone()
            if row is None:
                raise KeyError("Ricetta inesistente.")
            return self.display(row)

    @staticmethod
    def insert(db, fields):
        existing = db.execute("SELECT * FROM recipes WHERE digest=?", (fields[1],)).fetchone()
        if existing:
            return existing, False
        if db.execute("SELECT COUNT(*) FROM recipes").fetchone()[0] >= MAX_RECIPES:
            raise InvalidRecipe("Limite del ricettario raggiunto.")
        recipe_id = uuid4().hex
        db.execute("""INSERT INTO recipes (id, version, document, digest, categories, search_text, favorite)
                      VALUES (?, 1, ?, ?, ?, ?, ?)""", (recipe_id, *fields))
        return db.execute("SELECT * FROM recipes WHERE id=?", (recipe_id,)).fetchone(), True

    def save(self, recipe, categories, favorite, recipe_id=None, version=None):
        fields = record_fields(recipe, categories, favorite)
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if recipe_id is None:
                row, created = self.insert(db, fields)
                return self.display(row), created
            integer(version, 1, 2**53 - 1, "Versione")
            try:
                changed = db.execute("""
                    UPDATE recipes SET document=?, digest=?, categories=?, search_text=?, favorite=?,
                        version=version+1, updated=strftime('%Y-%m-%dT%H:%M:%fZ','now')
                    WHERE id=? AND version=?
                """, (*fields, identifier(recipe_id), version))
            except sqlite3.IntegrityError:
                raise Conflict("Un’altra ricetta ha già questo contenuto.") from None
            if changed.rowcount != 1:
                raise Conflict("La ricetta è cambiata. Riaprila prima di salvare.")
            return self.display(db.execute("SELECT * FROM recipes WHERE id=?", (recipe_id,)).fetchone()), False

    def delete(self, recipe_id, version):
        integer(version, 1, 2**53 - 1, "Versione")
        with self.connect() as db:
            changed = db.execute("DELETE FROM recipes WHERE id=? AND version=?", (identifier(recipe_id), version))
            if changed.rowcount != 1:
                raise Conflict("La ricetta è cambiata. Riaprila prima di eliminare.")

    def backup(self):
        with self.connect() as db:
            records = [self.display(row) for row in db.execute("SELECT * FROM recipes ORDER BY id")]
        return {"format": "bender-studio-v1", "recipes": [
            {"recipe": row["recipe"], "categories": row["categories"], "favorite": row["favorite"]} for row in records
        ]}

    def restore(self, data):
        if not isinstance(data, dict) or data.get("format") != "bender-studio-v1":
            raise InvalidRecipe("Formato del backup non riconosciuto.")
        rows = sequence(data.get("recipes"), 0, MAX_RECIPES)
        if any(not isinstance(row, dict) or set(row) != {"recipe", "categories", "favorite"} for row in rows):
            raise InvalidRecipe("Il backup contiene una voce non valida.")
        fields = [record_fields(row["recipe"], row["categories"], row["favorite"]) for row in rows]
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            created = sum(self.insert(db, item)[1] for item in fields)
        return {"created": created, "duplicates": len(fields) - created}


def quantity(amount):
    if type(amount) in (int, float):
        return Fraction(str(amount))
    value = amount.strip().replace(",", ".")
    if value[-1:] in FRACTIONS:
        value = (value[:-1] + " " + FRACTIONS[value[-1]]).strip()
    if not re.fullmatch(r"(?:\d{1,8}(?:\.\d{1,8})?|\d{1,8}/\d{1,8}|\d{1,8}\s+\d{1,8}/\d{1,8})", value):
        return None
    try:
        return sum((Fraction(part) for part in value.split()), Fraction())
    except ZeroDivisionError:
        return None


def quantity_text(amount):
    if amount.denominator == 1:
        return str(amount.numerator)
    if 1000 % amount.denominator == 0:
        return f"{float(amount):.3f}".rstrip("0").rstrip(".")
    return str(amount)


def scale_recipe(recipe, portions):
    compile_recipe(recipe)
    integer(portions, 1, 100, "Porzioni")
    result = deepcopy(recipe)
    serving = result["servingSize"]
    ratio = Fraction(portions, serving["amount"])
    warnings = []
    if ratio == 1:
        return {"recipe": result, "warnings": warnings}
    serving["amount"] = portions
    for row in ingredient_rows(result):
        amount = quantity(row["amount"])
        if amount is not None:
            row["amount"] = quantity_text(amount * ratio)
        else:
            warnings.append(f"Verifica la quantità di {row['name']}.")
    for step in serving["steps"]:
        for key in ("bowlMl", "loadGrams"):
            if key in step:
                step[key] = ceil(step[key] * ratio)
        if step["mode"]["type"] == "scale":
            weight = step["mode"]["grams"] * ratio
            step["mode"]["grams"] = round(weight)
            if weight.denominator != 1:
                warnings.append(f"Peso in bilancia arrotondato nel passaggio «{step['title']}».")
        if re.search(r"\d", step.get("description", "")):
            warnings.append(f"Controlla le quantità nel testo del passaggio «{step['title']}».")
    _, device_warnings = compile_recipe(result)
    return {"recipe": result, "warnings": [*warnings, *device_warnings]}


def shopping(recipes, include_optional=False):
    totals = {}
    unknown = {}
    for recipe in recipes:
        compile_recipe(recipe)
        for row in ingredient_rows(recipe):
            if row.get("isOptional") and not include_optional:
                continue
            unit, multiplier = UNITS.get(row["unit"].casefold(), (row["unit"], 1))
            key = (normalized(row["name"]), unit)
            amount = quantity(row["amount"])
            if amount is None:
                unknown[(key, str(row["amount"]))] = {"name": row["name"], "amount": str(row["amount"]), "unit": row["unit"]}
                continue
            label, previous = totals.get(key, (row["name"], Fraction()))
            totals[key] = (label, previous + amount * multiplier)
    rows = [{"name": name, "amount": quantity_text(amount), "unit": key[1]} for key, (name, amount) in totals.items()]
    return sorted([*rows, *unknown.values()], key=lambda row: normalized(row["name"]))


def skynet_ingredients(recipe, include_optional=False):
    portions = recipe["servingSize"]["amount"]
    selected = shopping([recipe], include_optional)
    entries, review = [], []
    for row in selected:
        amount = quantity(row["amount"])
        if amount is None:
            review.append(row)
        else:
            entries.append({"nome": row["name"], "qta": round(float(amount / portions), 6), "unita": row["unit"]})
    return {"ingredienti": entries, "daVerificare": review}
