from copy import deepcopy
import base64
from http.client import HTTPConnection
import json
from pathlib import Path
import tempfile
from threading import Thread
import unittest
from unittest.mock import patch

from bender.importer import import_text, parse_recipe_page, target
from bender.library import Conflict, Library, scale_recipe, shopping, skynet_ingredients
from bender.recipe import InvalidRecipe
from bender.studio import StudioServer, Transfer

FIXTURE = Path(__file__).resolve().parents[1] / "bender" / "static" / "demo.json"


def chili():
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


class StudioModelTests(unittest.TestCase):
    def setUp(self):
        state = tempfile.TemporaryDirectory()
        self.addCleanup(state.cleanup)
        self.library = Library(Path(state.name))

    def test_create_search_duplicate_and_optimistic_version(self):
        row, created = self.library.save(chili(), ["Cena"], True)
        self.assertTrue(created)
        self.assertEqual(self.library.list("cipolla", "CENA", True)["total"], 1)
        same, created = self.library.save(chili(), [], False)
        self.assertFalse(created)
        self.assertEqual(same["id"], row["id"])
        recipe = chili()
        recipe["title"] = "Chili di prova"
        updated, _ = self.library.save(recipe, ["Cena"], True, row["id"], row["version"])
        with self.assertRaises(Conflict):
            self.library.delete(row["id"], row["version"])
        self.assertEqual(updated["version"], 2)

    def test_backup_restore_preserves_metadata_with_dedup(self):
        original, _ = self.library.save(chili(), ["Cena"], True)
        backup = self.library.backup()
        self.library.delete(original["id"], original["version"])
        self.assertEqual(self.library.restore(backup), {"created": 1, "duplicates": 0})
        self.assertEqual(self.library.restore(backup), {"created": 0, "duplicates": 1})
        self.assertTrue(self.library.list()["items"][0]["favorite"])

    def test_scaling_checks_bowl_and_preserves_cooking(self):
        original = chili()
        scaled = scale_recipe(original, 4)
        serving = scaled["recipe"]["servingSize"]
        self.assertEqual(serving["steps"][0]["mode"]["grams"], 160)
        self.assertEqual(serving["steps"][7]["bowlMl"], 3000)
        self.assertEqual(serving["steps"][5]["mode"], original["servingSize"]["steps"][5]["mode"])
        self.assertEqual(scaled["recipe"]["nutrients"], original["nutrients"])
        self.assertTrue(scaled["warnings"])
        with self.assertRaisesRegex(InvalidRecipe, "rosolatura"):
            scale_recipe(original, 5)
        original["servingSize"]["steps"][3]["loadGrams"] = 180
        with self.assertRaisesRegex(InvalidRecipe, "boccale"):
            scale_recipe(original, 5)

    def test_shopping_aggregates_and_exports_per_person_for_skynet(self):
        fixture = chili()
        second = deepcopy(fixture)
        second["servingSize"]["ingredientGroups"][0]["ingredients"][0].update(amount="0,25", unit="kg")
        items = shopping([fixture, second])
        self.assertIn({"name": "Manzo macinato", "amount": "500", "unit": "g"}, items)
        self.assertNotIn("Coriandolo fresco", [item["name"] for item in items])
        result = skynet_ingredients(fixture)
        self.assertIn({"nome": "Manzo macinato", "qta": 125.0, "unita": "g"}, result["ingredienti"])
        self.assertIn("Sale e pepe", [item["name"] for item in result["daVerificare"]])

    def test_markdown_and_schema_org_import(self):
        markdown = "# Piada\nPorzioni: 2\n## Ingredienti\n- 150 g di farina\n## Preparazione\n1. Mescola."
        data = import_text(markdown)["recipe"]["servingSize"]
        self.assertEqual(data["amount"], 2)
        self.assertEqual(data["ingredientGroups"][0]["ingredients"][0]["name"], "farina")
        page = """<script type="application/ld+json">
            {"@graph": [{"@type":"Recipe","name":"Piada","recipeYield":"2 piade",
              "recipeIngredient":["150 g farina"],"recipeInstructions":[{"@type":"HowToSection",
              "itemListElement":[{"@type":"HowToStep","text":"Mescola."}]}],
              "nutrition":{"calories":"280 kcal"}}]}</script>"""
        self.assertEqual(parse_recipe_page(page)["recipe"]["nutrients"][0]["amount"], 280)

    def test_public_fetch_rejects_private_dns_and_local_urls(self):
        local = [(2, 1, 6, "", ("127.0.0.1", 443))]
        with patch("bender.importer.socket.getaddrinfo", return_value=local):
            with self.assertRaisesRegex(InvalidRecipe, "pubblici"):
                target("https://recipes.example/recipe")
        for url in ("http://recipes.example", "https://user@recipes.example", "https://recipes.example:8080/"):
            with self.assertRaises(InvalidRecipe):
                target(url)


