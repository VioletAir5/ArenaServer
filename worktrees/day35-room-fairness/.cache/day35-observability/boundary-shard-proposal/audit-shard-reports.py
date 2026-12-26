#!/usr/bin/env python3
"""Audit the complete two-shard CTest run without treating unowned cases as skips."""
import argparse
import ast
from collections import Counter
import json
from pathlib import Path
import xml.etree.ElementTree as ET

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--source', type=Path, required=True)
parser.add_argument('--first', type=Path, required=True)
parser.add_argument('--second', type=Path, required=True)
parser.add_argument('--junit', type=Path, required=True)
parser.add_argument('--output', type=Path, required=True)
args = parser.parse_args()
module = ast.parse(args.source.read_text())

def named_calls(function):
    return sorted((call for call in ast.walk(module) if isinstance(call, ast.Call)
        and isinstance(call.func, ast.Name) and call.func.id == function), key=lambda call: call.lineno)

full_calls = named_calls('mutation')
full = [call.args[0].value for call in full_calls]
expected_code = {call.args[0].value: call.args[2].value for call in full_calls}
units = [call.args[0].value for call in named_calls('room_shape_mutation')]
common = ['current_production_sources_and_twenty_two_qualified_rpc_contracts',
          'lexical_cache_keeps_exact_source_identity', *units]
assert len(full) == len(set(full)) == 68
assert len(units) == 14 and len(common) == len(set(common)) == 16
reports = [json.loads(path.read_text()) for path in (args.first, args.second)]
executed = []
for index, report in enumerate(reports):
    assert report['passed'] is True
    shard = report['shard']
    assigned = full[index::2]
    assert shard == dict(index=index, count=2, full_order=full,
                         assigned=assigned, executed=assigned)
    cases = report['cases']
    assert len(cases) == 50 and len({case['name'] for case in cases}) == 50
    assert all(case['passed'] is True and not case.get('skipped')
               and case.get('status') not in ('skipped', 'notrun') for case in cases)
    actual = [case['name'] for case in cases if case.get('scope') == 'full source analyze']
    assert actual == assigned
    for case in cases:
        if case['name'] in expected_code:
            assert case['expected_rejection'] == expected_code[case['name']]
    actual_common = [case['name'] for case in cases if case.get('scope') != 'full source analyze']
    assert Counter(actual_common) == Counter(common)
    assert report['coverage'] == dict(full_source_mutations=34,
        full_source_mutations_total=68, native_registration_units=14,
        full_source_baselines=1, lexical_cache_identity=1)
    executed.append(set(actual))
assert not executed[0] & executed[1]
assert executed[0] | executed[1] == set(full)
tests = ET.parse(args.junit).getroot().findall('.//testcase')
expected_tests = ['ArchitectureBoundaryLint', 'ArchitectureBoundaryContract',
                  'ArchitectureBoundaryContractShard2']
assert Counter(test.attrib['name'] for test in tests) == Counter(expected_tests)
assert all(test.find('failure') is None and test.find('error') is None
           and test.find('skipped') is None for test in tests)
result = dict(passed=True, CTest_names=expected_tests, CTest_skips=0,
    unique_full_union=sorted(executed[0] | executed[1]), full_union_count=68,
    full_intersection=[], assigned_per_shard=[34, 34],
    common_names_each_shard=common, common_per_shard=16,
    no_unassigned_case_recorded_as_skipped=True,
    full_source=full)
args.output.write_text(json.dumps(result, indent=2)+'\n')
print('Three CTests passed; two disjoint full-source shards cover exactly 68 mutations.')
