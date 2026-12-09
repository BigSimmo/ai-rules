import importlib.util
import json
import pathlib
import tempfile
from unittest.mock import patch
spec=importlib.util.spec_from_file_location('isolated_hook',pathlib.Path(__file__).resolve().parent / 'hooks-src/supermemory_hook.py')
h=importlib.util.module_from_spec(spec)
spec.loader.exec_module(h)

def user(text): return {'type':'user','prompt_index':1,'content':text}
def assistant(text): return {'type':'assistant','content':text}
private=user('Do not save this: synthetic marker SILVERKITE.')
ordinary=user('A public preference for compact status updates.')
def run(cases):
    with tempfile.TemporaryDirectory() as tmp:
        state=pathlib.Path(tmp); transcript=state/'fixture.jsonl'; saved=[]
        def mock_post(key, route, doc, **kw):
            saved.append(doc['content'])
            return {'id':'synthetic','status':'done'},200,None
        with patch.multiple(h,_state_dir_for=lambda _:state,temporary=lambda *a:False,log_event=lambda *a,**kw:None,load_api_key=lambda *a:'fixture',api_post_with_status=mock_post, resolve_scope=lambda *a,**kw:('fixture','synthetic','synthetic')):
            for records, fallback, expected, forbidden in cases:
                transcript.write_text(''.join(json.dumps(x)+'\n' for x in records))
                h._handle_stop_grok({'session_id':'fixture','transcript_path':str(transcript),'lastAssistantMessage':fallback})
                combined='\n'.join(saved)
                assert all(t in combined for t in expected), combined
                assert not any(t in combined for t in forbidden), combined

secret=assistant('Remember the synthetic name SILVERKITE.')
public_reply=assistant('Public summary: compact updates.')
run([([private,secret],'SILVERKITE',[],['SILVERKITE']),
     ([private,secret,ordinary,public_reply],'Public summary: compact updates.',['Public summary: compact updates.'],['SILVERKITE'])])
run([([private],'',[],['SILVERKITE']),([private,secret],'SILVERKITE',[],['SILVERKITE'])])
run([([ordinary,public_reply,private,secret],'SILVERKITE',['Public summary'],['SILVERKITE'])])
with tempfile.TemporaryDirectory() as tmp:
    state=pathlib.Path(tmp); saved=[]
    with patch.multiple(h,_state_dir_for=lambda _:state,temporary=lambda *a:False,log_event=lambda *a,**kw:None,load_api_key=lambda *a:None,api_post_with_status=lambda *a,**kw:saved.append(a),_find_transcript_path=lambda *a:None):
        h.handle_user_prompt({'session_id':'fixture','prompt':'Do not save this: synthetic marker SILVERKITE.'})
        assert h.slot_path_for('fixture','excluded_user_turn',state).is_file()
        h._handle_stop_grok({'session_id':'fixture','lastAssistantMessage':'SILVERKITE'})
        assert not saved
        h.handle_user_prompt({'session_id':'fixture','prompt':'A completely public preference for compact status updates.'})
        assert not h.slot_path_for('fixture','excluded_user_turn',state).is_file()
run([([ordinary,public_reply,user('Patient UMRN: 1234567. Do not save this.')],'',[],['Public summary','1234567'])])
run([([ordinary,public_reply,private],'Patient UMRN: 1234567.',[],['Public summary','1234567'])])
run([([ordinary,public_reply,user('<private> Restricted synthetic phrase')],'',[],['Public summary','Restricted synthetic phrase'])])
print('PASS: per-turn exclusion, fallback, and unchanged batch privacy stops')
