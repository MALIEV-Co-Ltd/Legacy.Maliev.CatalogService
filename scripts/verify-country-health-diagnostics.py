"""Require actual passing Country/health diagnostic native inventory and all counters; forecasts are not results."""
import collections
import hashlib
import importlib.util
import json
import re
from pathlib import Path
import sys
import uuid
import xml.etree.ElementTree as ET

import subprocess


HEALTH_ALIAS_METHODS = (
    "LegacyLiveness_PreservesAnonymousVerbsAndCaseWithoutDependencyCalls",
    "Readiness_PreservesPrivateFailureDeduplicationAndSuccessReset",
    "LegacyReadiness_IncludesUntaggedChecksUnderCurrentStrongerPolicy",
    "LegacyAliases_DoNotAcquireCurrentHealthInstanceHeaders",
    "HealthAliases_PreserveBusinessAuthenticationAndNearRouteMisses",
)
HEALTH_ALIAS_CLASS = "Legacy.Maliev.CatalogService.Tests.Controllers.LegacyCatalogHealthHttpTests"


def verify_native(root, full=False, manifest_override=None, aliases=False, *, historical_full=False, historical_metrics=False):
    if historical_full and historical_metrics:
        raise SystemExit('Choose only one historical roster')
    if (historical_full or historical_metrics) and (not full or manifest_override is None):
        raise SystemExit('Historical full evidence requires its original manifest')
    manifest = manifest_override if manifest_override is not None else json.loads((Path(__file__).parent / 'country-health-diagnostic-expected.json').read_text())
    if sum(manifest['methods'].values()) != 20 or manifest['forecast'] != 20:
        raise SystemExit('Require the original 20 Country/health diagnostic cases')
    expected = dict(manifest['methods'])
    if full and aliases:
        raise SystemExit('Choose full or alias-only evidence, not both')
    additions = manifest.get('healthAliasMethods', {})
    if additions or aliases or full:
        required_aliases = {HEALTH_ALIAS_CLASS + '.' + name: 1 for name in HEALTH_ALIAS_METHODS}
        if additions != required_aliases or manifest.get('healthAliasForecast') != 5:
            raise SystemExit('Require the exact five reviewed health alias methods')
    if full:
        if manifest['fullForecast'] != 4756:
            raise SystemExit('Require the reviewed full 4756 execution forecast')
        expected.update(additions)
    elif aliases:
        expected = dict(additions)
    total = manifest['fullForecast'] if full else manifest['healthAliasForecast'] if aliases else manifest['forecast']
    reports = list(root.rglob('*.trx'))
    if len(reports) != 1:
        raise SystemExit('Require one actual TRX')
    ns = {'t': 'http://microsoft.com/schemas/VisualStudio/TeamTest/2010'}

    def bounded_bytes(path, maximum):
        with path.open('rb') as stream:
            data = stream.read(maximum + 1)
        if len(data) > maximum:
            raise SystemExit('XML exceeds finite evidence size bound')
        return data

    def xml(data):
        try:
            text = data.decode('utf-8-sig')
        except UnicodeDecodeError:
            raise SystemExit('Evidence must be UTF8 XML')
        if re.search(r'<!\s*(?:DOCTYPE|ENTITY)\b', text, re.I):
            raise SystemExit('DTD/entity declarations are forbidden')
        return ET.fromstring(text)

    def guid(value):
        try:
            parsed = uuid.UUID(value)
        except (ValueError, TypeError, AttributeError):
            raise SystemExit('Missing native GUID identity')
        if parsed.int == 0 or str(parsed) != value:
            raise SystemExit('Native GUID must be canonical nonzero lowercase D format')
        return value

    report = bounded_bytes(reports[0], 32 * 1024 * 1024)
    roster_digest = None
    if full and not historical_full:
        # Only retained receipts select an older roster. The CLI always requires the new cases.
        # Read one snapshot for the roster, diagnostic checks and final proof digest.
        module = 'catalog_metrics_roster' if historical_metrics else 'catalog_page_roster'
        spec = importlib.util.spec_from_file_location(module, Path(__file__).with_name(module + '.py'))
        roster = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(roster)
        roster_digest = roster.verify_successor(report)
        expected['.'.join(roster.METRICS[2:])] = 1
        if not historical_metrics:
            expected.update(collections.Counter('.'.join(case[2:]) for case in roster.PAGE_CASES))
        total = roster.FULL_COUNT
    doc = xml(report)
    if doc.tag != '{' + ns['t'] + '}TestRun':
        raise SystemExit('Require exact namespaced TestRun')
    summary = doc.findall('./t:ResultSummary', ns)
    if len(summary) != 1 or sum(node.tag.split('}')[-1] == 'ResultSummary' for node in doc.iter()) != 1 or summary[0].get('outcome') != 'Completed':
        raise SystemExit('Require one direct Completed ResultSummary globally')
    counter_nodes = summary[0].findall('./t:Counters', ns)
    if len(counter_nodes) != 1 or sum(node.tag.split('}')[-1] == 'Counters' for node in doc.iter()) != 1:
        raise SystemExit('Require one direct Counters globally')
    definition_nodes = doc.findall('./t:TestDefinitions', ns)
    result_nodes = doc.findall('./t:Results', ns)
    if len(definition_nodes) != 1 or len(result_nodes) != 1:
        raise SystemExit('Require unique direct definitions/results containers')
    if any(node.tag != '{' + ns['t'] + '}UnitTest' for node in definition_nodes[0]) or any(node.tag != '{' + ns['t'] + '}UnitTestResult' for node in result_nodes[0]):
        raise SystemExit('Unexpected native definition/result node')
    definitions = {}
    definition_executions = set()
    for unit in doc.findall('./t:TestDefinitions/t:UnitTest', ns):
        methods = unit.findall('t:TestMethod', ns)
        execution_nodes = unit.findall('t:Execution', ns)
        if len(methods) != 1 or len(execution_nodes) != 1:
            raise SystemExit('Missing unique native test definition')
        test_id = guid(unit.get('id'))
        execution_id = guid(execution_nodes[0].get('id'))
        identity = methods[0].get('className', '') + '.' + methods[0].get('name', '')
        if test_id in definitions or execution_id in definition_executions:
            raise SystemExit('Duplicate native definition identity')
        definition_executions.add(execution_id)
        definitions[test_id] = (identity, execution_id, unit.get('name'))
    actual = collections.Counter()
    executions, names, used = set(), set(), set()
    results = doc.findall('./t:Results/t:UnitTestResult', ns)
    for result in results:
        test_id = guid(result.get('testId'))
        definition = definitions.get(test_id)
        identity = definition[0] if definition else None
        name = result.get('testName', '')
        execution = guid(result.get('executionId'))
        if (not identity or not execution or execution in executions or name in names or result.get('outcome') != 'Passed'
                or result.find('t:Output/t:ErrorInfo', ns) is not None):
            raise SystemExit('Missing, duplicate or nonpassing native execution')
        if not (name == identity or name.startswith(identity + '(')):
            raise SystemExit('Result contradicts native test method')
        if definition[1] != execution or definition[2] != name:
            raise SystemExit('Execution/name differs from native definition')
        if identity in expected:
            actual[identity] += 1
        elif not full:
            raise SystemExit('Unexpected focused method: ' + identity)
        executions.add(execution)
        names.add(name)
        used.add(result.get('testId'))
    if dict(actual) != expected or used != set(definitions) or len(results) != total:
        raise SystemExit('Exact native execution inventory mismatch')
    counters = counter_nodes[0]
    required = {key: total for key in ['total', 'executed', 'passed']}
    required.update({key: 0 for key in ['failed', 'error', 'timeout', 'aborted', 'inconclusive', 'passedButRunAborted',
     'notRunnable', 'notExecuted', 'disconnected', 'warning', 'completed', 'inProgress', 'pending']})
    if set(counters.attrib) != set(required) or any(counters.get(key) != str(value) for key, value in required.items()):
        raise SystemExit('All 16 counters must confirm actual passes without skips')
    raw = list(root.rglob('coverage.cobertura.xml'))
    digests = {hashlib.sha256(bounded_bytes(path, 64 * 1024 * 1024)).hexdigest() for path in raw}
    if len(digests) != 1 or len(raw) != 2:
        raise SystemExit('Require two identical generated-inclusive raw coverage copies')
    coverage = xml(bounded_bytes(raw[0], 64 * 1024 * 1024))
    if coverage.tag != 'coverage':
        raise SystemExit('Require exact coverage root')
    packages = coverage.findall('./packages/package')
    for assembly in ['Api', 'Application', 'Data', 'Domain']:
        if not any(p.get('name') == 'Legacy.Maliev.CatalogService.' + assembly and p.findall('.//line') for p in packages):
            raise SystemExit('Missing owned executable coverage inventory: ' + assembly)
    proof = {'actualPassed': total, 'countryHealthDiagnosticActualPassed': 0 if aliases else 10, 'failed': 0, 'skipped': 0,
     'methods': dict(actual), 'trxSha256': hashlib.sha256(report).hexdigest(),
     'rawSha256': next(iter(digests)), 'rawCopies': len(raw), 'exclusions': [],
     'actualProducerJoinProven': False, 'fullSuiteCoverageFloor': 'separate existing coverage gate' if full else False}
    if roster_digest is not None:
        proof['fullRosterSha256'] = roster_digest
    return proof


def main():
    root = Path(sys.argv[1])
    full = '--full' in sys.argv[2:]
    aliases = '--aliases' in sys.argv[2:]
    if aliases and '--exports' in sys.argv[2:]:
        raise SystemExit('Alias-only evidence cannot impersonate original diagnostic exports')
    proof = verify_native(root, full, aliases=aliases)
    proof_name = 'catalog-health-alias-proof.json' if aliases else 'country-health-diagnostic-proof.json'
    (root / proof_name).write_text(json.dumps(proof, indent=2) + '\n')
    if '--exports' in sys.argv[2:]:
        subprocess.run([sys.executable, '-B', str(Path(__file__).parent / 'retain-country-health-diagnostics.py'), str(root), '--seal'], check=True, timeout=60)
    print(json.dumps(proof, indent=2))


if __name__ == '__main__':
    main()
