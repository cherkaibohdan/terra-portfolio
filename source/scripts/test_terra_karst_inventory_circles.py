"""Inventory safeguards with field formats observed in the downloaded sources."""
import copy
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import terra_karst_inventory_circles as inventory
from observations import parse_site


class InventoryCircleTests(unittest.TestCase):
    def setUp(self):
        # Representative public source-field shapes; tests do not publish data.
        self.gsi = {"attributes": {"OBJECTID": 5, "KARST40KID": "IE_GSI_Karst_40K_1261",
                    "KARST_TYPE": "Cave", "KARST_NAME": None, "COUNTY": "Mayo",
                    "X_ITM": 516768.842, "Y_ITM": 762421.289, "XYACCURACY": "to within 20m"}}
        self.brgm = {"numCavite": "MPYAA0001356", "confidentialite": "public", "typeCavite": "naturelle",
                     "positionnement": "imprécis", "precisionXY": "614", "nomCavite": "TEST_CAVITY",
                     "statut": "abandon", "xouvl2e": "576772", "youvl2e": "1955988",
                     "dateMajCavite": "2007-03-02", "sourceCoordonnees": "carte au 1/25000"}

    def test_unknown_zero_nonfinite_are_not_exact_locations(self):
        for value in (None, "", "0", "-1", "Unknown", "NaN", "inf", True, "25 m", "50001"):
            self.assertIsNone(inventory.positive_precision(value), repr(value))
        self.assertEqual(inventory.positive_precision("12,5"), 12.5)

    def test_gsi_accepts_only_explicit_bounded_accuracy(self):
        self.assertEqual(inventory.gsi_precision("to within 20m"), 20)
        for value in ("Unknown", "approximately 20m", "more than 20m", "to within 0m"):
            self.assertIsNone(inventory.gsi_precision(value))

    def test_floor_is_clearly_different_from_reported_precision(self):
        circle, reason = inventory.gsi_circle(self.gsi, "2026-11-28")
        self.assertIsNone(reason)
        parsed = parse_site(circle)
        self.assertEqual(parsed["radius_m"], 250)
        self.assertIn("reported location precision 20 m", parsed["uncertainty_method"])
        self.assertIn("chosen public planning floor", parsed["uncertainty_method"])
        self.assertEqual(parsed["access"], "Unknown")
        self.assertIn("objectIds=5", parsed["sources"][0]["url"])
        self.assertIn("CC BY 4.0", parsed["sources"][1]["title"])
        self.assertTrue(53 <= parsed["lat"] <= 54)
        self.assertTrue(-10 <= parsed["lon"] <= -9)

    def test_missing_accuracy_is_excluded(self):
        self.gsi["attributes"]["XYACCURACY"] = "Unknown"
        self.assertEqual(inventory.gsi_circle(self.gsi, "2026-11-28"), (None, "unknown_or_unbounded_precision"))

    def test_brmg_rounding_source_attribution_and_access_unknown(self):
        circle, reason = inventory.brgm_circle(self.brgm, "46", "2026-11-28")
        self.assertIsNone(reason)
        parsed = parse_site(circle)
        self.assertEqual(parsed["radius_m"], 650)
        self.assertIn("precisionXY=614", parsed["uncertainty_method"])
        self.assertEqual(parsed["access"], "Unknown")  # abandonment is not public access
        self.assertIn("MPYAA0001356", parsed["sources"][0]["url"])
        self.assertIn("2007-03-02", parsed["sources"][0]["locator"])
        self.assertIn("Licence Ouverte 2.0", parsed["sources"][1]["title"])

    def test_confidential_and_commune_centroids_are_excluded(self):
        for field, value, reason in (("confidentialite", "confidentiel", "not_public"),
                                     ("positionnement", "centroïde de commune", "commune_centroid"),
                                     ("positionnement", "", "unknown_positioning")):
            row = {**self.brgm, field: value}
            self.assertEqual(inventory.brgm_circle(row, "46", "2026-11-28"), (None, reason))

    def test_french_cellar_is_not_a_natural_cave(self):
        self.brgm["typeCavite"] = "cave"
        self.assertEqual(inventory.brgm_circle(self.brgm, "46", "2026-11-28"), (None, "not_natural_cave"))

    def test_filled_destroyed_status_is_retained(self):
        for value in ("comblé", "remblayé", "détruit"):
            circle, reason = inventory.brgm_circle({**self.brgm, "statut": value}, "46", "2026-11-28")
            self.assertIsNone(reason)
            self.assertEqual(circle["access"], "Closed")

    def test_invalid_coordinates_are_rejected_before_projection(self):
        for value in ("NaN", "inf", None, "0"):
            self.assertEqual(inventory.brgm_circle({**self.brgm, "xouvl2e": value}, "46", "2026-11-28")[1],
                             "invalid_coordinates")
        self.gsi["attributes"]["X_ITM"] = float("nan")
        self.assertEqual(inventory.gsi_circle(self.gsi, "2026-11-28")[1], "invalid_coordinates")

    def test_misdeclared_csv_encoding_is_handled_without_replacement(self):
        text, encoding = inventory.decode_csv("précis;25".encode("cp1252"))
        self.assertEqual(text, "précis;25")
        self.assertEqual(encoding, "cp1252")

    def test_cache_hash_mismatch_fails_without_downloading(self):
        with tempfile.TemporaryDirectory() as folder:
            cache = Path(folder)
            (cache / "sample.raw").write_bytes(b"changed")
            (cache / "sample.manifest.json").write_text(json.dumps({"sha256": hashlib.sha256(b"original").hexdigest()}))
            with self.assertRaisesRegex(ValueError, "evidence hash"):
                inventory.cached_download(cache, "sample", "https://example.invalid")

    def test_distinct_ids_at_shared_center_survive(self):
        with tempfile.TemporaryDirectory() as folder:
            cache = Path(folder)
            second = copy.deepcopy(self.gsi)
            second["attributes"].update(OBJECTID=6, KARST40KID="IE_GSI_Karst_40K_1262")
            sources = {"gsi": json.dumps({"features": [self.gsi, second]}).encode(),
                       "gsi_item": json.dumps({"licenseInfo": "Creative Commons Attribution 4.0"}).encode(),
                       "brgm_cgu": b"Licence Ouverte V 2.0"}
            for name, raw in sources.items():
                (cache / f"{name}.raw").write_bytes(raw)
                (cache / f"{name}.manifest.json").write_text(json.dumps({"retrieved_at": "2026-11-28T00:00:00Z",
                                                                         "sha256": hashlib.sha256(raw).hexdigest()}))
            circles, manifest = inventory.build_batch(cache, departments=[])
            self.assertEqual(len(circles), 2)
            self.assertEqual(manifest["shared_centers"], 1)


if __name__ == "__main__":
    unittest.main()
