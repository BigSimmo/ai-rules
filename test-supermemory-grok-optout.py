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
        with patch.multiple(h,_state_dir_for=lambda _:state,temporary=lambda *a,**kw:False,log_event=lambda *a,**kw:None,load_api_key=lambda *a:'fixture',api_post_with_status=mock_post, resolve_scope=lambda *a,**kw:('fixture','synthetic','synthetic')):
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
    with patch.multiple(h,_state_dir_for=lambda _:state,temporary=lambda *a,**kw:False,log_event=lambda *a,**kw:None,load_api_key=lambda *a:None,api_post_with_status=lambda *a,**kw:saved.append(a),_find_transcript_path=lambda *a:None):
        h.handle_user_prompt({'session_id':'fixture','prompt':'Do not save this: synthetic marker SILVERKITE.'})
        assert h.slot_path_for('fixture','excluded_user_turn',state).is_file()
        h._handle_stop_grok({'session_id':'fixture','lastAssistantMessage':'SILVERKITE'})
        assert not saved
        h.handle_user_prompt({'session_id':'fixture','prompt':'A completely public preference for compact status updates.'})
        assert h.slot_path_for('fixture','excluded_user_turn',state).is_file()
        assert h.slot_path_for('fixture','eligible_after_optout',state).is_file()
run([([ordinary,public_reply,user('Patient: Jane Citizen UMRN: 1234567. Do not save this.')],'',[],['Public summary','1234567'])])
# Josh, 1 Jan 2027: hide, don't block. A patient number no longer stops the save; the opted-out turn and its reply stay out.
run([([ordinary,public_reply,private],'Patient: Jane Citizen UMRN: 1234567.',['Public summary'],['SILVERKITE','Jane Citizen','1234567'])])
# Josh, 24 Dec 2026: a <private> tag skips only its own turn; the earlier ordinary turn is still saved.
run([([ordinary,public_reply,user('<private> Restricted synthetic phrase')],'',['Public summary'],['Restricted synthetic phrase'])])
def run_ordered_hooks(case):
    with tempfile.TemporaryDirectory() as tmp:
        state=pathlib.Path(tmp); transcript=state/'fixture.jsonl'; saved=[]
        during_save=[]
        def mock_post(key, route, doc, **kwargs):
            saved.append(doc['content'])
            if during_save:
                during_save.pop()()
            return {'id':'synthetic','status':'done'},200,None
        def write(records):
            transcript.write_text(''.join(json.dumps(entry)+'\n' for entry in records))
        def prompt(entry):
            h.handle_user_prompt({'session_id':'fixture','prompt':entry['content']})
        def stop(fallback=''):
            h._handle_stop_grok({'session_id':'fixture','lastAssistantMessage':fallback})
        with patch.multiple(
            h,_state_dir_for=lambda _:state,temporary=lambda *a,**kw:False,
            log_event=lambda *a,**kw:None,load_api_key=lambda *a:'fixture',
            api_post_with_status=mock_post,resolve_scope=lambda *a,**kw:('fixture','synthetic','synthetic'),
            _search_all_spaces=lambda *a,**kw:([],{}),
            _find_transcript_path=lambda *a:transcript if transcript.exists() else None,
        ):
            if case in {'missing_transcript','stale_transcript'}:
                prompt(private)
                write([private])
                stop(secret['content'])
                assert h.load_state('fixture',state,client='grok')['lastGrokExplicitOptOut']
                if case=='missing_transcript':
                    transcript.unlink()
                prompt(ordinary)
                stop(public_reply['content'])
                assert any(ordinary['content'] in doc for doc in saved)
                assert not any(public_reply['content'] in doc for doc in saved)
                write([private,ordinary,public_reply])
                stop()
                assert any(public_reply['content'] in doc for doc in saved)
            elif case=='late_fallback_without_transcript':
                prompt(private)
                prompt(ordinary)
                stop(secret['content'])
                assert any(ordinary['content'] in doc for doc in saved)
                assert not any(public_reply['content'] in doc for doc in saved)
                write([ordinary,public_reply])
                stop()
                assert any(public_reply['content'] in doc for doc in saved)
                stop(secret['content'])
            elif case=='transcript_only_optout_then_missing_transcript':
                write([private,secret,ordinary,public_reply])
                stop()
                assert any(public_reply['content'] in doc for doc in saved)
                assert not h.slot_path_for('fixture','excluded_user_turn',state).is_file()
                transcript.unlink()
                subsequent=user('Another public preference for compact plain text.')
                prompt(subsequent)
                stop(secret['content'])
                assert any(subsequent['content'] in doc for doc in saved)
            elif case=='ordinary_fallback_without_optout':
                prompt(ordinary)
                stop(public_reply['content'])
                assert any(ordinary['content'] in doc and public_reply['content'] in doc for doc in saved)
            elif case in {'partial_before_next_prompt','partial_after_next_prompt'}:
                old=user('An earlier public preference for concise notes.')
                old_reply=assistant('Earlier public reply about concise notes.')
                write([old,old_reply]);stop()
                saved.clear()
                prompt(private)
                if case=='partial_after_next_prompt':
                    prompt(ordinary)
                write([old,old_reply,secret]);stop(secret['content'])
                if case=='partial_before_next_prompt':
                    assert not saved
                    prompt(ordinary)
                write([old,old_reply,secret,ordinary,public_reply])
                stop(public_reply['content'])
                assert any(public_reply['content'] in doc for doc in saved)
                marker=h.pop_slot('fixture','excluded_user_turn',state,consume=False)
                assert marker and h.load_state('fixture',state,client='grok')['lastGrokAttributedExclusion']==marker
            elif case=='new_optout_during_accepted_write':
                prompt(private)
                exclusion=h.pop_slot('fixture','excluded_user_turn',state,consume=False)
                prompt(ordinary)
                write([ordinary,public_reply])
                during_save.append(lambda:prompt(private))
                stop(public_reply['content'])
                marker=h.pop_slot('fixture','excluded_user_turn',state,consume=False)
                assert marker and marker!=exclusion
                assert h.load_state('fixture',state,client='grok')['lastGrokAttributedExclusion']==exclusion
                write([ordinary,public_reply,secret])
                stop(secret['content'])
                assert len(saved)==1, saved
            else:
                raise AssertionError(case)
            assert not any('SILVERKITE' in doc for doc in saved), saved

for case in (
    'missing_transcript', 'stale_transcript',
    'late_fallback_without_transcript', 'ordinary_fallback_without_optout',
    'transcript_only_optout_then_missing_transcript',
    'partial_before_next_prompt', 'partial_after_next_prompt',
    'new_optout_during_accepted_write',
):
    run_ordered_hooks(case)
print('PASS: per-turn exclusion, delayed transcript recovery and unchanged batch privacy stops')
