"""Run a reviewed installed comparator against synthetic directional contracts.

Requires explicit absolute paths and a pinned helper hash. Writes only a new
evidence directory. Does not install skills, invoke models, or use real documents.
"""
import argparse
from contextlib import ExitStack
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import skill_install as w


FILES = ('SKILL.md', 'agents/openai.yaml', 'assets/icon.svg',
         'references/formats.md', 'scripts/contract.py')
OP = 'POST /synthetic-items'


def write_new(path, data):
    with path.open('x', encoding='utf-8', newline='\n') as stream:
        json.dump(data, stream, indent=2, sort_keys=True)
        stream.write('\n')


def pair(request_before, request_after, response_before=None, response_after=None):
    response_before = response_before or {'type': 'string', 'enum': ['queued']}
    response_after = response_after or deepcopy(response_before)
    return {'before': {'operations': {OP: {'request': request_before, 'response': response_before}}},
            'after': {'operations': {OP: {'request': request_after, 'response': response_after}}}}


def scenarios():
    queued = {'type': 'string', 'enum': ['queued']}
    expanded = {'type': 'string', 'enum': ['queued', 'active']}
    required_before = {'type': 'object', 'properties': {'id': {'type': 'string'}},
                       'required': ['id'], 'additionalProperties': False}
    required_after = deepcopy(required_before)
    required_after['properties']['label'] = {'type': 'string'}
    required_after['required'].append('label')
    removed = pair(queued, queued)
    removed['after']['operations'] = {}
    unsupported = {'type': 'string', 'pattern': '^[A-Z]+$'}
    invalid = {'type': 'string', 'enum': []}
    return [
        ('unchanged-supported', pair(queued, queued), 0, 'compatible-within-supported-subset', None),
        ('request-enum-expanded', pair(queued, expanded), 0, 'compatible-within-supported-subset', None),
        ('response-enum-expanded', pair(queued, queued, queued, expanded), 0, 'breaking', '/response'),
        ('combined-enum-expansion', pair(queued, expanded, queued, expanded), 0, 'breaking', '/response'),
        ('required-request-field-added', pair(required_before, required_after), 0, 'breaking', '/request'),
        ('operation-removed', removed, 0, 'breaking', OP),
        ('unsupported-pattern', pair(unsupported, unsupported), 0, 'manual-review-required', None),
        ('invalid-empty-enum', pair(invalid, invalid), 2, 'error', None),
    ]


def run(skill_root, evidence, expected_helper_sha256):
    if os.name != 'nt':
        raise ValueError('Windows installed-package test; native read locks required')
    skill_root, evidence = w.absolute(skill_root), w.absolute(evidence)
    if skill_root.is_relative_to(evidence) or evidence.is_relative_to(skill_root):
        raise ValueError('evidence and installed package must not overlap')
    if os.path.lexists(evidence):
        raise FileExistsError('evidence already exists; inspect it rather than repeat an uncertain run')
    results, before = [], {}
    with ExitStack() as stack:
        pinned = {}
        w.pin_chain(skill_root, stack, pinned)
        w.pin_chain(evidence.parent, stack, pinned)
        held = {}
        for rel in FILES:
            w.pin_chain((skill_root / rel).parent, stack, pinned)
            stream = w.locked_file(skill_root / rel, stack)
            if os.fstat(stream.fileno()).st_size > 1024 * 1024:
                raise ValueError('installed package file exceeds bounded invocation scope')
            data = stream.read(1024 * 1024 + 1)
            if len(data) > 1024 * 1024:
                raise ValueError('installed package file exceeds bounded invocation scope')
            before[rel] = {'sha256': hashlib.sha256(data).hexdigest(), 'size': len(data)}
            held[rel] = stream
        if before['scripts/contract.py']['sha256'] != expected_helper_sha256:
            raise ValueError('installed helper differs from explicitly reviewed hash; not executed')
        w.scan(skill_root, before)
        evidence.mkdir(exist_ok=False)
        write_new(evidence / 'package-before.json', before)
        for name, data, exit_code, verdict, direction in scenarios():
            source = evidence / (name + '.input.json')
            write_new(source, data)
            args = [sys.executable, '-B', str(skill_root / 'scripts/contract.py'),
                    'compare', '--input', str(source)]
            completed = subprocess.run(args, cwd=skill_root, capture_output=True,
                                       text=True, timeout=10)
            output = json.loads(completed.stdout)
            actual = 'error' if 'error' in output else output.get('verdict')
            checks = {'exit_code': completed.returncode == exit_code,
                      'verdict': actual == verdict, 'no_stderr': not completed.stderr}
            if direction is not None:
                findings = output.get('breaking_changes', [])
                checks['expected_direction'] = bool(findings) and all(
                    f['path'] == direction or f['path'].endswith(direction) for f in findings)
            if verdict == 'manual-review-required':
                checks['manual_review_present'] = bool(output.get('manual_review'))
            if verdict == 'error':
                checks['specific_error'] = 'enum must be nonempty' in output.get('error', '')
            write_new(evidence / (name + '.output.json'), output)
            result = {'name': name, 'expected_exit': exit_code, 'actual_exit': completed.returncode,
                      'expected_verdict': verdict, 'actual_verdict': actual,
                      'checks': checks, 'passed': all(checks.values()),
                      'command': args, 'cwd': str(skill_root)}
            results.append(result)
            if not result['passed']:
                break
        w.scan(skill_root, before)
        for rel, stream in held.items():
            w.verified_read(stream, before[rel])
        # Old-valid request remains accepted; the new response breaks an old enum client.
        witness = {'old_valid_request': 'queued', 'new_response': 'active',
                   'old_request_remains_accepted': 'queued' in ['queued', 'active'],
                   'new_response_rejected_by_old_consumer': 'active' not in ['queued']}
        report = {'state': 'passed' if len(results) == 8 and all(r['passed'] for r in results) else 'failed',
                  'cases': results, 'passed': sum(r['passed'] for r in results), 'total': 8,
                  'producer_revisions': ['synthetic-producer-v1', 'synthetic-producer-v2'],
                  'consumer_revision': 'synthetic-consumer-v1', 'witness': witness,
                  'package_hashes': before, 'installed_files_unchanged': True,
                  'model_calls': 0, 'skill_helper_executed': True,
                  'scope': 'normalized synthetic contracts; no transport/auth/generation/runtime deployment claim'}
        write_new(evidence / 'invocation-report.json', report)
        return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--skill-root', required=True)
    parser.add_argument('--evidence', required=True)
    parser.add_argument('--expected-helper-sha256', required=True)
    args = parser.parse_args()
    report = run(args.skill_root, args.evidence, args.expected_helper_sha256)
    print(json.dumps({'state': report['state'], 'passed': report['passed'], 'total': report['total'],
                      'installed_files_unchanged': report['installed_files_unchanged'],
                      'cases': [{k: r[k] for k in ('name', 'actual_exit', 'actual_verdict', 'passed')}
                                for r in report['cases']]}))
    sys.exit(0 if report['state'] == 'passed' else 1)
