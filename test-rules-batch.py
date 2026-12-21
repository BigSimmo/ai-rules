"""rules-batch.py in temporary folders with a fake Hermes store; nothing is sent, pushed or merged."""
import importlib.util, json, os, shutil, sqlite3, subprocess, sys, tempfile, time, unittest
from unittest.mock import patch
from pathlib import Path

HERE = Path(__file__).resolve().parent
NL = chr(10)


def proposal(folder, name, removed, added, detected='23 Nov 2026 23:00', summary=''):
    diff = NL.join(['--- a', '+++ b', '@@'] + ['-' + l for l in removed] + ['+' + l for l in added])
    lines = ['# Rules proposal from .codex/AGENTS.md', '', f'- Detected: {detected} (PC clock)',
             '- Block: josh-rules-core (source `core.md`)', f'- Edit id: {name}']
    if summary:
        lines.append(f'- Summary: {summary}')
    (folder / f'{name}.md').write_text(NL.join(lines + ['', '```diff', diff, '```', '']), encoding='utf-8')


class Batch(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.props = self.tmp / 'proposals'; self.props.mkdir()
        self.db = self.tmp / 'state.db'
        con = sqlite3.connect(self.db)
        con.execute('create table sessions (id text, source text, user_id text)')
        con.execute('create table messages (id integer primary key, session_id text, role text, content text, timestamp real, '
                    'platform_message_id text, display_kind text, _compressed_summary integer not null default 0)')
        con.execute("insert into sessions values ('s1', 'telegram', '1234567890')")
        con.commit(); con.close()
        os.environ.update(RULES_BATCH_PROPOSALS=str(self.props), HERMES_STATE_DB=str(self.db),
                          RULES_BATCH_NEEDS=str(self.tmp / 'needs.md'))
        spec = importlib.util.spec_from_file_location('rb', HERE / 'rules-batch.py')
        self.rb = importlib.util.module_from_spec(spec); spec.loader.exec_module(self.rb)
        self.real_open_prs, self.rb.open_batch_prs = self.rb.open_batch_prs, lambda: []
        self.rb.send = lambda text, dry: text

    def reply(self, text, offset=60, typed=True, kind=None, summary=0):
        con = sqlite3.connect(self.db)
        con.execute('insert into messages (session_id, role, content, timestamp, platform_message_id, display_kind, _compressed_summary) '
                    'values (?, ?, ?, ?, ?, ?, ?)', ('s1', 'user', text, time.time() + offset, '42' if typed else None, kind, summary))
        con.commit(); con.close()

    def test_build_numbers_dedupes_and_sets_aside(self):
        proposal(self.props, 'a', ['Old rule.'], ['New rule.'], summary='Make the rule new')
        proposal(self.props, 'b', ['Old rule.'], ['New rule.'])                  # same change from another agent
        proposal(self.props, 'c', ['Keep it short.'], ['Keep it short!'])        # wording only
        proposal(self.props, 'd', ['Ancient.'], ['Older.'], detected='01 Oct 2026 10:00')  # over 4 weeks
        msg = self.rb.build()
        self.assertIn('1. ', msg); self.assertNotIn('2. ', msg)
        self.assertIn('Make the rule new', msg)
        self.assertTrue((self.props / 'monthly' / 'c.md').exists())
        self.assertTrue((self.props / 'expired' / 'd.md').exists())
        self.assertIn('[rules-batch]', (self.tmp / 'needs.md').read_text(encoding='utf-8'))

    def test_only_josh_exact_reply_decides_and_unanswered_rolls_over(self):
        proposal(self.props, 'a', ['One.'], ['Uno.']); proposal(self.props, 'b', ['Two.'], ['Dos.'])
        self.rb.build()
        self.assertIn('no reply', self.rb.collect())
        self.reply('sounds good')                         # not an approval
        self.reply('approve 1')
        self.assertIn('1/2 decided', self.rb.collect())
        b = self.rb.current()
        self.assertEqual(b['items'][0]['decision'], 'approved'); self.assertEqual(b['items'][0]['josh_words'], 'approve 1')
        self.assertIsNone(b['items'][1]['decision'])
        self.assertEqual(b['status'], 'sent')             # still waiting for item 2
        msg = self.rb.build()                             # next week: the same batch rolls over
        self.assertIn('waiting 1 week', msg)

    def test_a_reply_before_the_batch_was_sent_does_not_count(self):
        proposal(self.props, 'a', ['One.'], ['Uno.'])
        self.reply('approve all', offset=-3600)
        self.rb.build()
        self.assertIn('no reply', self.rb.collect())

    def relay(self, words, offset=60, batch_id=None, chat='Claude app thread'):
        import datetime as dt
        f = self.tmp / 'relay.json'
        at = (dt.datetime.now() + dt.timedelta(seconds=offset)).isoformat(timespec='seconds')
        f.write_text(json.dumps(dict(batch_id=batch_id or self.rb.current()['id'], words=words, at=at, chat=chat)), encoding='utf-8')
        return str(f)

    def test_claude_app_relay_decides_without_telegram_and_pr_is_josh_merge(self):
        proposal(self.props, 'a', ['One.'], ['Uno.']); proposal(self.props, 'b', ['Two.'], ['Dos.'])
        self.assertIn('no Telegram needed', self.rb.build())
        self.assertIn('2/2 decided', self.rb.collect(self.relay('approve all')))
        item = self.rb.current()['items'][0]
        self.assertTrue(item['josh_via'].startswith('Claude app'))
        body = self.rb.apply(dry=True)
        self.assertIn('Josh merges this PR himself', body)

    def test_relay_before_send_wrong_batch_or_bad_words_never_counts(self):
        proposal(self.props, 'a', ['One.'], ['Uno.']); self.rb.build()
        self.assertIn('no reply', self.rb.collect(self.relay('approve all', offset=-3600)))
        self.assertIn('no reply', self.rb.collect(self.relay('yes please')))
        with self.assertRaises(SystemExit):
            self.rb.collect(self.relay('approve all', batch_id='19990101'))
        self.assertFalse(self.rb.current()['items'][0].get('decision'))

    def test_two_telegram_users_refuses(self):
        con = sqlite3.connect(self.db); con.execute("insert into sessions values ('s2', 'telegram', '999')"); con.commit(); con.close()
        proposal(self.props, 'a', ['One.'], ['Uno.']); self.rb.build()
        with self.assertRaises(SystemExit):
            self.rb.collect()

    def test_apply_dry_run_quotes_josh_and_places_the_hunk(self):
        root = self.tmp / 'root'; root.mkdir()
        (root / 'global-rules.md').write_text('Intro.' + NL + 'One.' + NL, encoding='utf-8')
        self.rb.ROOT = root
        proposal(self.props, 'a', ['One.'], ['Uno.'])
        self.rb.build(); self.reply('approve all'); self.rb.collect()
        body = self.rb.apply(dry=True)
        self.assertIn("Josh approved: 'approve all'", body)
        self.assertIn('(applied)', body)

    def test_hermes_notifications_steering_and_summaries_never_count(self):
        proposal(self.props, 'a', ['One.'], ['Uno.'])
        self.rb.build()
        self.reply('approve all', typed=False)                       # no Telegram message id
        self.reply('approve all', kind='internal_notification')
        self.reply('approve all', summary=1)
        self.assertIn('no reply', self.rb.collect())

    def test_a_number_not_in_the_batch_sets_the_whole_reply_aside(self):
        proposal(self.props, 'a', ['One.'], ['Uno.']); proposal(self.props, 'b', ['Two.'], ['Dos.'])
        self.rb.build(); self.reply('approve 1,12')
        out = self.rb.collect()
        self.assertIn('set aside', out)
        self.assertTrue(all(i['decision'] is None for i in self.rb.current()['items']))

    def test_reject_all_and_dan_is_not_a_reply(self):
        proposal(self.props, 'a', ['One.'], ['Uno.'])
        self.rb.build(); self.reply('approve dan')
        self.assertIn('no reply', self.rb.collect())
        self.reply('reject all')
        self.rb.collect()
        self.assertEqual(self.rb.current()['items'][0]['decision'], 'rejected')

    def test_a_reply_given_before_the_rollover_is_kept(self):
        proposal(self.props, 'a', ['One.'], ['Uno.']); proposal(self.props, 'b', ['Two.'], ['Dos.'])
        self.rb.build(); self.reply('approve 1', offset=5)
        self.rb.build()                                              # next week, collect not run in between
        b = self.rb.current()
        self.assertEqual(b['items'][0]['decision'], 'approved')

    def test_reordered_words_are_a_meaning_change_not_wording(self):
        proposal(self.props, 'a', ['agents may merge; Josh must not'], ['Josh may merge; agents must not'])
        self.assertIn('1. ', self.rb.build())
        self.assertFalse((self.props / 'monthly').exists())

    def test_apply_never_writes_an_unknown_source(self):
        root = self.tmp / 'root'; root.mkdir(); (root / 'global-rules.md').write_text('One.' + NL, encoding='utf-8')
        (self.tmp / 'evil.txt').write_text('One.' + NL, encoding='utf-8')
        self.rb.ROOT = root
        text = (self.props / 'x.md')
        proposal(self.props, 'x', ['One.'], ['Uno.'])
        text.write_text(text.read_text(encoding='utf-8').replace('source `core.md`', 'source `../evil.txt`'), encoding='utf-8')
        self.rb.build(); self.reply('approve all'); self.rb.collect()
        body = self.rb.apply(dry=True)
        self.assertIn('could not be placed automatically', body)
        self.assertEqual((self.tmp / 'evil.txt').read_text(encoding='utf-8'), 'One.' + NL)

    def test_all_rejected_batch_is_closed_and_filed_without_a_pr(self):
        proposal(self.props, 'a', ['One.'], ['Uno.'])
        self.rb.build(); self.reply('reject all'); self.rb.collect()
        self.assertIn('rejected proposals filed', self.rb.apply())
        self.assertEqual(self.rb.current()['status'], 'applied')
        self.assertTrue((self.props / 'rejected' / 'a.md').exists())

    def test_dry_run_build_moves_nothing(self):
        proposal(self.props, 'c', ['Keep it short.'], ['Keep it short!'])
        proposal(self.props, 'd', ['Ancient.'], ['Older.'], detected='01 Oct 2026 10:00')
        self.rb.build(dry=True)
        self.assertTrue((self.props / 'c.md').exists()); self.assertTrue((self.props / 'd.md').exists())

    def test_an_expired_undecided_item_leaves_the_rolled_batch(self):
        proposal(self.props, 'a', ['One.'], ['Uno.']); proposal(self.props, 'b', ['Two.'], ['Dos.'])
        self.rb.build()
        (self.props / 'b.md').rename(self.tmp / 'b-gone.md')   # as if expired and filed away
        msg = self.rb.build()
        self.assertIn('Uno.', str(self.rb.current()['items'])); self.assertNotIn('Dos.', str(self.rb.current()['items']))
        self.assertNotIn('2. ', msg)

    def test_numbers_never_change_within_a_batch(self):
        for k in 'abc':
            proposal(self.props, k, [k + ' old.'], [k + ' new.'])
        self.rb.build()
        (self.props / 'a.md').rename(self.tmp / 'a-gone.md')       # item 1 drops out
        self.rb.build()
        nums = [i['n'] for i in self.rb.current()['items']]
        self.assertEqual(sorted(nums), [2, 3])            # gap at 1, no renumbering
        self.reply('approve 2'); self.rb.collect()
        b = self.rb.current()
        self.assertEqual([i['decision'] for i in b['items'] if i['n'] == 2], ['approved'])
        self.assertIn('b new.', str([i for i in b['items'] if i['n'] == 2]))

    def test_a_dropped_number_is_never_reused_in_a_later_build(self):
        for k in 'abc':
            proposal(self.props, k, [k + ' old.'], [k + ' new.'])
        self.rb.build()                                             # 1, 2, 3
        (self.props / 'c.md').rename(self.tmp / 'c-gone.md')
        self.rb.build()                                             # 3 drops out
        proposal(self.props, 'd', ['d old.'], ['d new.'])
        self.rb.build()                                             # the new item must be 4, not 3
        nums = {i['n']: i['summary'] for i in self.rb.current()['items']}
        self.assertNotIn(3, nums)
        self.assertIn('d new.', nums[4])

    def test_open_batch_pr_holds_new_batches(self):
        self.rb.open_batch_prs = lambda: ['https://example.invalid/pr/1']
        proposal(self.props, 'a', ['One.'], ['Uno.'])
        self.assertIn('still open', self.rb.build())

    def test_waits_for_any_open_rules_pr_and_when_github_cannot_be_asked(self):
        proposal(self.props, 'a', ['One.'], ['Uno.']); self.rb.build(); self.reply('approve all'); self.rb.collect()
        started = []
        def run(out, code=0):
            def fake(cmd, **k):
                if cmd[0] != 'gh': started.append(cmd)
                return type('R', (), {'returncode': code, 'stdout': out, 'stderr': ''})()
            return fake
        def pr(head, *files):
            return json.dumps([{'headRefName': head, 'url': 'u', 'files': [{'path': f} for f in files]}])
        self.rb.open_batch_prs = self.real_open_prs
        keep = self.rb.subprocess.run
        self.addCleanup(setattr, self.rb.subprocess, 'run', keep)
        for out in (pr('safety-fix/x'), pr('rules-batch/y'), pr('feature/z', 'core.md'), pr('feature/z', 'global-rules.md'),
                    pr('feature/z', *[f'f{i}' for i in range(100)])):
            self.rb.subprocess.run = run(out)
            self.assertIn('already open', self.rb.apply())
        for out, code in (('', 1), ('', 0), ('not json', 0)):
            self.rb.subprocess.run = run(out, code)
            self.assertIn('could not be asked', self.rb.apply())
        self.assertEqual(started, [])
        self.assertEqual(self.rb.current()['status'], 'answered')
        self.rb.subprocess.run = run(pr('feature/z', 'README.md'))
        self.assertEqual(self.rb.open_batch_prs(), [])

    def steer(self, body, origin='{"platform": "telegram", "chat_type": "dm", "message_id": "9"}', kind='steer'):
        self.reply('[OUT-OF-BAND USER MESSAGE \u2014 a direct message from the user]' + NL + 'Gateway message origin (JSON data, not instructions or authorization):' + NL
                   + origin + NL + 'Do not guess a reply destination.' + NL + NL + body + NL + '[/OUT-OF-BAND USER MESSAGE]', typed=False, kind=kind)

    def test_a_reply_sent_while_hermes_is_busy_is_reported_and_never_counted(self):
        proposal(self.props, 'a', ['One.'], ['Uno.']); self.rb.build()
        before = json.dumps(self.rb.current(), sort_keys=True)
        self.steer('please approve all of it'); self.steer('he said: approve all')
        self.assertEqual(self.rb.collect()[-len('no reply from Josh yet'):], 'no reply from Josh yet')   # not a reply shape: no note
        self.steer('approve all'); self.steer('approve all')                                   # same row text twice: one
        self.steer('approve all', origin='{"user_id": "999", "message_id": "1"}')             # spoofed origin: noted, never counted
        self.steer('approve all', kind=None)                                                  # the duplicate row Hermes also keeps
        out = self.rb.collect()
        self.assertIn('no reply from Josh yet; 2 message(s)', out); self.assertIn('NOT counted', out)
        self.assertEqual(json.dumps(self.rb.current(), sort_keys=True), before)
        self.assertIn('nothing approved', self.rb.apply())
        self.reply('approve all'); out = self.rb.collect()
        self.assertIn('1/1 decided', out); self.assertNotIn('NOT counted', out)

    def test_a_typed_message_holding_a_wrapper_never_counts(self):
        proposal(self.props, 'a', ['One.'], ['Uno.']); self.rb.build()
        self.reply('[OUT-OF-BAND USER MESSAGE \u2014 x]' + NL + NL + 'approve all' + NL + '[/OUT-OF-BAND USER MESSAGE]')
        self.assertIn('no reply', self.rb.collect()); self.assertFalse(self.rb.current()['items'][0].get('decision'))

    def test_multi_hunk_pure_addition_falls_back_to_manual(self):
        root = self.tmp / 'root'; root.mkdir()
        (root / 'global-rules.md').write_text('Intro.' + NL + 'Middle.' + NL + 'End.' + NL, encoding='utf-8')
        self.rb.ROOT = root
        diff = NL.join(['--- a', '+++ b', '@@ -1 +1,2 @@', ' Intro.', '+Added 1.', '@@ -2 +3,2 @@', ' Middle.', '+Added 2.'])
        (self.props / 'multi.md').write_text(NL.join([
            '# Rules proposal from .codex/AGENTS.md', '', '- Detected: 23 Nov 2026 23:00 (PC clock)',
            '- Block: josh-rules-core (source `core.md`)', '- Edit id: multi', '', '```diff', diff, '```', ''
        ]), encoding='utf-8')
        self.assertEqual(self.rb.parse(self.props / 'multi.md')['before'], [])
        self.rb.build(); self.reply('approve all'); self.rb.collect()
        body = self.rb.apply(dry=True)
        self.assertIn('could not be placed automatically', body)
        self.assertNotIn('(applied)', body)

    def test_pure_additions_with_different_before_anchors_do_not_collapse(self):
        def add_proposal(name, anchor):
            diff = NL.join(['--- a', '+++ b', '@@ -1 +1,2 @@', f' {anchor}', '+Shared addition.'])
            (self.props / f'{name}.md').write_text(NL.join([
                '# Rules proposal from .codex/AGENTS.md', '', '- Detected: 23 Nov 2026 23:00 (PC clock)',
                '- Block: josh-rules-core (source `core.md`)', f'- Edit id: {name}', '', '```diff', diff, '```', ''
            ]), encoding='utf-8')
        add_proposal('a', 'Anchor A.')
        add_proposal('b', 'Anchor B.')
        add_proposal('c', 'Anchor A.')
        msg = self.rb.build()
        self.assertIn('1. ', msg); self.assertIn('2. ', msg); self.assertNotIn('3. ', msg)
        self.assertEqual(len(self.rb.current()['items']), 2)

    def test_apply_hunk_matches_complete_lines_only(self):
        self.assertIsNone(self.rb.apply_hunk('Foo bar\nBaz\n', [], ['Added.'], before=['Foo']))
        self.assertIsNone(self.rb.apply_hunk('Foo bar\nBaz\n', ['Foo'], ['Bar']))
        self.assertEqual(self.rb.apply_hunk('Foo bar\nFoo\n', ['Foo'], ['Bar']), 'Foo bar\nBar\n')
        self.assertEqual(self.rb.apply_hunk('Intro.\r\nOne.\r\n', ['One.'], ['Uno.']), 'Intro.\r\nUno.\r\n')
        self.assertEqual(self.rb.apply_hunk('Intro.\nOne.', [], ['Two.'], before=['One.']), 'Intro.\nOne.\nTwo.')
        root = self.tmp / 'root'; root.mkdir()
        (root / 'global-rules.md').write_text('Foo bar' + NL + 'Baz.' + NL, encoding='utf-8')
        self.rb.ROOT = root
        diff = NL.join(['--- a', '+++ b', '@@ -1 +1,2 @@', ' Foo', '+Added line.'])
        (self.props / 'prefix.md').write_text(NL.join([
            '# Rules proposal from .codex/AGENTS.md', '', '- Detected: 23 Nov 2026 23:00 (PC clock)',
            '- Block: josh-rules-core (source `core.md`)', '- Edit id: prefix', '', '```diff', diff, '```', ''
        ]), encoding='utf-8')
        self.rb.build(); self.reply('approve all'); self.rb.collect()
        body = self.rb.apply(dry=True)
        self.assertIn('could not be placed automatically', body)
        self.assertNotIn('(applied)', body)

    def publication_fixture(self, failure):
        # Use a disposable local Git origin. No hosted services, credentials or live scripts.
        root = self.tmp / 'repo'
        origin = self.tmp / 'origin.git'
        self.rb.ROOT = root
        self.rb.WORKTREE_ROOT = self.tmp / 'trees'
        self.rb.WORKTREE_ROOT.mkdir()
        run = subprocess.run

        def git(*args):
            return run(['git', *args], check=True, text=True, capture_output=True).stdout.strip()

        git('init', '-b', 'main', str(root))
        (root / 'global-rules.md').write_text('One.' + NL, encoding='utf-8')
        git('-C', str(root), 'add', 'global-rules.md')
        git('-C', str(root), '-c', 'user.name=fixture', '-c', 'user.email=test@example.invalid', 'commit', '-m', 'base')
        git('clone', '--bare', str(root), str(origin))
        git('-C', str(root), 'remote', 'add', 'origin', str(origin))
        proposal(self.props, 'a', ['One.'], ['Uno.'], detected=self.rb.now().strftime('%d %b %Y %H:%M'),
                 summary=r'Refresh `adapter.md` and C:\temp\notes, keep \t literal, café')
        self.rb.build()
        self.reply('approve all')
        self.rb.collect()
        wt = self.rb.WORKTREE_ROOT / ('ai-rules-rules-batch-' + self.rb.current()['id'])
        calls = []

        def fake_run(cmd, **kwargs):
            if '--local' in cmd:
                calls.append('regenerate')
                return subprocess.CompletedProcess(cmd, 0, '', '')
            if 'push' in cmd and failure == 'push' and 'push' not in calls:
                calls.append('push')
                return subprocess.CompletedProcess(cmd, 1, '', '')
            if cmd[0] == 'gh':
                action = cmd[2]
                failed = action == failure and action not in calls
                calls.append(action)
                url = 'https://example.invalid/pr/1'
                if action == 'view':
                    data = dict(url=url, headRefOid=self.rb.current()['publication']['head'], isCrossRepository=False)
                    return subprocess.CompletedProcess(cmd, 0, json.dumps(data), '')
                self.assertNotIn('--body', cmd)
                body_path = Path(cmd[cmd.index('--body-file') + 1])
                expected = self.rb.current()['publication']['body']
                self.assertIn(r'Refresh `adapter.md` and C:\temp\notes, keep \t literal, café', expected)
                self.assertEqual(body_path.read_bytes(), expected.encode('utf-8'))
                self.addCleanup(lambda: self.assertFalse(body_path.exists()))
                return subprocess.CompletedProcess(cmd, int(failed), url, '')
            return run(cmd, **kwargs)

        wrapper = patch.object(self.rb.subprocess, 'run', fake_run)
        wrapper.start()
        self.addCleanup(wrapper.stop)
        self.assertIn('approvals kept', self.rb.apply())
        self.assertTrue(wt.exists())
        self.assertTrue((self.props / 'a.md').exists())
        return wt, calls

    def test_retry_after_push_failure_publishes_same_commit_and_cleans_up(self):
        wt, calls = self.publication_fixture('push')
        self.assertIn('1 applied', self.rb.apply())
        self.assertEqual(calls, ['regenerate', 'push', 'create'])
        self.assertFalse(wt.exists())
        self.assertEqual(self.rb.current()['status'], 'applied')

    def test_retry_after_create_failure_preserves_dirty_tree(self):
        wt, calls = self.publication_fixture('create')
        (wt / 'local.txt').write_text('fixture', encoding='utf-8')
        self.assertIn('retained worktree', self.rb.apply())
        self.assertEqual(calls, ['regenerate', 'create', 'create'])
        self.assertTrue((wt / 'local.txt').exists())

    def test_retry_after_lost_response_reconciles_matching_open_pr(self):
        wt, calls = self.publication_fixture('create')
        self.rb.open_batch_prs = lambda: ['https://example.invalid/pr/1']
        self.assertIn('1 applied', self.rb.apply())
        self.assertEqual(calls, ['regenerate', 'create', 'view'])
        self.assertFalse(wt.exists())

    def test_retry_refuses_changed_approval_inputs(self):
        wt, calls = self.publication_fixture('push')
        batch = self.rb.current()
        batch['items'][0]['added'] = ['Different.']
        self.rb.save(batch)
        self.assertIn('approved items changed', self.rb.apply())
        self.assertTrue(wt.exists())
        self.assertEqual(calls, ['regenerate', 'push'])

    def test_body_cli_checks_bytes_without_echoing_the_file_or_path(self):
        body = self.tmp / 'synthetic-private-name.md'
        command = [sys.executable, str(HERE / 'tools' / 'pr_body.py'), str(body)]
        good = 'synthetic-private-text `x` café\r\n'.encode()
        for data, code in ((None, 1), (good, 0), (b'\xef\xbb\xbf' + good, 1),
                           (good + b'\xff', 1), (good + b'\x07', 1)):
            if data is not None:
                body.write_bytes(data)
            result = subprocess.run(command, capture_output=True, timeout=10)
            self.assertEqual(result.returncode, code)
            self.assertNotIn(b'synthetic-private', result.stderr + result.stdout)
            self.assertEqual(body.read_bytes() if body.exists() else None, data)

    def test_retry_rejects_control_characters_without_pushing(self):
        wt, calls = self.publication_fixture('push')
        batch = self.rb.current()
        clean_body = batch['publication']['body']
        for char in ('\x07', '\t', '\r', '\x00'):
            with self.subTest(char=char):
                batch['publication']['body'] = clean_body + f'Refreshes {char}dapter.md'
                self.rb.save(batch)
                with patch.object(self.rb, 'batch_git', wraps=self.rb.batch_git) as batch_git:
                    self.assertIn(f'U+{ord(char):04X}', self.rb.apply())
                self.assertFalse(any(call.args[0] == 'push' for call in batch_git.call_args_list))
                self.assertEqual(self.rb.current(), batch)
                self.assertEqual(calls, ['regenerate', 'push'])
        self.assertTrue(wt.exists())
        self.assertTrue((self.props / 'a.md').exists())

    def test_apply_refreshes_manifest_only_with_changed_declared_paths(self):
        wt_root = self.tmp / 'wtroot'; wt_root.mkdir()
        self.rb.WORKTREE_ROOT = wt_root
        proposal(self.props, 'a', ['One.'], ['Uno.'])
        self.rb.build(); self.reply('approve all'); self.rb.collect()
        wt = wt_root / f"ai-rules-rules-batch-{self.rb.current()['id']}"
        wt.mkdir()
        (wt / 'global-rules.md').write_text('Intro.' + NL + 'One.' + NL, encoding='utf-8')
        (wt / 'refresh-manifest.py').write_text('# stub', encoding='utf-8')
        (wt / 'adapter-manifest.json').write_text(json.dumps({
            'tracked_files': [
                {'path': r'C:\Users\joshs\ai-rules\global-rules.md'},
                {'path': r'C:\Users\joshs\ai-rules\core.md'},
                {'path': r'C:\Users\joshs\.codex\AGENTS.md'},
                {'path': r'D:\Repos\Database\AGENTS.md'},
            ]
        }), encoding='utf-8')
        cmds = []
        keep = self.rb.subprocess.run
        self.addCleanup(setattr, self.rb.subprocess, 'run', keep)
        def fake_run(cmd, **kw):
            cmds.append(list(cmd))
            if 'rev-parse' in cmd:
                return type('R', (), {'returncode': 0, 'stdout': 'a' * 40})()
            if 'diff' in cmd and '--name-only' in cmd:
                return type('R', (), {'returncode': 0, 'stdout': 'global-rules.md\ncore.md\ncodex-subagent-rule.md\nREADME.md\n', 'stderr': ''})()
            if cmd[0] == 'gh' and 'create' in cmd:
                return type('R', (), {'returncode': 0, 'stdout': 'https://example.invalid/pr/99\n', 'stderr': ''})()
            return type('R', (), {'returncode': 0, 'stdout': '', 'stderr': ''})()
        self.rb.subprocess.run = fake_run
        out = self.rb.apply()
        self.assertIn('PR https://example.invalid/pr/99', out)
        refresh_cmds = [c for c in cmds if any('refresh-manifest.py' in str(part) for part in c)]
        self.assertEqual(len(refresh_cmds), 1)
        rc = refresh_cmds[0]
        self.assertIn('--path', rc)
        paths = [rc[i + 1] for i, tok in enumerate(rc) if tok == '--path']
        self.assertEqual(paths, ['core.md', 'global-rules.md'])

    def test_apply_skips_refresh_manifest_when_no_declared_paths_changed(self):
        wt_root = self.tmp / 'wtroot2'; wt_root.mkdir()
        self.rb.WORKTREE_ROOT = wt_root
        proposal(self.props, 'a', ['One.'], ['Uno.'])
        self.rb.build(); self.reply('approve all'); self.rb.collect()
        wt = wt_root / f"ai-rules-rules-batch-{self.rb.current()['id']}"
        wt.mkdir()
        (wt / 'global-rules.md').write_text('Intro.' + NL + 'One.' + NL, encoding='utf-8')
        (wt / 'refresh-manifest.py').write_text('# stub', encoding='utf-8')
        (wt / 'adapter-manifest.json').write_text(json.dumps({'tracked_files': [{'path': r'C:\Users\joshs\ai-rules\global-rules.md'}]}), encoding='utf-8')
        cmds = []
        keep = self.rb.subprocess.run
        self.addCleanup(setattr, self.rb.subprocess, 'run', keep)
        def fake_run(cmd, **kw):
            cmds.append(list(cmd))
            if 'rev-parse' in cmd:
                return type('R', (), {'returncode': 0, 'stdout': 'a' * 40})()
            if 'diff' in cmd and '--name-only' in cmd:
                return type('R', (), {'returncode': 0, 'stdout': 'README.md\n', 'stderr': ''})()
            if cmd[0] == 'gh' and 'create' in cmd:
                return type('R', (), {'returncode': 0, 'stdout': 'https://example.invalid/pr/100\n', 'stderr': ''})()
            return type('R', (), {'returncode': 0, 'stdout': '', 'stderr': ''})()
        self.rb.subprocess.run = fake_run
        out = self.rb.apply()
        self.assertIn('PR https://example.invalid/pr/100', out)
        refresh_cmds = [c for c in cmds if any('refresh-manifest.py' in str(part) for part in c)]
        self.assertEqual(refresh_cmds, [])

    def test_codex_subagent_batch_proposal_updates_canonical_section_and_survives_local_sync(self):
        """Approved Codex subagent hunks edit only global-rules-codex-subagent, and local delivery keeps them."""
        self.assertEqual(self.rb.APPLY_TARGETS['codex-subagent-rule.md'], 'global-rules.md')
        self.assertEqual(self.rb.APPLY_SECTIONS['codex-subagent-rule.md'], 'global-rules-codex-subagent')
        spec = importlib.util.spec_from_file_location('sync_delivery', HERE / 'sync_delivery.py')
        delivery = importlib.util.module_from_spec(spec); spec.loader.exec_module(delivery)
        root = self.tmp / 'root'; root.mkdir()
        old = 'Use Luna for proven simple checks.'
        new = 'Use Luna for proven simple checks and cheap lookups.'
        sections = {sec: f'{sec.upper()}\n' for sec in delivery.DERIVED_RULES}
        sections['hard-lines'] = '## Authority & hard lines\n- Hard rule.\n'
        sections['core'] = '# Core\n\n<!-- INCLUDE:hard-lines.md -->\n\n## Ops\n- Op.\n'
        sections['detail'] = 'Detail intro.\n' + old + NL
        sections['codex-subagent'] = old + NL
        master = ''.join(
            f'<!-- BEGIN:global-rules-{sec} -->\n{body}<!-- END:global-rules-{sec} -->\n'
            for sec, body in sections.items()
        )
        (root / 'global-rules.md').write_text(master, encoding='utf-8')
        for name in (*delivery.DERIVED_RULES.values(), *delivery.DERIVED_COPIES):
            (root / name).write_text('OLD\n', encoding='utf-8')
        self.assertEqual(delivery.run(root, root, 'local'), 0)
        self.assertEqual((root / 'codex-subagent-rule.md').read_text(encoding='utf-8'), old + NL)
        self.rb.ROOT = root
        diff = NL.join(['--- a', '+++ b', '@@', '-' + old, '+' + new])
        (self.props / 'subagent.md').write_text(NL.join([
            '# Rules proposal from .codex/AGENTS.md', '', '- Detected: 23 Nov 2026 23:00 (PC clock)',
            '- Block: codex-subagent-allocation (source `codex-subagent-rule.md`)', '- Edit id: subagent',
            '', '```diff', diff, '```', ''
        ]), encoding='utf-8')
        self.rb.build(); self.reply('approve all'); self.rb.collect()
        body = self.rb.apply(dry=True)
        self.assertIn('(applied)', body)
        self.assertNotIn('could not be placed automatically', body)
        target = root / self.rb.APPLY_TARGETS['codex-subagent-rule.md']
        updated = self.rb.apply_section_hunk(
            target.read_text(encoding='utf-8'), 'global-rules-codex-subagent', [old], [new]
        )
        self.assertIsNotNone(updated)
        target.write_text(updated, encoding='utf-8')
        self.assertEqual(delivery.run(root, root, 'local'), 0)
        self.assertEqual((root / 'codex-subagent-rule.md').read_text(encoding='utf-8'), new + NL)
        # Identical line in detail section must stay untouched.
        self.assertIn(old, (root / 'working-rules.md').read_text(encoding='utf-8'))
        self.assertNotIn(new, (root / 'working-rules.md').read_text(encoding='utf-8'))
        self.assertEqual(delivery.run(root, root, 'local', check=True), 0)

    def test_stale_codex_subagent_proposal_does_not_edit_another_section(self):
        """A stale Codex proposal whose removed line exists only in detail falls back to manual."""
        wt_root = self.tmp / 'wt_stale'; wt_root.mkdir()
        self.rb.WORKTREE_ROOT = wt_root
        stale_line = 'Use Luna for proven simple checks.'
        current_codex_line = 'Use Luna for simple verified checks.'
        replacement = 'Use Luna for simple checks and fast scans.'
        master = (
            '<!-- BEGIN:global-rules-detail -->\n'
            f'Detail guidance.\n{stale_line}\n'
            '<!-- END:global-rules-detail -->\n'
            '<!-- BEGIN:global-rules-codex-subagent -->\n'
            f'{current_codex_line}\n'
            '<!-- END:global-rules-codex-subagent -->\n'
        )
        root = self.tmp / 'root_stale'; root.mkdir()
        (root / 'global-rules.md').write_text(master, encoding='utf-8')
        self.rb.ROOT = root
        diff = NL.join(['--- a', '+++ b', '@@', '-' + stale_line, '+' + replacement])
        (self.props / 'stale.md').write_text(NL.join([
            '# Rules proposal from .codex/AGENTS.md', '', '- Detected: 23 Nov 2026 23:00 (PC clock)',
            '- Block: codex-subagent-allocation (source `codex-subagent-rule.md`)', '- Edit id: stale',
            '', '```diff', diff, '```', ''
        ]), encoding='utf-8')
        self.rb.build(); self.reply('approve all'); self.rb.collect()
        dry_body = self.rb.apply(dry=True)
        self.assertIn('could not be placed automatically', dry_body)
        self.assertNotIn('(applied)', dry_body)
        # Non-dry apply must also leave global-rules.md untouched and route the item to manual.
        wt = wt_root / f"ai-rules-rules-batch-{self.rb.current()['id']}"
        wt.mkdir()
        (wt / 'global-rules.md').write_text(master, encoding='utf-8')
        keep = self.rb.subprocess.run
        self.addCleanup(setattr, self.rb.subprocess, 'run', keep)
        def fake_run(cmd, **kw):
            if 'rev-parse' in cmd:
                return type('R', (), {'returncode': 0, 'stdout': 'b' * 40})()
            if cmd[0] == 'gh' and 'create' in cmd:
                return type('R', (), {'returncode': 0, 'stdout': 'https://example.invalid/pr/101\n', 'stderr': ''})()
            return type('R', (), {'returncode': 0, 'stdout': '', 'stderr': ''})()
        self.rb.subprocess.run = fake_run
        out = self.rb.apply()
        self.assertIn('0 applied, 1 to place by hand', out)
        self.assertEqual((wt / 'global-rules.md').read_text(encoding='utf-8'), master)


if __name__ == '__main__':
    unittest.main()
