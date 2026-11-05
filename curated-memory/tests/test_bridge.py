import pathlib,sys,tempfile,types,unittest
from unittest.mock import patch
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]/'runtime'))

import memory_ops as m
class Bridge(unittest.TestCase):
 def setUp(self):
  self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
  self.state=patch.object(m,'STATE',pathlib.Path(self.temp.name));self.state.start();self.addCleanup(self.state.stop)
  import lifecycle
  self.primary=patch.object(lifecycle,'codex_primary_identity',return_value={'primary':True});self.primary.start();self.addCleanup(self.primary.stop)
  self.admit=patch.object(lifecycle,'admit_namespace');self.admit.start();self.addCleanup(self.admit.stop)
  self.payload={'hook_event_name':'PreToolUse','tool_name':'mcp__curated-save-only__recall_context','session_id':'native','cwd':'root','turn_id':'turn','tool_use_id':'call','tool_input':{'namespace':'wardflow_design','query':'Preferences'}}
 def mint(self):return m.mint_native_recall(self.payload,now=100)
 def test_once(self):
  args=self.mint();clean,context=m.consume_native_recall(args,now=101)
  self.assertEqual(clean,self.payload['tool_input']);self.assertEqual(context['session_id'],'native')
  with self.assertRaises(PermissionError):m.consume_native_recall(args,now=101)
 def test_changed_query(self):
  args=self.mint();args['query']='changed'
  with self.assertRaises(PermissionError):m.consume_native_recall(args,now=101)
 def test_expired(self):
  with self.assertRaises(PermissionError):m.consume_native_recall(self.mint(),now=131)
 def test_model_ticket_discarded(self):
  self.payload['tool_input'][m.TICKET_FIELD]='fake';self.assertNotEqual(self.mint()[m.TICKET_FIELD],'fake')
 def test_child_rejected(self):
  import lifecycle
  with patch.object(lifecycle,'codex_primary_identity',side_effect=ValueError('child')):
   with self.assertRaises(ValueError):self.mint()
 def test_namespace_admission_required(self):
  import lifecycle
  with patch.object(lifecycle,'admit_namespace',side_effect=ValueError('scope')):
   with self.assertRaises(ValueError):self.mint()
 def test_missing_ticket_no_provider(self):
  with patch.object(m,'context') as provider:
   with self.assertRaises(PermissionError):m.dispatch('recall_context',self.payload['tool_input'])
   provider.assert_not_called()
 def test_changed_namespace(self):
  args=self.mint();args['namespace']='codex_continuity'
  with self.assertRaises(PermissionError):m.consume_native_recall(args,now=101)
 def test_changed_scope_at_consume(self):
  args=self.mint()
  import lifecycle
  with patch.object(lifecycle,'admit_namespace',side_effect=ValueError('revoked')):
   with self.assertRaises(ValueError):m.consume_native_recall(args,now=101)
 def test_concurrent_consume(self):
  from concurrent.futures import ThreadPoolExecutor
  args=self.mint()
  def consume(_):
   try:m.consume_native_recall(args,now=101);return True
   except PermissionError:return False
  with ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(consume,range(2)))
  self.assertEqual(sum(results),1)
 def test_preferences_without_ticket(self):
  with patch.object(m,'context',return_value={'state':'mocked'}) as provider:
   m.dispatch('recall_context',{'namespace':'josh_preferences','query':'Preferences'})
   provider.assert_called_once()
 def test_wrong_route(self):
  self.payload['tool_name']='mcp__other__recall_context'
  with self.assertRaises(PermissionError):self.mint()
 def test_directory_symlink(self):
  import os
  target=m.STATE/'target';target.mkdir()
  try:os.symlink(target,m.STATE/'native-call-tickets',target_is_directory=True)
  except OSError as exc:self.skipTest(str(exc))
  with self.assertRaises(PermissionError):self.mint()
 def test_duplicate_json(self):
  with self.assertRaises(ValueError):m._ticket_json('{"issued":1,"issued":2}')
 def test_bad_ticket_bytes(self):
  args=self.mint();path=m._ticket_directory()/(args[m.TICKET_FIELD]+'.json');path.write_bytes(b'\xff')
  with self.assertRaises(UnicodeDecodeError):m.consume_native_recall(args,now=101)
 def test_cleanup_only_own_expired(self):
  args=self.mint();other=m._ticket_directory()/'unrelated.json';other.write_text('preserve')
  m.mint_native_recall(self.payload,now=131)
  self.assertFalse((m._ticket_directory()/(args[m.TICKET_FIELD]+'.json')).exists());self.assertTrue(other.exists())
 def test_overflow(self):
  directory=m._ticket_directory();directory.mkdir()
  for n in range(257):(directory/str(n)).touch()
  with self.assertRaises(PermissionError):self.mint()
 def test_hardlink(self):
  import os
  args=self.mint();path=m._ticket_directory()/(args[m.TICKET_FIELD]+'.json')
  os.link(path,m._ticket_directory()/'copy')
  with self.assertRaises(PermissionError):m.consume_native_recall(args,now=101)
 def status_mint(self):
  self.payload['tool_name']='mcp__curated_save_only__memory_status';self.payload['tool_input']={}
  import lifecycle
  with patch.object(lifecycle,'repository_identity',return_value={'state':'mapped_project'}),patch.object(lifecycle,'resolve_scope_record',side_effect=ValueError()),patch.object(lifecycle,'project_scope',return_value='wardflow_design'):
   return self.mint()
 def test_status_no_provider(self):
  args=self.status_mint()
  with patch.object(m,'context') as provider,patch.object(m,'status',return_value={'state':'local_metadata'}),patch.object(m.time,'time',return_value=101):
   result=m.dispatch('memory_status',args)['structuredContent']
   self.assertEqual(result['verified_native_scope'],{'namespace':'wardflow_design','client':'codex','primary':True});provider.assert_not_called()
 def test_status_ticket_cannot_recall(self):
  args=self.status_mint();args.update(namespace='wardflow_design',query='native scope status')
  with self.assertRaises(PermissionError):m.consume_native_recall(args,now=101)
 def test_recall_ticket_cannot_status(self):
  args=self.mint();args={m.TICKET_FIELD:args[m.TICKET_FIELD]}
  with self.assertRaises(PermissionError):m.consume_native_recall(args,now=101,expected_tool='mcp__curated_save_only__memory_status')
 def test_child_plain_status(self):
  import lifecycle
  self.payload['tool_name']='mcp__curated_save_only__memory_status';self.payload['tool_input']={}
  with patch.object(lifecycle,'repository_identity',side_effect=ValueError('child')):
   self.assertEqual(m.native_hook_arguments(self.payload),{})
 def test_preferences_hook_no_primary(self):
  import lifecycle
  self.payload['tool_input']={'namespace':'josh_preferences','query':'Preferences',m.TICKET_FIELD:'forged'}
  with patch.object(lifecycle,'codex_primary_identity',side_effect=AssertionError('must not check')):
   self.assertEqual(m.native_hook_arguments(self.payload),{'namespace':'josh_preferences','query':'Preferences'})
 def test_native_child_shares_root_session(self):
  self.payload.update(agent_id='different-native-child',agent_type='default')
  with self.assertRaises(PermissionError):self.mint()
 def test_agent_field_null_rejected(self):
  self.payload['agent_id']=None
  with self.assertRaises(PermissionError):self.mint()
 def test_native_child_status_fallback(self):
  self.payload.update(agent_id='different-native-child',agent_type='default',tool_name='mcp__curated_save_only__memory_status',tool_input={})
  self.assertEqual(m.native_hook_arguments(self.payload),{})
 def test_ticket_agent_binding_required(self):
  import json
  args=self.mint();path=m._ticket_directory()/(args[m.TICKET_FIELD]+'.json');record=json.loads(path.read_text());record['agent_identity']='child';path.write_text(json.dumps(record))
  with self.assertRaises(PermissionError):m.consume_native_recall(args,now=101)
 def test_schema(self):self.assertIn(m.TICKET_FIELD,m.tools()[0]['inputSchema']['properties'])
if __name__=='__main__':unittest.main()
