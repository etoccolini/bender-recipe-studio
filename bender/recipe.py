"""Validate Smart recipe JSON and map it to the Monsieur Cuisine authoring format.

Mode names, limits and structure adapted from smart-recipe (MIT).
See licenses/smart-recipe-MIT.txt.
"""
from math import isfinite

DEVICE_ID = 13
HEATING = (0, 37, *range(40, 131, 5))
LOCALES = {
    "cs-CZ": (537, 536, 538), "pl-PL": (159, 102, 106),
    "de-DE": (142, 99, 104), "fr-FR": (108, 98, 103),
    "en-US": (22, 16, 20), "it-IT": (109, 100, 105),
}
EDIT_PATHS = {"cs-CZ": "vytvorit-recept", "fr-FR": "creer-une-recette"}
CATEGORIES = {220, 228, 236, 244, 252, 260, 268, 276, 284, 308, 316,
              324, 332, 340, 348, 471, 472, 473, 498, 499, 554, 579, 588}
TIME_MODES = {
    "turbo": ("turbo", 1, 20),
    "roast": ("roasting", 0, 840),
    "solidDoughKnead": ("kneading_solid_dough", 45, 240),
    "softDoughKnead": ("kneading_soft_dough", 45, 240),
    "liquidDoughKnead": ("kneading_liquid_dough", 45, 360),
    "steam": ("steaming", 0, 3600),
    "sousVide": ("sous_vide", 900, 43200),
    "slowCooking": ("slow_cooking", 900, 28800),
    "fermentation": ("fermentation", 1800, 43200),
    "riceCooking": ("rice_cooking", 1200, 2400),
    "foodProcessor": ("food_processor", 1, 300),
    "puree": ("puree", 30, 120),
    "smoothie": ("smoothie", 30, 120),
    "manualCooking": ("customized", 1, 5940),
}
TEMPERATURES = {
    "manualCooking": HEATING,
    "roast": HEATING[1:],
    "sousVide": range(40, 86),
    "slowCooking": (37, *range(40, 96, 5)),
    "fermentation": (37, *range(40, 66, 5)),
}
EGG_TIMES = {"small": (8, 9, 15), "medium": (10, 12, 18), "large": (11, 13, 18)}
TEXTURE = ("soft", "waxy_soft", "hard")


class InvalidRecipe(ValueError):
    """The recipe cannot be represented safely on a Smart."""


def obj(value, required, optional=()):
    if not isinstance(value, dict):
        raise InvalidRecipe("Oggetto JSON richiesto.")
    if set(required) - value.keys() or value.keys() - set(required) - set(optional):
        raise InvalidRecipe("Campi mancanti o sconosciuti. Attesi: " + ", ".join((*required, *optional)))
    return value


def sequence(value, low=1, high=150):
    if not isinstance(value, list) or not low <= len(value) <= high:
        raise InvalidRecipe(f"Elenco richiesto, da {low} a {high} elementi.")
    return value


def text(value, maximum, minimum=0):
    if not isinstance(value, str) or any(ord(char) < 32 and char != "\n" for char in value):
        raise InvalidRecipe("Testo non valido.")
    stripped = value.strip()
    if not minimum <= len(stripped) or len(stripped.encode("utf-16-le")) // 2 > maximum:
        raise InvalidRecipe(f"Testo richiesto tra {minimum} e {maximum} caratteri.")
    return stripped


def integer(value, low, high, name):
    if type(value) is not int or not low <= value <= high:
        raise InvalidRecipe(f"{name}: atteso un intero tra {low} e {high}.")
    return value


def choice(value, options, name):
    if not isinstance(value, (str, int)) or type(value) is bool or value not in options:
        raise InvalidRecipe(f"Valore non ammesso per {name}.")
    return value


