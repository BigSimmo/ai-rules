"""Offline fixture boundary: only native identity, store, clock and repository are fake."""
import json
import sys
import ward_provider_reads as g
from test_cloud_access import CloudAccessTests, NOW

request=json.load(sys.stdin)
fixture=CloudAccessTests()
fixture.setUp()
try:
    receipt=fixture.receipt
    if request.get('expired'):
        receipt['expiresAt']='2026-11-05T06:30:00Z'
    def native(session,cwd):
        if request.get('child'):
            raise ValueError('child native identity')
        fixture.native(session,cwd)
    result=g.decide(request['payload'],approvals=[receipt],native=native,
                    inspect=fixture.inspect,now=NOW,environment=request.get('environment',{}),platform='win32')
    print('true' if result else 'false')
finally:
    fixture.doCleanups()
