from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from bender.__main__ import find_node, main, read_recipe
from bender.cost_guard import PORTABLE_NODE
from bender.recipe import InvalidRecipe, compile_recipe, mode_payload
from bender.upload import UploadError, Vendor, VendorError, journal, sync

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "chili-con-carne-gourmet.json"
RECIPES = "api/v3/auth/user/recipes"


class FakeVendor:
    """Exercise vendor protocol and retain writes when a gateway reply is lost."""
    def __init__(self):
        self.items = {}
        self.writes = []
        self.failure = None
        self.corrupt_steps = False
        self.hide_keyword_matches = False
        self.reject_category = False

    def request(self, endpoint, method, lang, payload):
        if lang != "it-IT":
            raise AssertionError("Unexpected locale")
        if method != "GET":
            self.writes.append(method)
        if endpoint == "api/v1/users":
            return {"user": {"id": 555}}
        if endpoint.startswith(RECIPES + "?"):
            rows = [dict(id=i, title=entry["title"]) for i, entry in self.items.items()]
            if self.hide_keyword_matches and "&q=" in endpoint:
                rows = []
            return {"recipes": rows, "totalPage": int(bool(rows)), "currentPage": 1, "total": len(rows)}
        if method == "POST":
            assert payload["status"] == "draft"
            assert payload["allowSocialSharing"] is False
            i = len(self.items) + 1
            self.items[i] = {**deepcopy(payload), "id": i}
            if self.failure == "create-lost":
                raise UploadError("HTTP 500")
            return {"recipe": {"id": i}}
        identifier = int(endpoint.rsplit("/", 1)[1])
        if method == "PUT":
            if self.reject_category and payload.get("categoryIds"):
                raise VendorError("Invalid category", status=403, code=40008)
            self.items[identifier] = {**deepcopy(payload), "id": identifier}
            if self.corrupt_steps:
                self.items[identifier]["servingSizes"][0]["steps"][1]["mode"]["deviceSettings"][0]["speed"] = 3
            if self.failure == "update-lost":
                raise UploadError("HTTP 500")
            return {}
        if method == "PATCH":
            assert payload == {"status": "private-publish"}
            self.items[identifier].update(payload)
            if self.failure == "private-lost":
                raise UploadError("HTTP 500")
            return {}
        return {"recipe": deepcopy(self.items[identifier])}


