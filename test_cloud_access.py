import copy
import unittest
from unittest.mock import patch
import ward_provider_reads as g
from test_ward_provider_reads import AdmissionTests, NOW

class CloudAccessTests(unittest.TestCase):
    def setUp(self):
        AdmissionTests.setUp(self)
        self.receipt.update(kind=g.CURRENT_KIND, actorSessionId=g.CURRENT_SESSION,
                            subjectSessionId=g.CURRENT_SESSION, allowedCommands=sorted(g.CURRENT_COMMANDS),
                            allowedMcpOperations=['railway.whoami','railway.list_projects'])
        self.payload['session_id']=g.CURRENT_SESSION
        self.payload['tool_input']['cmd']='railway --version'
        original=g.canonical
        self.canonical_patch=patch.object(g, 'canonical', side_effect=lambda v: original(self.cwd if v == 'D:/Repos/Ward-Flow' else v))
        self.canonical_patch.start(); self.addCleanup(self.canonical_patch.stop)
    inspect = AdmissionTests.inspect
    allowed = AdmissionTests.allowed

    def native(self, session, cwd):
        if session != g.CURRENT_SESSION or g.canonical(cwd)!=g.canonical(self.cwd):
            raise ValueError('wrong native primary')
    def test_current_exact_commands(self):
        for command in g.CURRENT_COMMANDS:
            self.payload['tool_input']['cmd']=command
            self.assertTrue(self.allowed(),command)
            for suffix in ['; echo x',' && echo x',' --extra','\n']:
                self.payload['tool_input']['cmd']=command+suffix
                self.assertFalse(self.allowed(),command+suffix)
    def test_current_scope_refusals(self):
        for command in ['railway up','railway variables','gh api --method POST repos/BigSimmo/Ward-Flow','git push','railway login --token secret']:
            self.payload['tool_input']['cmd']=command
            self.assertFalse(self.allowed())
        self.payload['tool_input']['cmd']='railway --version'
        for field,value in [('expiresAt','2026-11-05T06:30:00Z'),('subjectSessionId','child-session'),('actorSessionId','other-session')]:
            receipt=copy.deepcopy(self.receipt); receipt[field]=value
            self.assertFalse(self.allowed(receipt=receipt))
        self.assertFalse(g.decide(self.payload, approvals=[self.receipt], native=lambda *args: (_ for _ in ()).throw(ValueError('child')), inspect=self.inspect, now=NOW, environment={}))
    def test_current_mcp(self):
        payload=dict(session_id=g.CURRENT_SESSION,cwd=self.cwd,tool_name='mcp__railway__whoami',tool_input={'link_id':g.CURRENT_LINK})
        self.assertTrue(self.allowed(payload))
        payload['tool_name']='mcp__railway__list_projects'; self.assertTrue(self.allowed(payload))
        for op in ['deploy','variables','create_project','list_deployments']:
            payload['tool_name']='mcp__railway__'+op; self.assertFalse(self.allowed(payload))
        payload['tool_name']='mcp__railway__whoami'; payload['tool_input']['link_id']='other'; self.assertFalse(self.allowed(payload))

    def test_observed_mcp_and_extra_arguments(self):
        for operation in ['whoami', 'list_projects']:
            payload=dict(session_id=g.CURRENT_SESSION,cwd=self.cwd,tool_name='mcp__codex_apps__railway__'+operation,tool_input={'link_id':g.CURRENT_LINK})
            self.assertTrue(self.allowed(payload))
            receipt=copy.deepcopy(self.receipt); receipt['allowedMcpOperations']=[]
            self.assertFalse(self.allowed(payload,receipt))
            receipt['allowedMcpOperations']=['railway.'+operation]
            self.assertTrue(self.allowed(payload,receipt))
            receipt['allowedMcpOperations']=['railway.deploy']
            self.assertFalse(self.allowed(payload,receipt))
            payload['tool_input']['extra']=True
            self.assertFalse(self.allowed(payload))

    def test_current_envelopes_and_selectors(self):
        self.assertTrue(self.allowed())
        payload=copy.deepcopy(self.payload)
        payload.update(tool_name='Bash',hook_event_name='PreToolUse',turn_id='11111111-1111-1111-1111-111111111111')
        payload['tool_input']={'command':'railway --version'}
        self.assertTrue(self.allowed(payload,platform='win32'))
        for environment in [{'GH_REPO':'other/repo'},{'GIT_DIR':'other'}]:
            self.assertFalse(self.allowed(environment=environment))
            self.assertFalse(self.allowed(payload,environment=environment,platform='win32'))
        for change in [{'session_id':'other'},{'session_id':'child-session'},{'thread_id':'other'}]:
            altered=copy.deepcopy(payload); altered.update(change)
            self.assertFalse(self.allowed(altered,platform='win32'))

if __name__=='__main__': unittest.main()
