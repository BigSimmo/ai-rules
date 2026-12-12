# Josh, 12 Dec 2026: Python hook checks for the autonomy loosenings. Run: python3 test-autonomy-loosening.py
import importlib.util, json, os, pathlib, tempfile

here = pathlib.Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location('smh', here / 'hooks-src' / 'supermemory_hook.py')
h = importlib.util.module_from_spec(spec)
spec.loader.exec_module(h)
tmp = tempfile.mkdtemp()
q = os.path.join(tmp, 'run', 'needs-josh.jsonl')
os.environ['SHARED_GUARD_NEEDS_JOSH_PATH'] = q
os.environ.pop('PAPERCLIP_GCP_INSTANCES', None)
n = 0
def ok(c, m):
    global n
    if not c:
        raise AssertionError(m)
    n += 1

os.environ['HERMES_HEADLESS_NO_ASK'] = '1'
res, code = h._finalize_pre_tool_decision({'decision': 'ask', 'reason': 'x'}, tool='mcp__x__y')
ok(res['decision'] == 'deny' and code == 2 and res['reason'].endswith(h._PARK_FOR_JOSH), 'headless ask parks')
line = json.loads(open(q).read().strip().splitlines()[-1])
ok(line['tool'] == 'mcp__x__y' and len(line['reason']) <= 300, 'queue line')
os.environ['HERMES_HEADLESS_NO_ASK'] = '0'
vm = lambda a: h._is_paperclip_vm_op({'args': a})
ok(vm(['compute', 'instances', 'reset', 'paperclip-vm']), 'reset allowed')
ok(h._is_paperclip_vm_op({'command': 'gcloud compute ssh paperclip-vm --zone=z --tunnel-through-iap --command="sudo systemctl restart paperclip"'}), 'ssh allowed')
for _c in ["sudo journalctl -u paperclip -n 200 --no-pager", "docker compose logs --tail 100", "uptime"]:
    ok(h._is_paperclip_vm_op({'command': 'gcloud compute ssh paperclip-vm --zone=z --command="%s"' % _c}), 'ssh ' + _c)
for _c in ["cat /etc/shadow", "bash -c id", "sudo systemctl restart paperclip; rm -rf /", "docker exec db psql"]:
    ok(not h._is_paperclip_vm_op({'command': 'gcloud compute ssh paperclip-vm --zone=z --command="%s"' % _c}), 'ssh denied ' + _c)
ok(vm(['logging', 'read', 'x', '--limit', '5']), 'logging read')
ok(not vm(['compute', 'instances', 'reset', 'prod-db']), 'other instance')
ok(not vm(['compute', 'instances', 'delete', 'paperclip-vm']), 'delete')
ok(not vm(['iam', 'roles', 'list']), 'iam')
ok(not vm(['compute', 'instances', 'reset', 'paperclip-vm', '--impersonate-service-account=a']), 'impersonate')
ok(not h._is_paperclip_vm_op({'command': 'gcloud compute instances reset paperclip-vm; id'}), 'metachar')
os.environ['PAPERCLIP_GCP_INSTANCES'] = 'pc-1'
ok(vm(['compute', 'instances', 'reset', 'pc-1']) and not vm(['compute', 'instances', 'reset', 'paperclip-vm']), 'env list')
for f in ['hooks-src/a.py', 'hooks-samples/a', 'x/some-guard.py', 'mail-guard.mjs', 'guard-tripwire.ps1', 'hard-lines.md', 'sensitive-patterns.json', 'permissions-matrix.json', '.github/CODEOWNERS', '.github/workflows/a.yml', 'supabase/migrations/1.sql', 'shared-guard-adapter.mjs', 'run-ward-shell-hook.mjs', 'ward-host-hooks.mjs', 'hardstops.mjs', 'plugins/hermes/prod-switch/__init__.py', 'scripts/prod.mjs', 'scripts/estop.mjs']:
    ok(h._is_github_option_1a_gated_path(f), f)
ok(not h._is_github_option_1a_gated_path('global-rules.md'), 'plain doc not gated')
print(f'PASS autonomy-loosening python ({n} checks)')
