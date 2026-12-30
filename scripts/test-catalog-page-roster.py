"""Offline roster behavior with the original #154 native archive and identity-only comparisons."""
import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest
from zipfile import ZipFile


SCRIPTS = Path(__file__).resolve().parent


def reader(name):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / (name + ".py"))
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


class CatalogPageRosterTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        path = archives / "18210024301.zip"
        with path.open("rb") as stream:
            checksum = hashlib.file_digest(stream, "sha256").hexdigest()
        if checksum != "f358ab984541d22b563565b0f17fbd8bbb743bb40ee3d20c7cd3732c6544d795":
            raise ValueError("original #154 native archive required")
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        cls.root = Path(folder.name)
        with ZipFile(path) as report:
            name, = [entry for entry in report.namelist() if entry.endswith(".trx")]
            cls.raw = report.read(name)
            (cls.root / "original.trx").write_bytes(cls.raw)
            for index, entry in enumerate(report.namelist()):
                if entry.endswith("/coverage.cobertura.xml"):
                    directory = cls.root / str(index)
                    directory.mkdir()
                    (directory / "coverage.cobertura.xml").write_bytes(report.read(entry))
        cls.gate = reader("verify-country-health-diagnostics")
        cls.metrics = reader("catalog_metrics_roster")
        cls.original = cls.metrics.identities(cls.raw)

    def test_previous_full_run_does_not_satisfy_the_current_gate(self):
        with self.assertRaisesRegex(ValueError, "ten Catalog page cases"):
            self.gate.verify_native(self.root, full=True)

    def test_explicit_previous_scope_keeps_the_full_metrics_roster(self):
        manifest = json.loads((SCRIPTS / "country-health-diagnostic-expected.json").read_bytes())
        proof = self.gate.verify_native(self.root, full=True, manifest_override=manifest, historical_metrics=True)
        self.assertEqual(proof["actualPassed"], 4757)
        self.assertEqual(proof["fullRosterSha256"], self.metrics.EXPECTED_DIGEST)
        self.assertEqual(proof["trxSha256"], hashlib.sha256(self.raw).hexdigest())

    def test_ambiguous_historical_scope_is_rejected(self):
        manifest = json.loads((SCRIPTS / "country-health-diagnostic-expected.json").read_bytes())
        for options in ({}, {"full": True}, {"manifest_override": manifest},
                        {"full": True, "historical_full": True, "manifest_override": manifest}):
            with self.subTest(options=tuple(options)), self.assertRaises(SystemExit):
                self.gate.verify_native(self.root, historical_metrics=True, **options)

    def test_additions_preserve_all_previous_identities_regardless_of_order(self):
        pages = reader("catalog_page_roster")
        rows = (*pages.PAGE_CASES, *reversed(self.original))
        self.assertEqual(pages.successor_digest(rows), pages.EXPECTED_DIGEST)

    def test_neither_an_omission_nor_a_duplicate_can_replace_a_page_case(self):
        pages = reader("catalog_page_roster")
        for index in range(len(pages.PAGE_CASES)):
            cases = list(pages.PAGE_CASES)
            del cases[index]
            with self.subTest(index=index), self.assertRaisesRegex(ValueError, "ten Catalog page cases"):
                pages.successor_digest((*self.original, *cases))
            with self.subTest(index=index), self.assertRaisesRegex(ValueError, "exact Catalog page case"):
                pages.successor_digest((*self.original, *cases, cases[0]))

    def test_every_field_of_each_added_case_is_required(self):
        pages = reader("catalog_page_roster")
        for index, case in enumerate(pages.PAGE_CASES):
            for field, replacement in enumerate(self.metrics.METRICS):
                cases = list(pages.PAGE_CASES)
                cases[index] = case[:field] + (replacement,) + case[field + 1:]
                with self.subTest(index=index, field=field), self.assertRaisesRegex(ValueError, "exact Catalog page case"):
                    pages.successor_digest((*self.original, *cases))

    def test_new_cases_cannot_displace_metrics_or_original_history(self):
        pages = reader("catalog_page_roster")
        prior = [row for row in self.original if row != self.metrics.METRICS]
        with self.assertRaisesRegex(ValueError, "exact Catalog metrics"):
            pages.successor_digest((*prior, prior[0], *pages.PAGE_CASES))
        with self.assertRaisesRegex(ValueError, "historical roster"):
            pages.successor_digest((*prior[1:], prior[1], self.metrics.METRICS, *pages.PAGE_CASES))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archives", type=Path)
    args, selection = parser.parse_known_args()
    archives = args.archives
    unittest.main(argv=[sys.argv[0], *selection], verbosity=2)
