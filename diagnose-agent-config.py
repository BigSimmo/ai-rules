"""Read-only, secret-minimised Codex configuration inventory, not effective-model proof."""
import argparse
import json
import pathlib
import shutil
import subprocess
import tomllib


def inspect_config(path, profile=None):
    data = tomllib.loads(pathlib.Path(path).read_text(encoding='utf-8-sig'))
    base = {key: data.get(key) for key in (
        'model', 'model_reasoning_effort', 'approval_policy', 'sandbox_mode',
        'project_doc_max_bytes', 'service_tier')}
    profiles = data.get('profiles', {})
    sidecar = pathlib.Path(path).with_name(str(profile)+'.config.toml') if profile else None
    sidecar_values = tomllib.loads(sidecar.read_text(encoding='utf-8-sig')) if sidecar and sidecar.is_file() else None
    findings = []
    # The observed installed Desktop app-server uses separate profile files,
    # and rejects legacy inline tables for an explicitly selected profile.
    if profile and profile in profiles:
        findings.append({'id': 'legacy-profile-conflict', 'profile': profile})
    if profile and sidecar_values is None:
        findings.append({'id': 'profile-missing', 'profile': profile})
    selected = dict(base)
    if sidecar_values is not None:
        selected.update({key: value for key, value in sidecar_values.items() if key in base})
    connectors = []
    for name, item in data.get('mcp_servers', {}).items():
        command = item.get('command', '')
        url_command = isinstance(command, str) and command.startswith(('https://', 'http://'))
        if url_command:
            findings.append({'id': 'url-used-as-command', 'connector': name})
        connectors.append({'name': name, 'enabled': item.get('enabled', 'client-default'),
                           'transport': 'http' if 'url' in item else 'stdio',
                           'has_environment': bool(item.get('env')),
                           'declared_tools': sorted(item.get('enabled_tools', []))})
    return {
        'configuration_source': str(pathlib.Path(path).resolve()),
        'evidence': 'parsed user configuration only; host, project and launch overrides not inferred',
        'requested_base': base, 'requested_profile': profile,
        'legacy_profile_names': sorted(profiles),
        'profile_source': str(sidecar.resolve()) if sidecar_values is not None else None,
        'profile_layout_evidence': 'Standalone layout observed on installed Desktop app-server; other binaries require native validation',
        'selected_user_values': selected,
        'native_model_and_effort_observed': False,
        'project_trust_entries': len(data.get('projects', {})),
        'hook_trust_entries': len(data.get('hooks', {}).get('state', {})),
        'enabled_plugins': sorted(name for name, item in data.get('plugins', {}).items()
                                  if item.get('enabled') is True),
        'connectors': connectors, 'findings': findings,
    }


def binary_versions(paths, run=subprocess.run):
    rows = []
    for path in dict.fromkeys(str(path) for path in paths if path):
        try:
            result = run([path, '--version'], capture_output=True, text=True, timeout=10)
            # A version probe is deliberately not a launch/model/hook acceptance test.
            version = result.stdout.strip()
            safe = version if result.returncode == 0 and version.startswith('codex-cli ') and len(version) < 100 else None
            rows.append({'executable': path, 'version': safe, 'exit_code': result.returncode})
        except (OSError, subprocess.TimeoutExpired) as error:
            rows.append({'executable': path, 'version': None, 'failure': type(error).__name__})
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', type=pathlib.Path, default=pathlib.Path.home()/'.codex/config.toml')
    parser.add_argument('--profile')
    parser.add_argument('--probe-binary', action='append', default=[], metavar='EXACT_EXECUTABLE',
                        help='Optional metadata-only --version probe; no model session')
    args = parser.parse_args()
    try:
        result = inspect_config(args.config, args.profile)
        result['path_codex'] = shutil.which('codex')
        result['binary_probes'] = binary_versions(args.probe_binary)
        result['limits'] = ['No credentials, environment values, remote accounts or app databases read',
                            'A configured or trusted hook is not an enabled event receipt',
                            'Use the actual Desktop parent app-server path separately from PATH CLI',
                            'Existing chats may retain earlier rules, skills and MCP processes']
        print(json.dumps(result, indent=2))
        return 1 if result['findings'] else 0
    except (OSError, ValueError, tomllib.TOMLDecodeError) as error:
        print(json.dumps({'state': 'blocked', 'failure': type(error).__name__}))
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
