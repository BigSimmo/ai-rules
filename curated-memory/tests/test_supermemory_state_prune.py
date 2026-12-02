"""Tests for supermemory hook state-file pruning and privacy-marker retention."""
import importlib.util
import json
import pathlib
import os
import tempfile
import time
import unittest
from unittest.mock import patch


def _load_supermemory_hook():
    hook_path = pathlib.Path(__file__).resolve().parents[2] / 'hooks-src' / 'supermemory_hook.py'
    spec = importlib.util.spec_from_file_location('supermemory_hook_prune', hook_path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


HOOK = _load_supermemory_hook()


class SupermemoryStatePruneTests(unittest.TestCase):
    def _write_state(self, directory: pathlib.Path, name: str, payload: dict, mtime: float | None = None) -> pathlib.Path:
        path = directory / name
        path.write_text(json.dumps(payload), encoding='utf-8')
        if mtime is not None:
            os.utime(path, (mtime, mtime))
        return path

    def test_prune_keeps_privacy_blocked_markers_beyond_the_ordinary_cap(self):
        with tempfile.TemporaryDirectory() as raw:
            state_dir = pathlib.Path(raw)
            base = time.time()
            private = self._write_state(state_dir, 'old-private.json', {'privacyBlocked': True}, base - 500)
            ordinary = [
                self._write_state(state_dir, f'sess-{i}.json', {'seenHashes': []}, base - 400 + i)
                for i in range(5)
            ]
            kept = self._write_state(state_dir, 'newest.json', {'seenHashes': ['a']}, base)
            removed = HOOK._prune_state_files(state_dir, keep_path=kept, max_files=3)
            self.assertGreaterEqual(removed, 1)
            self.assertTrue(private.is_file(), 'privacyBlocked state must survive the ordinary cap')
            self.assertTrue(kept.is_file())
            remaining = {path.name for path in state_dir.glob('*.json')}
            self.assertIn('old-private.json', remaining)
            self.assertIn('newest.json', remaining)
            self.assertLessEqual(len([name for name in remaining if name != 'old-private.json']), 3)

    def test_save_state_does_not_prune_when_write_fails(self):
        with tempfile.TemporaryDirectory() as raw:
            state_dir = pathlib.Path(raw)
            older = state_dir / 'older.json'
            older.write_text(json.dumps({'seenHashes': [1]}), encoding='utf-8')
            with patch.object(HOOK, '_atomic_write_text', return_value=False) as write:
                HOOK.save_state('sid', {'seenHashes': [2]}, state_dir)
            write.assert_called_once()
            self.assertTrue(older.is_file(), 'older state must remain when the new write fails')
            self.assertFalse((state_dir / 'sid.json').exists())


if __name__ == '__main__':
    unittest.main()
