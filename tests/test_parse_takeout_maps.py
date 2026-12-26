"""End-to-end tests for scripts/parse_takeout_maps.py.

Stdlib only: run with `python3 -m unittest discover tests`.
"""
import csv
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "parse_takeout_maps.py"

# CID 0x52963a5addd52a99 == 5951008119559891609
FTID_URL = ("https://www.google.com/maps/place/Bocca/data=!4m2!3m1!1s"
            "0x48761b2d1a5b8e71:0x52963a5addd52a99")
CID_URL = "http://maps.google.com/?cid=5951008119559891609"


def _write_csv(path: Path, rows):
    with path.open("w", newline="", encoding="utf-8") as f:
        csv.writer(f).writerows([("Title", "Note", "URL", "Comment"), *rows])


def _run(folder: Path, *flags):
    out = subprocess.run([sys.executable, "-I", str(SCRIPT), str(folder), *flags],
                         check=True, capture_output=True, text=True)
    return json.loads(out.stdout)


class DedupeTest(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        root = Path(self._td.name)
        _write_csv(root / "Starred places.csv", [
            ("Bocca", "pasta", FTID_URL, ""),
            # Different venue, same name, different city.
            ("Dishoom", "", "https://www.google.com/maps/place/Dishoom/@51.5246,-0.0769,17z", ""),
        ])
        _write_csv(root / "Want to go.csv", [
            ("Bocca", "", FTID_URL, ""),
            ("Dishoom", "", "https://www.google.com/maps/place/Dishoom/@55.9533,-3.1883,17z", ""),
            # Same venue as the Starred Dishoom, URL differs but coords match.
            ("Dishoom", "breakfast", "https://www.google.com/maps/place/Dishoom/@51.52461,-0.07688,15z", ""),
        ])
        (root / "Saved Places.json").write_text(json.dumps({
            "type": "FeatureCollection",
            "features": [{
                "type": "Feature",
                "geometry": {"type": "Point", "coordinates": [-0.1337, 51.5101]},
                "properties": {"google_maps_url": CID_URL,
                               "location": {"name": "Bocca", "address": "1 Soho Sq"}},
            }],
        }), encoding="utf-8")
        self.root = root

    def tearDown(self):
        self._td.cleanup()

    def test_without_dedupe_keeps_every_row(self):
        self.assertEqual(len(_run(self.root)), 6)

    def test_merges_same_venue_across_lists_and_keeps_coords(self):
        bocca = [p for p in _run(self.root, "--dedupe") if p["name"] == "Bocca"]
        self.assertEqual(len(bocca), 1)
        b = bocca[0]
        self.assertEqual(sorted(b["source_lists"]),
                         ["Saved Places", "Starred places", "Want to go"])
        self.assertEqual((b["lat"], b["lng"]), (51.5101, -0.1337))
        self.assertEqual(b["address"], "1 Soho Sq")
        self.assertEqual(b["note"], "pasta")

    def test_keeps_different_venues_that_share_a_name(self):
        dishoom = [p for p in _run(self.root, "--dedupe") if p["name"] == "Dishoom"]
        self.assertEqual(len(dishoom), 2)
        london = next(p for p in dishoom if round(p["lat"]) == 52)
        self.assertEqual(sorted(london["source_lists"]), ["Starred places", "Want to go"])
        self.assertEqual(london["note"], "breakfast")

    def test_different_place_ids_never_merge(self):
        feats = [  # 22 m apart, same name, distinct CIDs
            ("?cid=1", [-0.1, 51.5]), ("?cid=2", [-0.1, 51.5002]),
            # Takeout's "no location" placeholder is [0, 0], not a real point.
            ("?cid=3", [0, 0]), ("?cid=4", [0, 0]),
        ]
        (self.root / "Saved Places.json").write_text(json.dumps({
            "type": "FeatureCollection",
            "features": [{"type": "Feature",
                          "geometry": {"type": "Point", "coordinates": c},
                          "properties": {"google_maps_url": "http://maps.google.com/" + q,
                                         "location": {"name": "Pret"}}}
                         for q, c in feats],
        }), encoding="utf-8")
        pret = [p for p in _run(self.root, "--dedupe") if p["name"] == "Pret"]
        self.assertEqual(len(pret), 4)
        self.assertEqual(sum(p["lat"] is None for p in pret), 2)

    def test_no_list_membership_or_coords_lost(self):
        raw, merged = _run(self.root), _run(self.root, "--dedupe")
        pairs = lambda ps, key: {(p["name"], lst) for p in ps for lst in key(p)}
        self.assertEqual(pairs(raw, lambda p: [p["source_list"]]),
                         pairs(merged, lambda p: p["source_lists"]))
        self.assertEqual({p["name"] for p in raw if p["lat"] is not None},
                         {p["name"] for p in merged if p["lat"] is not None})


class OutPathTest(unittest.TestCase):
    def test_out_creates_missing_parent_folders(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _write_csv(root / "Want to go.csv", [("Bocca", "", FTID_URL, "")])
            out = root / "data" / "nested" / "saved_places.json"
            subprocess.run([sys.executable, "-I", str(SCRIPT), str(root), "--out", str(out)],
                           check=True, capture_output=True, text=True)
            self.assertEqual([p["name"] for p in json.loads(out.read_text())], ["Bocca"])


class ReparseTest(unittest.TestCase):
    """Re-running with --out over an existing snapshot."""

    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.export = Path(self._td.name) / "export"
        self.export.mkdir()
        self.out = Path(self._td.name) / "saved_places.json"
        _write_csv(self.export / "Want to go.csv", [("Bocca", "", FTID_URL, "")])

    def tearDown(self):
        self._td.cleanup()

    def _parse(self):
        return subprocess.run(
            [sys.executable, "-I", str(SCRIPT), str(self.export),
             "--out", str(self.out), "--dedupe"], capture_output=True, text=True)

    def _cache_coords(self):
        self.assertEqual(self._parse().returncode, 0)
        places = json.loads(self.out.read_text(encoding="utf-8"))
        places[0]["lat"], places[0]["lng"] = 51.5101, -0.1337
        self.out.write_text(json.dumps(places), encoding="utf-8")

    def _assert_refused(self):
        before = self.out.read_bytes()
        res = self._parse()
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("Nothing written", res.stderr)
        self.assertEqual(self.out.read_bytes(), before)

    def test_keeps_cached_coords(self):
        self._cache_coords()
        # Same place under its other URL form, plus a new place and one with no URL.
        _write_csv(self.export / "Want to go.csv", [
            ("Bocca", "", CID_URL, ""), ("New", "", "http://maps.google.com/?cid=7", ""),
            ("Bocca", "no url", "", "")])
        self.assertEqual(self._parse().returncode, 0)
        self.assertEqual(
            [(p["lat"], p["lng"]) for p in json.loads(self.out.read_text(encoding="utf-8"))],
            [(51.5101, -0.1337), (None, None), (None, None)])

    def test_new_export_coords_beat_cached(self):
        self._cache_coords()
        _write_csv(self.export / "Want to go.csv",
                   [("Bocca", "", FTID_URL + "!3d51.6!4d-0.2", "")])
        self.assertEqual(self._parse().returncode, 0)
        p = json.loads(self.out.read_text(encoding="utf-8"))[0]
        self.assertEqual((p["lat"], p["lng"]), (51.6, -0.2))

    def test_unreadable_input_keeps_snapshot(self):
        self._cache_coords()
        for name in ("takeout-002.zip", "Saved Places.json", "To visit.csv"):
            with self.subTest(name):
                bad = self.export / name
                bad.write_bytes(b"\xff\xfe not valid")
                self._assert_refused()
                bad.unlink()

    def test_macos_metadata_files_are_ignored(self):
        for name in ("._Want to go.csv", "._takeout-001.zip", "._Saved Places.json"):
            (self.export / name).write_bytes(b"\x00\x05\x16\x07\xff")
        res = self._parse()
        self.assertEqual(res.returncode, 0, res.stderr)

    def test_empty_export_keeps_snapshot(self):
        self._cache_coords()
        (self.export / "Want to go.csv").unlink()
        self._assert_refused()

    def test_unreadable_snapshot_is_not_overwritten(self):
        for text in ('[{"name": "Bocca", "lat": 51.5', '{"places": []}', "null"):
            with self.subTest(text):
                self.out.write_text(text, encoding="utf-8")
                self._assert_refused()


if __name__ == "__main__":
    unittest.main()
