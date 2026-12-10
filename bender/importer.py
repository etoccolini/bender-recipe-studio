"""Deterministic recipe ingestion and constrained public HTTPS fetching."""
from html import unescape
from html.parser import HTMLParser
from http.client import HTTPSConnection, HTTPException
from ipaddress import ip_address
import json
import re
import socket
from urllib.parse import urljoin, urlsplit

from .library import normalized
from .recipe import InvalidRecipe, compile_recipe

MAX_IMPORT = 1024 * 1024
MEASURES = r"kg|g|mg|ml|cl|dl|l|cucchiai(?:no|ni|o)?|cucchiai|spicchi(?:o)?|pezzi|pizzichi?|tazze?|fett[ae]"
NUMBER = r"\d+(?:[.,]\d+|\s*[-–]\s*\d+(?:[.,]\d+)?|\s+\d+/\d+|/\d+|\s*[½¼¾⅓⅔])?|[½¼¾⅓⅔]"
STEP_SECTION = {"preparazione", "procedimento", "passaggi", "istruzioni", "instructions", "directions", "method"}
INGREDIENT_SECTION = {"ingredienti", "ingredients"}


class RecipeHtml(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=False)
        self.snippets = []
        self.pending = None

    def handle_starttag(self, tag, attrs):
        if tag == "script" and str(dict(attrs).get("type")).lower().strip() == "application/ld+json":
            self.pending = []

    def handle_data(self, data):
        if self.pending is not None:
            self.pending.append(data)

    def handle_endtag(self, tag):
        if tag == "script" and self.pending is not None:
            self.snippets.append("".join(self.pending))
            self.pending = None


def plain(value):
    return " ".join(unescape(re.sub(r"<[^>]{1,250}>", " ", str(value))).split())


def ingredient(line):
    cleaned = plain(line)
    found = re.fullmatch(rf"({NUMBER})\s*(?:({MEASURES})\s+)?(.+)", cleaned, re.IGNORECASE)
    if found:
        amount, unit, name = found.groups()
        return {"name": name[3:] if name.startswith("di ") else name,
                "amount": amount.strip(), "unit": unit or ""}
    return {"name": cleaned, "amount": "q.b.", "unit": ""}


def split_step(words):
    parts = []
    while len(words) > 240:
        boundary = words.rfind(" ", 0, 237)
        if boundary < 1:
            boundary = 237
        parts.append(words[:boundary])
        words = words[boundary:].lstrip()
    if words:
        parts.append(words)
    return parts


def create_from_text(title, description, amounts, instructions, servings, prep, ready):
    rows = [ingredient(row) for row in amounts if plain(row)]
    steps = []
    for line in instructions:
        for words in split_step(plain(line)):
            steps.append({"title": f"Passaggio {len(steps) + 1}", "description": words, "mode": {"type": "none"}})
    if not rows or not steps:
        raise InvalidRecipe("Servono almeno un ingrediente e un passaggio. Per il testo usa le sezioni Ingredienti e Preparazione.")
    recipe = {"title": plain(title), "description": plain(description), "settings": {"locale": "it-IT", "complexityId": 109},
              "servingSize": {"amount": servings, "unit": "porzioni", "preparationTime": prep,
                              "readyInTime": max(prep, ready), "ingredientGroups": [{"name": "Ingredienti", "ingredients": rows}],
                              "steps": steps}}
    compile_recipe(recipe)
    return {"recipe": recipe, "warnings": ["Importazione testuale. I passaggi sono istruzioni manuali. "
                                            "Rivedi tempi, quantità e programmi Smart prima di trasferire."]}


def import_text(content):
    if not isinstance(content, str) or not content.strip() or len(content.encode()) > MAX_IMPORT:
        raise InvalidRecipe("Inserisci testo o JSON entro 1 MiB.")
    content = content.strip()
    fenced = re.search(r"```json\s*\n(.*?)```", content, re.IGNORECASE | re.DOTALL)
    if fenced or content.startswith(("{", "[")):
        try:
            document = json.loads(fenced.group(1) if fenced else content)
        except (json.JSONDecodeError, RecursionError):
            raise InvalidRecipe("Il JSON non è valido.") from None
        if isinstance(document, dict) and "recipe" in document and "servingSize" not in document:
            document = document["recipe"]
        _, warnings = compile_recipe(document)
        return {"recipe": document, "warnings": warnings}
    title, descriptions, ingredients, steps = "", [], [], []
    section = None
    servings, prep, ready = 1, 1, 1
    for raw in content.splitlines():
        line = re.sub(r"^\s*(?:(?:#{1,6}|[-*+]|\d+[.)])\s+)?", "", raw).strip().replace("**", "")
        if not line:
            continue
        heading = normalized(line.rstrip(":"))
        if heading in INGREDIENT_SECTION:
            section = ingredients
        elif heading in STEP_SECTION:
            section = steps
        elif section is not None:
            section.append(line)
        elif not title:
            title = line
        elif match := re.search(r"(?:porzioni\s*:?\s*(\d+)|(\d+)\s+porzioni)", normalized(line)):
            servings = int(match.group(1) or match.group(2))
        elif match := re.match(r"tempo (di )?(preparazione|totale)\s*:?\s*(\d+)\s*min", normalized(line)):
            if match.group(2) == "preparazione":
                prep = int(match.group(3))
            else:
                ready = int(match.group(3))
        else:
            descriptions.append(line)
    return create_from_text(title, " ".join(descriptions), ingredients, steps, servings, prep, ready)


def walk_recipes(node, depth=0):
    if depth > 30:
        return
    if isinstance(node, dict):
        types = node.get("@type", [])
        types = [types] if isinstance(types, str) else types
        if isinstance(types, list) and any(str(value).rsplit("/", 1)[-1] == "Recipe" for value in types):
            yield node
        for value in node.values():
            if isinstance(value, (dict, list)):
                yield from walk_recipes(value, depth + 1)
    elif isinstance(node, list):
        for value in node:
            yield from walk_recipes(value, depth + 1)


