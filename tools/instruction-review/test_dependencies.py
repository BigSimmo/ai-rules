from pathlib import Path
import datetime, json, unittest, tempfile
import refresh, fleet
class Dependencies(unittest.TestCase):
    def test_import(self):
        with tempfile.TemporaryDirectory() as tmp:
            home=Path(tmp)
            core=home/'ai-rules/core.md'
            core.parent.mkdir()
            core.write_text('other')
            doc=home/'.claude/CLAUDE.md'
            doc.parent.mkdir()
            directive='@'+core.as_posix()
            doc.write_text('<!-- BEGIN:josh-rules-core (fixture) -->\n'+directive+'\n<!-- END:josh-rules-core -->\n')
            targets={'.claude/CLAUDE.md':{'josh-rules-core':(directive,[])},'.codex/AGENTS.md':{'josh-rules-core':('published',[])}}
            for body, expected in [('other','import differs'),('published','current')]:
                core.write_text(body)
                self.assertEqual(refresh.inspect(home,targets)[0]['.claude/CLAUDE.md']['josh-rules-core'],expected)

    def test_reference(self):
        sections={}
        rev='a'*40
        now=datetime.datetime.now(datetime.timezone.utc)
        for b in json.loads((fleet.CONFIG/'sync-contract.json').read_bytes())['blocks']:
            if b['target'].startswith('.gemini/'):
                sections.setdefault(b['target'],{})[b['name']]='current'
        for expected in ['installed','pending']:
            from unittest.mock import patch
            with patch.object(fleet,'SNAPSHOT',Path('missing-fixture.json')):
                r=fleet.inventory(rev,local_receipt=dict(revision=rev,checked_at=now.isoformat(),sections=sections))
            for n in ('Gemini CLI','Antigravity'):
                self.assertEqual(r[n]['status'],expected)
            sections.pop('.gemini/config/skills/collaboration-policy/SKILL.md',None)
