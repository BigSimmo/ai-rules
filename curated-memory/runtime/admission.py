"""Offline commissioning admission. Legacy receipts deliberately do not qualify."""
import hashlib
import json
from pathlib import Path
from guard import Budget, SCOPES

RUNTIME_FILES = ('admission.py', 'api_backend.py', 'credential_store.py',
                 'guard.py', 'server.py', 'secure_setup.py', 'memory_ops.py', 'lifecycle.py')


def runtime_identity(root):
    return {name: hashlib.sha256((Path(root) / name).read_bytes()).hexdigest()
            for name in RUNTIME_FILES}


def admit(policy, state, runtime, snapshot_loader):
    """Validate immutable proof first, then read key/version in one secure-store read.

    No reservation/network occurs here. The returned secret is retained in memory
    only for this operation. A copied policy is not an account verification.
    """
    Budget.validate_approval(policy)
    if (policy.get('commissioning_state') != 'commissioned_and_active'
            or policy.get('credential_account_verified') is not True
            or policy.get('namespaces') != sorted(SCOPES)
            or policy.get('cap_per_invocation_usd') != .05
            or (policy.get('day_cap_usd') != 2 and not Budget.provider_credit_limit_only(policy))):
        raise PermissionError('Commissioning policy inactive or incomplete')
    name = policy.get('credential_verification_receipt')
    if name != 'credential-verification-receipt.json':
        raise PermissionError('Commissioning receipt path is not canonical')
    path = Path(state) / name
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 32768:
        raise PermissionError('Commissioning receipt missing or invalid')
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != policy.get('credential_verification_receipt_sha256'):
        raise PermissionError('Commissioning receipt hash changed')
    receipt = json.loads(raw)
    account = policy.get('account_fingerprint')
    if (receipt.get('schema_version') != 2
            or receipt.get('state') != 'CLOSED; PASS'
            or receipt.get('host') != 'windows'
            or not isinstance(account, str) or not account.strip()
            or receipt.get('account_fingerprint') != account
            or receipt.get('credential_account_verified') is not True
            or receipt.get('namespaces') != sorted(SCOPES)
            or receipt.get('ledger_id') != policy['ledger_id']
            or receipt.get('month_cap_usd') != policy.get('month_cap_usd')
            or receipt.get('day_cap_usd') != policy.get('day_cap_usd')
            or receipt.get('approval_reference') != policy['approval_reference']
            or receipt.get('runtime_sha256') != runtime_identity(runtime)):
        raise PermissionError('Commissioning identity differs; fresh approved commissioning required')
    expected_version = receipt.get('credential_slot_version')
    if (not isinstance(expected_version, list) or len(expected_version) != 2
            or any(type(x) is not int or not 0 <= x <= 0xffffffff for x in expected_version)):
        raise PermissionError('Commissioned credential slot version invalid')
    snapshot = snapshot_loader()
    if not snapshot or tuple(expected_version) != snapshot[1] or not snapshot[0]:
        raise PermissionError('Credential slot changed; commissioning no longer valid')
    return snapshot[0]