def mode_payload(mode):
    if not isinstance(mode, dict) or not isinstance(mode.get("type"), str):
        raise InvalidRecipe("Indicare il tipo di programma Smart.")
    name = mode["type"]
    if name == "none":
        obj(mode, ("type",))
        return None
    if name == "scale":
        obj(mode, ("type", "grams"))
        return raw_mode("scale", weight=integer(mode["grams"], 5, 5000, "Bilancia in grammi"))
    if name == "precleaning":
        obj(mode, ("type", "duration"))
        duration = choice(mode["duration"], ("short", "long"), "Prelavaggio")
        return raw_mode(name, {"duration": duration}, time=90 if duration == "short" else 300)
    if name == "cookingEggs":
        obj(mode, ("type", "size", "texture"))
        size = choice(mode["size"], EGG_TIMES, "Dimensione uova")
        texture = choice(mode["texture"], TEXTURE, "Cottura uova")
        duration = EGG_TIMES[size][TEXTURE.index(texture)] * 60
        return raw_mode("cooking_eggs", {"size": size, "texture": texture}, time=duration)
    if name not in TIME_MODES:
        raise InvalidRecipe("Programma Smart sconosciuto o privo di limiti verificabili.")
    api_name, low, high = TIME_MODES[name]
    fields = ["type", "seconds"]
    if name != "turbo":
        fields.append("minutes")
    if name in TEMPERATURES:
        fields.append("temperature")
    if name == "manualCooking":
        fields += ["speed", "rotationDirection"]
    obj(mode, fields)
    seconds = integer(mode["seconds"], 0, 59, "Secondi")
    minutes = integer(mode.get("minutes", 0), 0, high // 60, "Minuti")
    settings = {"time": integer(minutes * 60 + seconds, low, high, "Durata complessiva in secondi")}
    if name in TEMPERATURES:
        settings["temperature"] = choice(mode["temperature"], TEMPERATURES[name], "Temperatura")
    if name == "manualCooking":
        clockwise = choice(mode["rotationDirection"], ("left", "right"), "Rotazione") == "right"
        max_speed = 10 if clockwise and settings["temperature"] == 0 else 3
        settings.update(speed=integer(mode["speed"], 1, max_speed, "Velocità"), clockwise=clockwise)
    return raw_mode(api_name, **settings)


def raw_mode(name, options=None, **settings):
    return {"type": name, "modeSetting": options, "deviceSettings": [{"order": 0, **settings}]}


def map_step(step, index, warnings):
    try:
        obj(step, ("title", "mode"), ("description", "bowlMl", "loadGrams", "bowlAction"))
        title = text(step["title"], 80, 1)
        desc = text(step.get("description", ""), 240)
        mode = mode_payload(step["mode"])
        name = step["mode"]["type"]
        if desc and name not in {"none", "scale", "turbo"}:
            raise InvalidRecipe("Mettere le indicazioni estese in un passaggio manuale separato.")
        if "bowlAction" in step:
            choice(step["bowlAction"], ("lavaggio", "risciacquo", "riutilizzo"), "Gestione boccale")
            if name not in {"none", "precleaning"}:
                raise InvalidRecipe("Usare un passaggio manuale o il prelavaggio per le azioni sul boccale.")
        if "bowlMl" in step:
            integer(step["bowlMl"], 0, 3000, "Carico nel boccale in ml")
        elif name not in {"none", "scale"}:
            warnings.append(f"Passaggio {index + 1}: capacità boccale da verificare.")
        if name == "roast":
            integer(step.get("loadGrams"), 1, 500, "Carico rosolatura in grammi")
        elif "loadGrams" in step:
            raise InvalidRecipe("loadGrams si applica al programma di rosolatura.")
        return {"title": title, "description": desc, "duration": None, "mode": mode,
                "videoMedia": None, "order": index}
    except InvalidRecipe as error:
        raise InvalidRecipe(f"Passaggio {index + 1}. {error}") from None


def map_ingredient(ingredient, order):
    obj(ingredient, ("name", "amount", "unit"), ("isOptional",))
    amount = ingredient["amount"]
    if type(amount) in (float, int):
        if not 0 < amount <= 1_000_000 or not isfinite(amount):
            raise InvalidRecipe("Quantità ingrediente fuori intervallo.")
        amount = format(amount, ".15g")
    optional = ingredient.get("isOptional", False)
    if type(optional) is not bool:
        raise InvalidRecipe("isOptional deve essere booleano.")
    return {"name": text(ingredient["name"], 120, 1), "amount": text(amount, 40, 1),
            "unit": text(ingredient["unit"], 30), "isOptional": optional, "order": order,
            "systemIngredientId": None, "ingredientCategory": None, "iconUrl": None}


def compile_recipe(recipe):
    obj(recipe, ("title", "settings", "servingSize"), ("description", "categoryIds", "nutrients", "status"))
    choice(recipe.get("status", "draft"), ("draft", "private-publish"), "Visibilità")
    obj(recipe["settings"], ("locale", "complexityId"))
    locale = choice(recipe["settings"]["locale"], LOCALES, "Lingua")
    complexity = choice(recipe["settings"]["complexityId"], LOCALES[locale], "Difficoltà per la lingua")
    category_ids = sequence(recipe.get("categoryIds", []), 0, len(CATEGORIES))
    for category in category_ids:
        choice(category, CATEGORIES, "Categoria")
    if len(set(category_ids)) != len(category_ids):
        raise InvalidRecipe("Categorie duplicate.")
    serving = obj(recipe["servingSize"], ("amount", "unit", "preparationTime", "readyInTime",
                                         "ingredientGroups", "steps"), ("instruction",))
    prep = integer(serving["preparationTime"], 1, 1440, "Tempo preparazione")
    ready = integer(serving["readyInTime"], prep, 10080, "Tempo totale")
    groups = []
    for index, group in enumerate(sequence(serving["ingredientGroups"], 1, 20)):
        obj(group, ("name", "ingredients"))
        groups.append({
            "name": text(group["name"], 80, 1), "isDefault": index == 0, "order": index,
            "ingredients": [map_ingredient(row, i) for i, row in enumerate(sequence(group["ingredients"]), 1)],
        })
    warnings = []
    steps = [map_step(step, i, warnings) for i, step in enumerate(sequence(serving["steps"]))]
    nutrients = []
    for row in sequence(recipe.get("nutrients", []), 0, 4):
        obj(row, ("name", "unit", "amount"))
        name = choice(row["name"], ("calories", "carbohydrate", "fat", "protein"), "Nutriente")
        unit = choice(row["unit"], ("kCal",) if name == "calories" else ("g",), "Unità nutriente")
        nutrients.append({"name": name, "unit": unit, "amount": integer(row["amount"], 0, 100000, "Nutriente")})
    payload = {
        "status": "draft", "source": "member", "languageLocale": locale, "deviceTypeIds": [DEVICE_ID],
        "title": text(recipe["title"], 120, 1), "description": text(recipe.get("description", ""), 2000),
        "complexityId": complexity, "allowSocialSharing": False, "categoryIds": category_ids,
        "nutrients": nutrients,
        "servingSizes": [{
            "amount": integer(serving["amount"], 1, 100, "Porzioni"), "maxServing": None,
            "unit": text(serving["unit"], 30, 1), "instruction": text(serving.get("instruction", ""), 240),
            "isDefault": True, "order": 0, "preparationTime": prep, "readyInTime": ready,
            "ingredientGroups": groups, "steps": steps,
        }],
    }
    return payload, warnings
