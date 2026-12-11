#!/usr/bin/env python3
"""Experimental Italian private-recipe publishing extension for Monsieur Cuisine Smart.

Derived from a working local extension of MrVain74/ha-monsieur-cuisine v0.4.13.
Not an official Lidl/SilverCrest/Tecpal integration. No account data is required
by this installer. Preview by default; --apply changes the selected installation.
The reconstructed installer itself has not yet been tested on a clean HA instance.
"""

# MIT License
# 
# Copyright (c) 2026 MrVain74
# 
# Permission is hereby granted, free of charge, to any person obtaining a copy
# of this software and associated documentation files (the "Software"), to deal
# in the Software without restriction, including without limitation the rights
# to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
# copies of the Software, and to permit persons to whom the Software is
# furnished to do so, subject to the following conditions:
# 
# The above copyright notice and this permission notice shall be included in all
# copies or substantial portions of the Software.
# 
# THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
# IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
# FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
# AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
# LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
# OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
# SOFTWARE.
# 

import argparse
import ast
import datetime
import json
from pathlib import Path
import shutil
import sys

MODULE = '"""Local Bender cover support; authenticated via existing MC client."""\nimport asyncio\nimport base64\nimport binascii\nfrom pathlib import Path\nfrom urllib.parse import urlparse\n\nimport aiohttp\nfrom homeassistant.exceptions import HomeAssistantError\n\nMAX_BYTES = 5 * 1024 * 1024\nCOVER_DIR = Path("/config/bender_covers")\n\n\ndef _get_ref(media_id):\n    return {"portraitMediaId": None, "landscapeMediaId": media_id,\n            "portraitIsAiGenerated": True, "landscapeIsAiGenerated": True}\n\n\ndef _payload(item, ref):\n    # Keep stored ingredients, programs, nutrition and descriptions on the existing recipe.\n    data = {k: item[k] for k in ("status", "source", "languageLocale", "title", "description", "allowSocialSharing") if k in item}\n    data["status"] = item["status"]\n    data["allowSocialSharing"] = False\n    data["complexityId"] = item["complexity"]["id"]\n    data["deviceTypeIds"] = [d["id"] for d in item.get("deviceTypes", [])]\n    data["categoryIds"] = [c["id"] for c in item.get("categories", [])]\n    data["nutrients"] = [{k: n[k] for k in ("name", "amount", "unit") if k in n} for n in item.get("nutrients", [])]\n    data["servingSizes"] = []\n    for ss in item.get("servingSizes", []):\n        serving = {k: ss[k] for k in ("id", "isDefault", "amount", "unit", "instruction", "preparationTime", "readyInTime") if k in ss}\n        serving["ingredientGroups"] = []\n        for g in ss.get("ingredientGroups", []):\n            group = {k: g[k] for k in ("id", "name", "isDefault", "order") if k in g}\n            group["ingredients"] = []\n            for i in g.get("ingredients", []):\n                ing = {k: i[k] for k in ("id", "name", "amount", "unit", "order", "systemIngredientId", "isOptional", "ingredientGroupId") if k in i}\n                group["ingredients"].append(ing)\n            serving["ingredientGroups"].append(group)\n        serving["steps"] = []\n        for st in ss.get("steps", []):\n            step = {k: st[k] for k in ("id", "title", "description", "ingredients") if k in st}\n            if st.get("mode"):\n                step["mode"] = st["mode"]\n            serving["steps"].append(step)\n        data["servingSizes"].append(serving)\n    if not data["servingSizes"]:\n        raise HomeAssistantError("Ricetta senza porzioni, nessuna modifica eseguita")\n    data["thumbnail"] = ref\n    data["detailsImage"] = ref\n    return data\n\n\nasync def publish_with_cover(hass, client, call):\n    rid = call.data["recipe_id"]\n    current = await client.get_own_recipe(rid)\n    if current.get("id") != rid or current.get("languageLocale") != "it-IT":\n        raise HomeAssistantError("Ricetta italiana non trovata: nessuna modifica")\n    if current.get("status") not in ("draft", "private-publish"):\n        raise HomeAssistantError("Stato ricetta non consentito")\n    if call.data.get("dry_run"):\n        return {"id": rid, "title": current.get("title"), "status": current.get("status"), "language": current.get("languageLocale"), "has_cover": bool(current.get("detailsImage"))}\n    if current.get("status") == "private-publish" and current.get("detailsImage"):\n        return {"id": rid, "title": current.get("title"), "status": current.get("status"), "language": current.get("languageLocale"), "has_cover": True, "verified": True, "already_published": True}\n    encoded = call.data.get("cover_base64")\n    filename = call.data.get("cover_file")\n    if encoded and filename:\n        raise HomeAssistantError("Indicare una sola sorgente immagine")\n    if encoded:\n        if len(encoded) > MAX_BYTES * 4 // 3 + 8:\n            raise HomeAssistantError("Immagine troppo grande")\n        try:\n            raw = base64.b64decode(encoded, validate=True)\n        except (ValueError, binascii.Error) as exc:\n            raise HomeAssistantError("Base64 immagine non valido") from exc\n    elif filename:\n        if Path(filename).name != filename or not filename.lower().endswith((".jpg", ".jpeg")):\n            raise HomeAssistantError("Nome file JPEG non valido")\n        p = COVER_DIR / filename\n        def read_cover():\n            if p.is_symlink() or not p.is_file() or p.stat().st_size > MAX_BYTES:\n                raise HomeAssistantError("File copertina non disponibile o troppo grande")\n            return p.read_bytes()\n        raw = await hass.async_add_executor_job(read_cover)\n    else:\n        raw = None\n    if raw is not None and not current.get("detailsImage"):\n        if not (4 <= len(raw) <= MAX_BYTES and raw.startswith(b"\\xff\\xd8") and raw.endswith(b"\\xff\\xd9")):\n            raise HomeAssistantError("Immagine JPEG non valida")\n        signed = await client._request("POST", "api/v1/media/image/upload-url", json={"fileName": f"bender-{rid}.jpg", "mimeType": "image/jpeg"})\n        url = signed.get("url")\n        mid = signed.get("mediaId")\n        if not url or mid is None:\n            raise HomeAssistantError("Il servizio media non ha restituito un ID di upload")\n        u = urlparse(url)\n        host = u.hostname or ""\n        if u.scheme != "https" or not (host == "storage.googleapis.com" or host.endswith(".storage.googleapis.com")):\n            raise HomeAssistantError("Destinazione upload inattesa: nessun invio immagine")\n        headers = dict(signed.get("extraHeaders") or {})\n        headers["Content-Type"] = "image/jpeg"\n        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=35)) as session:\n            async with session.put(url, data=raw, headers=headers, allow_redirects=False) as response:\n                if not 200 <= response.status < 300:\n                    raise HomeAssistantError(f"Upload immagine fallito: HTTP {response.status}")\n        for _ in range(20):\n            media = await client._request("GET", "api/v1/media", params={"ids[]": str(mid)})\n            if any(str(x.get("uploadStatus")) == "3" and str(x.get("id", mid)) == str(mid) for x in media.get("media", [])):\n                break\n            await asyncio.sleep(1.5)\n        else:\n            raise HomeAssistantError(f"Media {mid} non ancora elaborato; ricetta invariata")\n        await client.update_recipe(rid, _payload(current, _get_ref(mid)))\n        current = await client.get_own_recipe(rid)\n        attached = (current.get("detailsImage") or {}).get("landscapeMedia") or {}\n        if str(attached.get("id")) != str(mid):\n            raise HomeAssistantError("ID copertina non confermato: pubblicazione interrotta")\n    if not current.get("detailsImage"):\n        raise HomeAssistantError("Copertina assente: nessuna pubblicazione")\n    if current.get("status") != "private-publish":\n        await client._request("PATCH", f"api/v3/auth/user/recipes/{rid}", json={"status": "private-publish"})\n    final = await client.get_own_recipe(rid)\n    verified = final.get("status") == "private-publish" and bool(final.get("detailsImage")) and final.get("languageLocale") == "it-IT"\n    return {"id": rid, "title": final.get("title"), "status": final.get("status"), "language": final.get("languageLocale"), "has_cover": bool(final.get("detailsImage")), "verified": verified}\n'
SERVICE_PATCH = '    from .bender_cover import publish_with_cover\n\n    async def bender_publish_with_cover(call: ServiceCall) -> ServiceResponse:\n        entries = [v for v in hass.data.get(DOMAIN, {}).values() if isinstance(v, dict) and "client" in v and "coordinator" in v]\n        if len(entries) != 1:\n            raise HomeAssistantError("Configurazione account ambigua")\n        result = await publish_with_cover(hass, entries[0]["client"], call)\n        if not call.data.get("dry_run"):\n            await entries[0]["coordinator"].async_request_refresh()\n        return result\n\n    hass.services.async_register(DOMAIN, "publish_with_cover", bender_publish_with_cover,\n        schema=vol.Schema({vol.Required("recipe_id"): vol.All(vol.Coerce(int), vol.Range(min=1)),\n                           vol.Optional("cover_file"): cv.string,\n                           vol.Optional("cover_base64"): cv.string,\n                           vol.Optional("dry_run", default=False): cv.boolean}),\n        supports_response=SupportsResponse.OPTIONAL)\n\n'
SERVICE_YAML = '\npublish_with_cover:\n  name: Pubblica ricetta privata con copertina\n  description: Aggiorna una ricetta italiana esistente, carica una copertina JPEG generata con IA e verifica la pubblicazione privata.\n  fields:\n    recipe_id:\n      required: true\n      selector:\n        number:\n          min: 1\n          max: 999999999\n          mode: box\n    cover_file:\n      description: Nome JPEG nella cartella /config/bender_covers.\n      selector:\n        text:\n    cover_base64:\n      description: JPEG codificato Base64, massimo 5 MB.\n      selector:\n        text:\n          multiline: true\n    dry_run:\n      default: false\n      selector:\n        boolean:\n'

