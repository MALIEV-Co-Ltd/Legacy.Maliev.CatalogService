"""Offline cases using immutable Catalog CI archives. Provide the folder containing both original ZIPs."""
import argparse
import hashlib
import importlib.util
from io import BytesIO
from pathlib import Path
import sys
import tempfile
import unittest
from xml.etree import ElementTree as ET
from zipfile import ZipFile
sys.path.insert(0, str(Path(__file__).resolve().parent))
import catalog_metrics_roster as m


def archive(artifact, expected):
    path = archives / f"{artifact}.zip"
    with path.open("rb") as file:
        raw = file.read(4 * 1024 * 1024)
    if len(raw) == 4 * 1024 * 1024 or hashlib.sha256(raw).hexdigest() != expected:
        raise ValueError("original archive required")
    return ZipFile(BytesIO(raw))


def report(artifact, expected):
    with archive(artifact, expected) as z:
        entry, = [n for n in z.namelist() if n.endswith(".trx")]
        return z.read(entry)


def reader(name):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class CatalogEnrollmentTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        with archive(17621672243, "ba4b088ef93bd1284046d696b9edd3a08209cd33c5b7aca33632d372653f402d") as z:
            for entry in z.infolist():
                path = self.root / entry.filename
                self.assertTrue(path.resolve().is_relative_to(self.root.resolve()))
                path.parent.mkdir(parents=True, exist_ok=True)
                with path.open("xb") as stream:
                    stream.write(z.read(entry))

    def test_original_suite_cannot_satisfy_the_current_full_gate(self):
        native = reader("verify-country-health-diagnostics")
        with self.assertRaisesRegex((SystemExit, ValueError), "4757"):
            native.verify_native(self.root, full=True)

    def test_original_suite_cannot_be_rebound_to_current_metrics_sources(self):
        retained = reader("retain-country-health-diagnostics")
        head = retained.git("rev-parse", "HEAD").decode().strip()
        with self.assertRaisesRegex((SystemExit, ValueError), "4757|incomplete metrics"):
            retained.evidence(self.root, head)


class CatalogRosterTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.original = report(17621672243, "ba4b088ef93bd1284046d696b9edd3a08209cd33c5b7aca33632d372653f402d")
        cls.historical_rows = m.identities(cls.original)
        cls.aliases = report(17620919020, "63e9cc2332cc52d0b2fc6fe8342eb623260768fb494cd9893587ebbe68b84b3d")

    def setUp(self):
        self.doc = ET.fromstring(self.aliases)
        self.units = self.doc.find(m.NS + "TestDefinitions")
        self.results = self.doc.find(m.NS + "Results")
        self.entries = self.doc.find(m.NS + "TestEntries")
        self.summary = self.doc.find(m.NS + "ResultSummary")
        self.counters = self.summary.find(m.NS + "Counters")

    def changed(self):
        return ET.tostring(self.doc, encoding="utf-8")

    def test_original_report_and_forecast_have_distinct_scopes(self):
        m.check_historical(self.historical_rows)
        self.assertEqual(len(self.historical_rows), 4756)
        self.assertEqual(m.digest(self.historical_rows), m.HISTORICAL_DIGEST)
        with self.assertRaisesRegex(ValueError, "4757"):
            m.verify_successor(self.original)
        self.assertEqual(m.successor_digest((m.METRICS, *reversed(self.historical_rows))), m.EXPECTED_DIGEST)

    def test_alias_report_never_passes_as_full(self):
        self.assertEqual(len(m.identities(self.aliases)), 5)
        with self.assertRaisesRegex(ValueError, "4757"):
            m.verify_successor(self.aliases)

    def test_number_alone_does_not_enrol_metrics(self):
        rows = self.historical_rows
        with self.assertRaisesRegex(ValueError, "exact Catalog metrics"):
            m.successor_digest((*rows, rows[0]))
        with self.assertRaisesRegex(ValueError, "exact Catalog metrics"):
            m.successor_digest((*rows[1:], m.METRICS, m.METRICS))
        with self.assertRaisesRegex(ValueError, "4757"):
            m.successor_digest((*rows[1:], m.METRICS))

    def test_every_metrics_identity_field_is_required(self):
        for index, other in enumerate(self.historical_rows[0]):
            with self.subTest(field=index):
                changed = list(m.METRICS)
                changed[index] = other
                with self.assertRaisesRegex(ValueError, "exact Catalog metrics"):
                    m.successor_digest((*self.historical_rows, tuple(changed)))

    def test_missing_historical_case_cannot_be_hidden_by_a_duplicate(self):
        rows = self.historical_rows
        with self.assertRaisesRegex(ValueError, "historical roster"):
            m.successor_digest((*rows[1:], rows[1], m.METRICS))

    def test_original_name_hash_class_and_method_are_independently_pinned(self):
        for index, other in enumerate(m.METRICS):
            with self.subTest(field=index):
                changed = list(self.historical_rows[0])
                changed[index] = other
                with self.assertRaisesRegex(ValueError, "historical roster"):
                    m.successor_digest((tuple(changed), *self.historical_rows[1:], m.METRICS))

    def test_entry_execution_must_match_its_definition(self):
        self.entries[0].set("executionId", self.entries[1].get("executionId"))
        with self.assertRaisesRegex(ValueError, "test entry"):
            m.identities(self.changed())

    def test_duplicate_definition_id(self):
        self.units[0].set("id", self.units[1].get("id"))
        with self.assertRaisesRegex(ValueError, "duplicate test"):
            m.identities(self.changed())

    def test_duplicate_definition_execution(self):
        first, second = (u.find(m.NS + "Execution") for u in self.units[:2])
        first.set("id", second.get("id"))
        with self.assertRaisesRegex(ValueError, "duplicate test"):
            m.identities(self.changed())

    def test_duplicate_entry_replacing_an_original(self):
        self.entries[0] = self.entries[1]
        with self.assertRaisesRegex(ValueError, "test entry"):
            m.identities(self.changed())

    def test_duplicate_result_replacing_an_original(self):
        self.results[0] = self.results[1]
        with self.assertRaisesRegex(ValueError, "unrelated execution"):
            m.identities(self.changed())

    def test_missing_entry(self):
        del self.entries[0]
        with self.assertRaisesRegex(ValueError, "cardinality"):
            m.identities(self.changed())

    def test_unknown_test_list(self):
        self.entries[0].set("testListId", self.units[0].get("id"))
        with self.assertRaisesRegex(ValueError, "test entry"):
            m.identities(self.changed())

    def test_actual_failure_overrides_passing_summary(self):
        self.results[0].set("outcome", "Failed")
        with self.assertRaisesRegex(ValueError, "result differs"):
            m.identities(self.changed())

    def test_wrong_test_type(self):
        self.results[0].set("testType", self.units[0].get("id"))
        with self.assertRaisesRegex(ValueError, "result differs"):
            m.identities(self.changed())

    def test_hidden_error_or_non_native_result(self):
        self.results[0].append(ET.Element(m.NS + "ErrorInfo"))
        with self.assertRaisesRegex(ValueError, "error"):
            m.identities(self.changed())
        self.results[0][-1].tag = "UnitTestResult"
        with self.assertRaisesRegex(ValueError, "structure"):
            m.identities(self.changed())

    def test_all_sixteen_counters_are_required(self):
        self.assertEqual(len(self.counters.attrib), 16)
        for field in tuple(self.counters.attrib):
            with self.subTest(field=field):
                original = self.counters.attrib.pop(field)
                with self.assertRaisesRegex(ValueError, "16 counters"):
                    m.identities(self.changed())
                self.counters.set(field, original)
        self.counters.set("notExecuted", "1")
        with self.assertRaisesRegex(ValueError, "16 counters"):
            m.identities(self.changed())

    def test_wrong_adapter_or_assembly_is_rejected(self):
        method = self.units[0].find(m.NS + "TestMethod")
        for key in ("adapterTypeName", "codeBase"):
            with self.subTest(key=key):
                old = method.get(key)
                method.set(key, "incorrect")
                with self.assertRaisesRegex(ValueError, "assembly or adapter"):
                    m.identities(self.changed())
                method.set(key, old)

    def test_xml_envelope_and_size(self):
        with self.assertRaisesRegex(ValueError, "DTD"):
            m.identities(b"<!DOCTYPE TestRun>" + self.aliases)
        with self.assertRaisesRegex(ValueError, "size"):
            m.identities(b" " * (m.MAX_BYTES + 1))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archives", type=Path)
    archives = parser.parse_args().archives
    unittest.main(argv=[sys.argv[0]], verbosity=2)
