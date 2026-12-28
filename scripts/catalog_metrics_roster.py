"""Catalog #140. Compare a full native test roster without granting qualification."""
import hashlib
import json
import re
import uuid
import xml.etree.ElementTree as ET

# Run 51233328218, artifact 17621672243, on e1eef2f9.
HISTORICAL_COUNT = 4756
HISTORICAL_DIGEST = "1013dc92b429dada05f3868a79778249df4aa3ed94fb79dd00866d19cce447b7"
METRICS = (
    "04ae515b-41d3-59dc-2e07-3501f2416780",
    "dabb49cdc2c7aa62c787e5c11d54695ca763b51856cfcf57967a609588c1b11b",
    "Legacy.Maliev.CatalogService.Tests.Integration.CatalogMetricsHttpTests",
    "CatalogMetrics_ServesNumericSamplesWithoutDatabaseWork",
)
FULL_COUNT = HISTORICAL_COUNT + 1
EXPECTED_DIGEST = "c5d54a49e09e4e98e477530c60bb42e0e23cfb3a27156a487c5eccf29de67668"
MAX_BYTES = 32 * 1024 * 1024
NS = "{http://microsoft.com/schemas/VisualStudio/TeamTest/2010}"
ZERO = (
    "failed", "error", "timeout", "aborted", "inconclusive", "passedButRunAborted",
    "notRunnable", "notExecuted", "disconnected", "warning", "completed", "inProgress", "pending",
)
ASSEMBLY_PATH = "/Legacy.Maliev.CatalogService.Tests/bin/Release/net11.0/Legacy.Maliev.CatalogService.Tests.dll"
UNIT_TEST_TYPE = "13cdc9d9-ddb5-4fa4-a97d-d965ccfc6d4b"


def require(value, message):
    if not value:
        raise ValueError(message)


def guid(value):
    require(type(value) is str, "missing native identity")
    parsed = uuid.UUID(value)
    require(parsed.int and str(parsed) == value, "noncanonical native identity")
    return value


def only(parent, local):
    children = parent.findall(NS + local)
    require(len(children) == 1, "expected one direct " + local)
    return children[0]


def digest(rows):
    data = json.dumps(sorted(rows), separators=(",", ":"), sort_keys=True).encode()
    return hashlib.sha256(data).hexdigest()


def identities(data):
    """Join definitions, passed rows and entries from one report. This does not establish scope."""
    require(type(data) is bytes and 0 < len(data) <= MAX_BYTES, "TRX size")
    text = data.decode("utf-8-sig")
    require(not re.search(r"<!\s*(?:DOCTYPE|ENTITY)\b", text, re.I), "DTD or entity")
    doc = ET.fromstring(text)
    require(doc.tag == NS + "TestRun", "TRX namespace")
    guid(doc.get("id"))
    containers = {}
    for parent, child in (("TestDefinitions", "UnitTest"), ("Results", "UnitTestResult"),
                          ("TestEntries", "TestEntry"), ("TestLists", "TestList")):
        items = only(doc, parent)
        require(len(items) and all(item.tag == NS + child for item in items), "invalid " + parent)
        containers[parent] = items
    count = len(containers["Results"])
    require(len(containers["TestDefinitions"]) == len(containers["TestEntries"]) == count,
            "native cardinality")
    lists = {guid(item.get("id")) for item in containers["TestLists"]}
    require(len(lists) == len(containers["TestLists"]), "duplicate test list")
    summary = only(doc, "ResultSummary")
    require(summary.get("outcome") == "Completed", "incomplete result")
    counters = only(summary, "Counters")
    expected = {key: str(count) for key in ("total", "executed", "passed")}
    expected.update({key: "0" for key in ZERO})
    require(counters.attrib == expected, "all 16 counters must report exact passes")
    # Reject shadow containers, hidden duplicates and nested non-passing evidence anywhere.
    required = dict.fromkeys((*containers, "TestRun", "ResultSummary", "Counters"), 1)
    required.update(dict.fromkeys(("UnitTest", "TestMethod", "Execution", "UnitTestResult", "TestEntry"), count))
    required.update(TestList=len(lists), ErrorInfo=0)
    for item in doc.iter():
        local = item.tag.rsplit("}", 1)[-1]
        if local in required:
            required[local] -= 1
    require(not any(required.values()), "unexpected TRX structure or error")
    records = {}
    executions = set()
    names = set()
    assemblies = set()
    for definition in containers["TestDefinitions"]:
        test = guid(definition.get("id"))
        execution = guid(only(definition, "Execution").get("id"))
        method = only(definition, "TestMethod")
        source = method.get("codeBase", "")
        require(source.endswith(ASSEMBLY_PATH) and definition.get("storage") == source.lower()
                and method.get("adapterTypeName") == "executor://xunit/VsTestRunner3/netcore/",
                "unexpected test assembly or adapter")
        assemblies.add(source)
        name = definition.get("name", "")
        cls, member = method.get("className", ""), method.get("name", "")
        identity = cls + "." + member
        require(cls and member and (name == identity or name.startswith(identity + "(")),
                "contradictory native method")
        require(test not in records and execution not in executions and name not in names,
                "duplicate test, execution or display identity")
        executions.add(execution)
        names.add(name)
        records[test] = (execution, name, cls, member)
    require(len(assemblies) == 1, "mixed test assembly paths")
    entries = {}
    for entry in containers["TestEntries"]:
        test = guid(entry.get("testId"))
        execution = guid(entry.get("executionId"))
        group = guid(entry.get("testListId"))
        require(test in records and test not in entries and execution == records[test][0]
                and group in lists, "missing, duplicate or unrelated test entry")
        entries[test] = group
    result = {}
    for row in containers["Results"]:
        test = guid(row.get("testId"))
        require(test not in result and test in records, "duplicate or unrelated execution")
        execution, name, cls, member = records[test]
        require(row.get("testType") == UNIT_TEST_TYPE
                and row.get("executionId") == row.get("relativeResultsDirectory") == execution
                and row.get("testListId") == entries[test] and row.get("testName") == name
                and row.get("outcome") == "Passed", "result differs from its passing definition")
        result[test] = (test, hashlib.sha256(name.encode()).hexdigest(), cls, member)
    return tuple(result.values())


def check_historical(rows):
    """The digest includes the test ID, display-name hash, class and method for every row."""
    require(len(rows) == HISTORICAL_COUNT and digest(rows) == HISTORICAL_DIGEST,
            "historical roster mismatch")


def successor_digest(rows):
    """Compare identifiers only. A forecast supplied here cannot establish a native execution."""
    require(len(rows) == FULL_COUNT, "require one full 4757-row report")
    require(rows.count(METRICS) == 1, "missing exact Catalog metrics case")
    check_historical([row for row in rows if row != METRICS])
    require(digest(rows) == EXPECTED_DIGEST, "successor roster mismatch")
    return EXPECTED_DIGEST


def verify_successor(data):
    """Compare a single original full TRX. Never join separate runs or accept an older count."""
    return successor_digest(identities(data))