class StudioHttpTests(unittest.TestCase):
    def setUp(self):
        state = tempfile.TemporaryDirectory()
        self.addCleanup(state.cleanup)
        self.token = "synthetic-studio-integration-token"
        try:
            self.server = StudioServer(("127.0.0.1", 0), Library(Path(state.name)), self.token.encode())
        except PermissionError:
            self.skipTest("Il sandbox non consente socket loopback.")
        self.port = self.server.server_address[1]
        self.origin = f"http://127.0.0.1:{self.port}"
        self.worker = Thread(target=self.server.serve_forever, daemon=True)
        self.worker.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def call(self, method, path, body=None, headers=None):
        headers = dict(headers or {})
        if body is not None:
            headers["Content-Type"] = "application/json"
            body = json.dumps(body).encode()
        client = HTTPConnection("127.0.0.1", self.port, timeout=4)
        try:
            client.request(method, path, body=body, headers=headers)
            response = client.getresponse()
            data = response.read()
            if "json" in response.getheader("Content-Type", ""):
                data = json.loads(data)
            return response.status, data
        finally:
            client.close()

    def test_pwa_crud_duplicate_backup_and_http_authorization(self):
        self.assertEqual(self.call("GET", "/")[0], 200)
        self.assertEqual(self.call("GET", "/manifest.webmanifest")[1]["display"], "standalone")
        self.assertEqual(self.call("GET", "/sw.js")[0], 200)
        self.assertEqual(self.call("GET", "/api/v1/status", headers={"Host": "invalid.example"})[0], 403)
        self.assertEqual(self.call("POST", "/api/v1/recipes", {"recipe": chili()})[0], 403)
        local = {"Origin": self.origin}
        status, response = self.call("POST", "/api/v1/recipes", {"recipe": chili()}, local)
        self.assertEqual(status, 201)
        record = response["record"]
        self.assertEqual(self.call("POST", "/api/v1/recipes", {"recipe": chili()}, local)[0], 200)
        bearer = {"Authorization": "Bearer " + self.token}
        self.assertEqual(self.call("GET", "/api/v1/recipes/" + record["id"], headers=bearer)[0], 200)
        self.assertEqual(self.call("POST", "/api/v1/recipes", {"recipe": chili()}, bearer)[0], 403)
        status, purchase = self.call("POST", "/api/v1/skynet/ingredients", {"id": record["id"]}, bearer)
        self.assertEqual(status, 200)
        self.assertGreater(len(purchase["ingredienti"]), 10)
        self.assertEqual(self.call("GET", "/api/v1/transfers", headers=bearer)[0], 403)
        backup = self.call("GET", "/api/v1/backup")[1]
        self.assertEqual(self.call("POST", "/api/v1/backup/restore", backup, local)[1]["duplicates"], 1)

    def test_remote_browser_gate_requires_owner_and_active_login(self):
        self.server.origin = "https://studio.example"
        self.server.transfer = Transfer(Path("/tmp"), "unused", Path("/run/bender-web"))
        self.server.transfer.status = {"phase": "login", "id": "test"}
        path = "/api/v1/transfers/browser-auth"
        basic = "Basic " + base64.b64encode(("bender:" + self.token).encode()).decode()
        remote = {"Host": "studio.example", "Authorization": basic}
        self.assertEqual(self.call("GET", path)[0], 403)
        self.assertEqual(self.call("GET", path, headers={"Host": "studio.example"})[0], 401)
        self.assertEqual(self.call("GET", path, headers={"Host": "studio.example", "Authorization": "Bearer " + self.token})[0], 403)
        self.assertEqual(self.call("GET", path, headers=remote)[0], 200)
        status = self.call("GET", "/api/v1/status", headers=remote)[1]
        self.assertTrue(status["webTransfer"])
        self.assertFalse(status["desktopTransfer"])
        self.assertTrue(self.call("GET", "/api/v1/transfers", headers=remote)[1]["browserPath"].startswith("/browser/"))
        self.assertEqual(self.call("POST", "/api/v1/transfers/cancel", {"id": "test"}, remote)[0], 403)
        self.assertEqual(self.call("POST", "/api/v1/transfers/cancel", {"id": "test"}, dict(remote, Origin="https://studio.example"))[0], 202)
        self.assertEqual(self.call("GET", path, headers=remote)[0], 403)
        self.assertNotIn("browserPath", self.server.transfer.get())
        self.assertEqual(self.call("POST", "/api/v1/transfers/continue", {"id": "test"}, dict(remote, Origin="https://studio.example"))[0], 409)


if __name__ == "__main__":
    unittest.main()