class RecipeTests(unittest.TestCase):
    def setUp(self):
        self.recipe = json.loads(FIXTURE.read_text(encoding="utf-8"))

    def test_chili_preserves_order_settings_and_servings(self):
        payload, warnings = compile_recipe(self.recipe)
        self.assertEqual(warnings, [])
        self.assertEqual(payload["deviceTypeIds"], [13])
        self.assertIs(payload["allowSocialSharing"], False)
        self.assertEqual(payload["status"], "draft")
        serving = payload["servingSizes"][0]
        self.assertEqual(serving["amount"], 2)
        self.assertEqual(len(serving["steps"]), 10)
        self.assertEqual(serving["steps"][0]["mode"]["deviceSettings"][0]["weight"], 80)
        self.assertEqual(serving["steps"][3]["mode"]["type"], "roasting")
        parameters = serving["steps"][5]["mode"]["deviceSettings"][0]
        self.assertEqual(parameters, {"order": 0, "time": 1440, "temperature": 100,
                                      "speed": 1, "clockwise": False})
        self.assertIsNone(serving["steps"][9]["mode"])

    def test_device_limits(self):
        cold = {"type": "manualCooking", "temperature": 0, "minutes": 99,
                "seconds": 0, "speed": 10, "rotationDirection": "right"}
        self.assertEqual(mode_payload(cold)["deviceSettings"][0]["time"], 5940)
        for override in ({"seconds": 1}, {"temperature": 100}, {"rotationDirection": "left"},
                         {"speed": True}, {"speed": 0}, {"temperature": 131}, {"temperature": 39}):
            with self.subTest(override=override), self.assertRaises(InvalidRecipe):
                mode_payload({**cold, **override})
        self.assertEqual(mode_payload({"type": "scale", "grams": 5000})["deviceSettings"][0]["weight"], 5000)
        self.assertEqual(mode_payload({"type": "turbo", "seconds": 20})["deviceSettings"][0]["time"], 20)
        for invalid in ({"type": "scale", "grams": 5001}, {"type": "turbo", "seconds": 21},
                        {"type": "steam", "minutes": 60, "seconds": 1},
                        {"type": "fermentation", "minutes": 30, "seconds": 0, "temperature": 70}):
            with self.subTest(invalid=invalid), self.assertRaises(InvalidRecipe):
                mode_payload(invalid)

    def test_bowl_and_roast_capacity(self):
        step = self.recipe["servingSize"]["steps"][3]
        step["bowlMl"] = 3001
        with self.assertRaisesRegex(InvalidRecipe, "boccale"):
            compile_recipe(self.recipe)
        step["bowlMl"] = 3000
        step["loadGrams"] = 501
        with self.assertRaisesRegex(InvalidRecipe, "rosolatura"):
            compile_recipe(self.recipe)
        step["loadGrams"] = 500
        del step["bowlMl"]
        _, warnings = compile_recipe(self.recipe)
        self.assertEqual(len(warnings), 1)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "recipe.json"
            path.write_text(json.dumps(self.recipe), encoding="utf-8")
            with patch("bender.__main__.find_browser") as launch:
                self.assertEqual(main(["upload", str(path)]), 1)
                launch.assert_not_called()

    def test_public_status_and_duplicate_key_rejected(self):
        self.recipe["status"] = "publish"
        with self.assertRaises(InvalidRecipe):
            compile_recipe(self.recipe)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "recipe.json"
            path.write_text('{"title":"uno","title":"due"}', encoding="utf-8")
            with self.assertRaises(InvalidRecipe):
                read_recipe(path)


class UploadTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name)
        self.payload, _ = read_recipe(FIXTURE)
        self.remote = FakeVendor()
        self.vendor = Vendor(self.remote.request, "it-IT")

    def sync(self, apply=True, confirm_missing=None):
        return sync(self.vendor, self.payload, self.path, apply=apply, confirm_missing=confirm_missing)

    def test_private_recipe_verified_and_second_upload_read_only(self):
        self.assertEqual(self.sync(apply=False), {"status": "absent", "verified": False})
        self.assertEqual(self.remote.writes, [])
        receipt = {"recipeId": 1, "status": "private-publish", "verified": True}
        self.assertEqual(self.sync(), receipt)
        self.assertEqual(self.remote.writes, ["POST", "PUT", "PATCH"])
        self.assertEqual(self.sync(), receipt)
        self.assertEqual(self.remote.writes, ["POST", "PUT", "PATCH"])

    def test_http_500_after_create_is_reconciled_without_reposting(self):
        self.remote.failure = "create-lost"
        self.remote.hide_keyword_matches = True
        with self.assertRaisesRegex(UploadError, "HTTP 500"):
            self.sync()
        self.assertEqual(self.sync(apply=False)["status"], "incomplete-draft")
        self.assertEqual(self.remote.writes, ["POST"])
        self.assertTrue(self.sync()["verified"])
        self.assertEqual(self.remote.writes, ["POST", "PUT", "PATCH"])

    def test_uncertain_create_with_no_visible_draft_does_not_repeat(self):
        self.remote.failure = "create-lost"
        with self.assertRaises(UploadError):
            self.sync()
        self.remote.items.clear()
        with self.assertRaisesRegex(UploadError, "incerto"):
            self.sync()
        self.assertEqual(self.remote.writes, ["POST"])
        self.assertEqual(self.sync(apply=False), {"status": "uncertain", "verified": False})

    def test_explicit_recovery_after_full_scan_can_confirm_private_recipe(self):
        self.remote.failure = "create-lost"
        with self.assertRaises(UploadError):
            self.sync()
        self.remote.items.clear()
        self.remote.failure = None
        with self.assertRaisesRegex(UploadError, "prima dell’invio"):
            self.sync(confirm_missing=lambda _: False)
        self.assertEqual(self.remote.writes, ["POST"])
        self.assertTrue(self.sync(confirm_missing=lambda _: True)["verified"])
        self.assertEqual(self.remote.writes, ["POST", "POST", "PUT", "PATCH"])

    def test_explicit_recovery_is_single_use_and_rechecks_after_confirmation(self):
        self.remote.failure = "create-lost"
        with self.assertRaises(UploadError):
            self.sync()
        self.remote.items.clear()

        def late_draft(_):
            self.remote.items[20] = {"title": self.payload["title"], "status": "draft", "id": 20}
            return True

        with self.assertRaisesRegex(UploadError, "comparsa"):
            self.sync(confirm_missing=late_draft)
        self.assertEqual(self.remote.writes, ["POST"])
        self.remote.items.clear()
        with self.assertRaisesRegex(UploadError, "HTTP 500"):
            self.sync(confirm_missing=lambda _: True)
        self.remote.items.clear()
        with self.assertRaisesRegex(UploadError, "già stato tentato"):
            self.sync(confirm_missing=lambda _: True)
        self.assertEqual(self.remote.writes, ["POST", "POST"])

    def test_ambiguous_update_and_publish_reconciled_by_readback(self):
        self.remote.failure = "update-lost"
        with self.assertRaises(UploadError):
            self.sync()
        self.remote.failure = "private-lost"
        with self.assertRaises(UploadError):
            self.sync()
        self.assertTrue(self.sync()["verified"])
        self.assertEqual(self.remote.writes, ["POST", "PUT", "PATCH"])

    def test_corrupted_draft_is_never_made_private(self):
        self.remote.corrupt_steps = True
        with self.assertRaisesRegex(UploadError, "non corrisponde"):
            self.sync()
        self.assertEqual(self.remote.writes, ["POST", "PUT"])

    def test_category_rejection_continues_on_same_draft_without_mutating_fixture(self):
        self.remote.reject_category = True
        self.assertTrue(self.sync()["verified"])
        self.assertEqual(self.remote.writes, ["POST", "PUT", "PUT", "PATCH"])
        self.assertEqual(len(self.remote.items), 1)
        self.assertNotIn("categoryIds", self.remote.items[1])
        self.assertEqual(self.payload["categoryIds"], [260])

    def test_homonym_and_concurrent_write_are_rejected(self):
        self.remote.items[20] = {"title": self.payload["title"].upper(), "status": "publish", "id": 20}
        with self.assertRaisesRegex(UploadError, "omonima"):
            self.sync()
        self.assertEqual(self.remote.writes, [])
        with journal(self.path), self.assertRaisesRegex(UploadError, "in corso"):
            self.sync()

    def test_missing_account_identity_prevents_all_writes(self):
        vendor = Vendor(lambda *args: {"user": {}}, "it-IT")
        with self.assertRaisesRegex(UploadError, "Identità"):
            sync(vendor, self.payload, self.path, apply=True)

    def test_readback_requires_smart_and_private_status(self):
        self.sync()
        self.remote.items[1]["deviceTypeIds"] = [12]
        with self.assertRaises(UploadError):
            self.sync()
        self.remote.items[1]["deviceTypeIds"] = [13]
        self.remote.items[1]["status"] = "publish"
        with self.assertRaises(UploadError):
            self.sync()


class RuntimeTests(unittest.TestCase):
    def test_windows_uses_portable_runtime_without_path_installation(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            executable = root / PORTABLE_NODE
            executable.parent.mkdir(parents=True)
            executable.touch()
            with patch("bender.__main__.ROOT", root), patch("bender.__main__.sys.platform", "win32"):
                with patch("bender.__main__.shutil.which", return_value=None) as path_lookup:
                    self.assertEqual(find_node(), str(executable))
                    path_lookup.assert_not_called()


if __name__ == "__main__":
    unittest.main()
