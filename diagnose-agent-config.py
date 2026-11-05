"""Read-only, secret-minimised Codex configuration inventory, not effective-model proof."""
import argparse
import json
import pathlib
import re
import shutil
import subprocess
import tomllib


SETTING_KEYS = ('model', 'model_reasoning_effort', 'approval_policy', 'sandbox_mode',
                'project_doc_max_bytes', 'service_tier')


def shape(value):
    # Fixed vocabulary only: never serialize configuration values or dynamic names.
    for kind, label in ((bool, 'boolean'), (str, 'string'), (int, 'integer'),
                        (float, 'float'), (list, 'array'), (dict, 'table')):
        if isinstance(value, kind):
            return label
    return 'other'


def table(data, key):
    value = data.get(key, {})
    if not isinstance(value, dict):
        raise ValueError('invalid configuration section shape')
    return value


def settings(data, source):
    return {key: {'present': key in data, 'type': shape(data[key]) if key in data else None,
                  'source': source if key in data else None} for key in SETTING_KEYS}


def inspect_config(path, profile=None):
    data = tomllib.loads(pathlib.Path(path).read_text(encoding='utf-8-sig'))
    profiles = table(data, 'profiles')
    for item in profiles.values():
        if not isinstance(item, dict):
            raise ValueError('invalid profile shape')
    sidecar = pathlib.Path(path).with_name(str(profile)+'.config.toml') if profile else None
    sidecar_values = tomllib.loads(sidecar.read_text(encoding='utf-8-sig')) if sidecar and sidecar.is_file() else None
    findings = []
    if profile and profile in profiles:
        findings.append({'id': 'legacy-profile-conflict'})
    if profile and sidecar_values is None:
        findings.append({'id': 'profile-missing'})
    base = settings(data, 'base')
    selected = dict(base)
    if sidecar_values is not None:
        selected.update({key: value for key, value in settings(sidecar_values, 'sidecar').items()
                         if value['present']})
    connectors = []
    for index, item in enumerate(table(data, 'mcp_servers').values()):
        if not isinstance(item, dict):
            raise ValueError('invalid connector shape')
        command = item.get('command', '')
        if isinstance(command, str) and command.startswith(('https://', 'http://')):
            findings.append({'id': 'url-used-as-command', 'connector_index': index})
        connectors.append({'index': index,
                           'enabled': {'present': 'enabled' in item, 'type': shape(item['enabled']) if 'enabled' in item else None},
                           'transport': 'http' if 'url' in item else 'stdio',
                           'environment': {'present': 'env' in item, 'type': shape(item['env']) if 'env' in item else None},
                           'declared_tools': {'present': 'enabled_tools' in item,
                                              'type': shape(item['enabled_tools']) if 'enabled_tools' in item else None,
                                              'count': len(item['enabled_tools']) if isinstance(item.get('enabled_tools'), list) else None}})
    plugins = table(data, 'plugins')
    if any(not isinstance(item, dict) for item in plugins.values()):
        raise ValueError('invalid plugin shape')
    return {
        'configuration_source': str(pathlib.Path(path).resolve()),
        'evidence': 'configuration presence and types only; host, project and launch overrides not inferred',
        'requested_base': base, 'profile_requested': bool(profile),
        'legacy_profile_count': len(profiles), 'profile_sidecar_loaded': sidecar_values is not None,
        'selected_user_settings': selected,
        'native_model_and_effort_observed': False,
        'project_trust_entries': len(table(data, 'projects')),
        'hook_trust_entries': len(table(table(data, 'hooks'), 'state')),
        'plugin_count': len(plugins),
        'enabled_plugin_count': sum(item.get('enabled') is True for item in plugins.values()),
        'connectors': connectors, 'findings': findings,
    }


def binary_versions(paths, run=subprocess.run):
    rows = []
    for path in dict.fromkeys(str(path) for path in paths if path):
        try:
            result = run([path, '--version'], capture_output=True, text=True, timeout=10)
            # A version probe is deliberately not a launch/model/hook acceptance test.
            version = result.stdout.strip()
            safe = version if result.returncode == 0 and re.fullmatch(r'codex-cli [0-9]{1,6}(?:\.[0-9]{1,6}){1,3}(?:-(?:alpha|beta|rc|dev)(?:\.[0-9]{1,6})?)?', version) else None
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
