"""Offline synthetic mutation tests; no writes to upstream or imports from it."""
from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import mock_open, patch

import source_audit as audit

CONFIG = '_create_option("browser.gatherUsageStats", default_val=True)\n'
APP = '''TMP_DIR = tempfile.TemporaryDirectory()
class AppTest:
    @classmethod
    def from_string(cls, script, *, default_timeout=3):
        return cls._from_string(script, default_timeout=default_timeout)
    @classmethod
    def _from_string(cls, script, *, default_timeout=3):
        path = Path(TMP_DIR.name, script_name)
        path.write_text(aligned_script, encoding="utf-8")
'''


class AuditTests(unittest.TestCase):
    def sources(self, config=CONFIG, app=APP):
        return {audit.CONFIG: config, audit.APP: app}

    def fails(self, invariant, **changes):
        with self.assertRaisesRegex(audit.AuditError, '^' + invariant + '$'):
            audit.analyze(self.sources(**changes))

    def test_required_mutation_restore_sequence(self):
        # Each mutation is an in-memory independent copy; originals stay intact.
        cases = [
            ("usage_stats_default", {"config": CONFIG.replace("True", "False")}),
            ("temporary_write", {"app": APP.replace('        path.write_text(aligned_script, encoding="utf-8")\n', '')}),
            ("from_string_delegation", {"app": APP.replace('return cls._from_string', 'return cls.from_file')}),
            ("usage_stats_option", {"config": CONFIG + CONFIG}),
        ]
        for invariant, changes in cases:
            with self.subTest(invariant=invariant):
                self.fails(invariant, **changes)
                self.assertEqual(audit.analyze(self.sources())[0]['status'], 'pass')

    def test_exact_summary_and_deterministic_evidence(self):
        result, diagnostic = audit.analyze(self.sources())
        self.assertEqual(result, {"snapshot": audit.SNAPSHOT, "usage_stats_default": True,
                                  "app_test_temp_write": True, "status": "pass"})
        self.assertEqual(diagnostic, audit.analyze(self.sources())[1])
        for item in diagnostic['evidence'].values():
            self.assertIn(item['file'], audit.HASHES)
            self.assertGreater(item['line'], 0)
            self.assertEqual(set(item), {'file', 'line'})

    def test_fail_closed_structures(self):
        self.fails('parse', app='class !')
        self.fails('usage_stats_option', config='')
        self.fails('usage_stats_default', config=CONFIG.replace('True', '1'))
        self.fails('temporary_directory', app=APP + 'TMP_DIR = other()\n')
        self.fails('temporary_directory', app=APP.replace('tempfile.TemporaryDirectory()', 'other()'))
        self.fails('app_test_class', app=APP + 'class AppTest: pass\n')
        self.fails('from_string_delegation', app=APP.replace('return cls._from_string(script, default_timeout=default_timeout)', 'return'))
        self.fails('temporary_path', app=APP.replace('TMP_DIR.name', 'other.name'))
        self.fails('temporary_write', app=APP.replace('utf-8', 'ascii'))
        self.fails('temporary_write', app=APP.replace('        path.write_text', '        def nested():\n            path.write_text'))
        with self.assertRaisesRegex(audit.AuditError, 'source_set'):
            audit.analyze({**self.sources(), 'unexpected.py': ''})

    def run_main(self, args):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = audit.main(args)
        return code, json.loads(out.getvalue()), json.loads(err.getvalue())

    def test_git_preflight_required_and_no_extra_paths(self):
        for args in ([], ['--verified-commit', 'bad'], ['--verified-commit', audit.SNAPSHOT, 'extra.py']):
            with patch.object(audit, 'read_pinned') as reader:
                self.assertEqual(self.run_main(args), (2, {'status': 'error'}, {'error': 'git_preflight_required'}))
                reader.assert_not_called()

    def test_reviewer_ambiguity_regressions(self):
        self.fails('temporary_path', app=APP.replace('        path.write_text', '        path = other\n        path.write_text'))
        self.fails('temporary_write', app=APP + '        path.write_text(other, encoding="ascii")\n')
        self.fails('temporary_path', app=APP + '        path: object = other\n')

    def test_hash_mismatch_before_parse(self):
        with patch.object(audit, 'reject_links'), patch.object(Path, 'open', mock_open(read_data=b'not valid Python !')), patch.object(audit.os, 'fstat', return_value=SimpleNamespace(st_mode=0o100644)), patch.object(audit, 'analyze') as parser:
            self.assertEqual(self.run_main(['--verified-commit', audit.SNAPSHOT]),
                             (2, {'status': 'error'}, {'error': 'source_hash'}))
            parser.assert_not_called()

    def test_link_and_reparse_rejection(self):
        for info in (SimpleNamespace(st_mode=0o120777),
                     SimpleNamespace(st_mode=0o100644, st_file_attributes=0x400)):
            with patch.object(Path, 'lstat', return_value=info):
                with self.assertRaisesRegex(audit.AuditError, 'source_link'):
                    audit.reject_links(Path('synthetic.py'))

    def test_io_error_is_sanitized(self):
        with patch.object(audit, 'read_pinned', side_effect=OSError('private absolute path')):
            self.assertEqual(self.run_main(['--verified-commit', audit.SNAPSHOT]),
                             (2, {'status': 'error'}, {'error': 'source_io'}))


if __name__ == '__main__':
    unittest.main(verbosity=2)