def instructions(node, depth=0):
    if depth > 20:
        return
    if isinstance(node, str):
        yield node
    elif isinstance(node, list):
        for value in node:
            yield from instructions(value, depth + 1)
    elif isinstance(node, dict):
        value = node.get("itemListElement", node.get("text", node.get("item")))
        yield from instructions(value, depth + 1)


def duration(value):
    match = re.fullmatch(r"P(?:(\d{1,2})D)?T(?:(\d{1,3})H)?(?:(\d{1,4})M)?(?:(\d{1,4})S)?", str(value))
    if not match:
        return 1
    days, hours, minutes, seconds = (int(part or 0) for part in match.groups())
    return max(1, days * 1440 + hours * 60 + minutes + (seconds + 59) // 60)


def parse_recipe_page(html):
    parser = RecipeHtml()
    parser.feed(html)
    for snippet in parser.snippets:
        try:
            parsed = json.loads(snippet)
        except (ValueError, RecursionError):
            continue
        for recipe in walk_recipes(parsed):
            amounts = recipe.get("recipeIngredient")
            steps = list(instructions(recipe.get("recipeInstructions")))
            title = recipe.get("name")
            if not isinstance(title, str) or not isinstance(amounts, list) or not steps:
                continue
            yields = re.search(r"\d{1,3}", str(recipe.get("recipeYield", "")))
            prep = duration(recipe.get("prepTime"))
            ready = duration(recipe.get("totalTime")) if recipe.get("totalTime") else prep + duration(recipe.get("cookTime"))
            result = create_from_text(title, recipe.get("description", ""), [v for v in amounts if isinstance(v, str)],
                                      steps, int(yields.group()) if yields else 1, prep, ready)
            nutrition = recipe.get("nutrition")
            if isinstance(nutrition, dict):
                nutrients = []
                for key, name, unit in (("calories", "calories", "kCal"), ("proteinContent", "protein", "g"),
                                        ("carbohydrateContent", "carbohydrate", "g"), ("fatContent", "fat", "g")):
                    value = str(nutrition.get(key, ""))
                    match = re.fullmatch(r"(\d{1,5}(?:[.,]\d+)?)\s*" + unit, value.strip(), re.IGNORECASE)
                    if match:
                        nutrients.append({"name": name, "unit": unit, "amount": round(float(match[1].replace(",", ".")))})
                if nutrients:
                    result["recipe"]["nutrients"] = nutrients
                    result["warnings"].append("Valori nutrizionali dal sito. Verifica che siano riferiti a una porzione.")
            return result
    raise InvalidRecipe("La pagina non espone una ricetta JSON-LD utilizzabile. Puoi importare il testo.")


def target(url):
    if not isinstance(url, str) or not 1 <= len(url) <= 2000 or any(ord(char) <= 32 for char in url):
        raise InvalidRecipe("URL HTTPS pubblico richiesto.")
    try:
        parsed = urlsplit(url)
        host = parsed.hostname.encode("idna").decode() if parsed.hostname else None
        if (parsed.scheme != "https" or not host or parsed.port not in (443, None)
                or parsed.username or parsed.password or "\\" in url or "." not in host):
            raise ValueError
        addresses = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    except (ValueError, UnicodeError, OSError):
        raise InvalidRecipe("URL HTTPS pubblico non raggiungibile.") from None
    addresses = {address[4][0] for address in addresses}
    if not addresses or any(not ip_address(address).is_global or ip_address(address).is_multicast for address in addresses):
        raise InvalidRecipe("L’importazione accetta solo indirizzi pubblici.")
    from urllib.parse import quote
    path = quote(parsed.path or "/", safe="/%:@+,$;=-_.~!()*'")
    if parsed.query:
        path += "?" + quote(parsed.query, safe="=&%/:@+,$;?-_.~!()*'")
    return host, sorted(addresses)[0], path


def fetch_recipe(url):
    for _ in range(4):
        host, address, path = target(url)
        connection = HTTPSConnection(host, timeout=7)
        connection._create_connection = lambda _address, timeout, source_address: socket.create_connection(
            (address, 443), timeout, source_address)
        try:
            connection.request("GET", path, headers={"Accept": "text/html,application/ld+json",
                                                       "Accept-Encoding": "identity", "User-Agent": "BenderRecipeStudio/0.1"})
            response = connection.getresponse()
            if response.status in {301, 302, 303, 307, 308}:
                location = response.getheader("Location")
                if not location:
                    raise InvalidRecipe("Reindirizzamento incompleto.")
                url = urljoin(url, location)
                continue
            if (response.status != 200 or response.getheader("Content-Encoding", "identity") != "identity"
                    or response.headers.get_content_type() not in {"text/html", "application/xhtml+xml", "application/ld+json"}):
                raise InvalidRecipe(f"La pagina non offre un formato di ricetta utilizzabile (HTTP {response.status}).")
            body = response.read(MAX_IMPORT + 1)
            if len(body) > MAX_IMPORT:
                raise InvalidRecipe("La pagina supera il limite di 1 MiB.")
            html = body.decode(response.headers.get_content_charset() or "utf-8", errors="replace")
            if response.headers.get_content_type() == "application/ld+json":
                html = '<script type="application/ld+json">' + html + '</script>'
            return parse_recipe_page(html)
        except (OSError, HTTPException, LookupError):
            raise InvalidRecipe("Impossibile leggere la pagina HTTPS.") from None
        finally:
            connection.close()
    raise InvalidRecipe("Troppi reindirizzamenti.")