def once(text, old, new):
    if text.count(old) != 1:
        raise ValueError(f"Unexpected upstream code: {old[:80]}")
    return text.replace(old, new, 1)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("/config/custom_components/monsieur_cuisine"))
    parser.add_argument("--apply", action="store_true", help="Write changes after creating backup")
    args = parser.parse_args()
    root = args.root.resolve()
    manifest = json.loads((root / "manifest.json").read_text())
    if manifest.get("domain") != "monsieur_cuisine" or manifest.get("version") != "0.4.13":
        sys.exit("Only upstream version 0.4.13 is supported by this preview.")
    files = {name: (root / name).read_text() for name in (
        "__init__.py", "services.yaml", "mcbridge/payload.py", "mcbridge/models.py")}
    if (root / "bender_cover.py").exists() or "publish_with_cover:" in files["services.yaml"]:
        sys.exit("Extension already present or partially installed; no changes made.")
    s = files["__init__.py"]
    s = once(s, 'entries = list(hass.data.get(DOMAIN, {}).values())',
        'entries = [value for value in hass.data.get(DOMAIN, {}).values() if isinstance(value, dict) and "client" in value and "coordinator" in value]')
    s = once(s, '        if not entries:', '        if len(entries) != 1:')
    s = once(s, 'client = McClient(session, auth)', 'client = McClient(session, auth, language="it-IT")')
    anchor = '    hass.services.async_register(DOMAIN, SERVICE_SEND_RECIPE, send_recipe, schema=SEND_SCHEMA,'
    s = once(s, anchor, SERVICE_PATCH + anchor)
    updates = {
        "__init__.py": s,
        "services.yaml": files["services.yaml"].rstrip() + "\n" + SERVICE_YAML,
        "mcbridge/payload.py": once(files["mcbridge/payload.py"], '"languageLocale": "de-DE"', '"languageLocale": "it-IT"'),
        "mcbridge/models.py": once(files["mcbridge/models.py"], "COMPLEXITY_MEDIUM = 99", "COMPLEXITY_MEDIUM = 100"),
        "bender_cover.py": MODULE,
    }
    for name, value in updates.items():
        if name.endswith(".py"):
            ast.parse(value, filename=name)
    print("Source anchors and Python syntax checked. Files:", ", ".join(updates))
    if not args.apply:
        print("Preview only; use --apply to write. No files changed.")
        return
    backup = root.parent.parent / ("monsieur_cuisine_backup_" + datetime.datetime.now().strftime("%Y%m%d_%H%M%S_%f"))
    for name in files:
        dest = backup / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(root / name, dest)
    try:
        for name, value in updates.items():
            (root / name).write_text(value)
    except Exception:
        for name in files:
            shutil.copy2(backup / name, root / name)
        (root / "bender_cover.py").unlink(missing_ok=True)
        raise
    print("Backup:", backup)
    print("Run 'ha core check' before restarting Home Assistant. If validation fails, restore the four files and remove bender_cover.py.")
    print("For local covers, create /config/bender_covers and place your own JPEG there; alternatively use cover_base64.")

if __name__ == "__main__":
    main()
