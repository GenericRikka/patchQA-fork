# SPDX-License-Identifier: BSD-2-Clause
"""Offline integration of query, attachment filtering, CLI and Git checker."""

import base64
import contextlib
import io
import runpy
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import localConfiguration
import doOneBugReport
import getAttachmentsFromBugzilla


class GitIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.repo = Path(self.temp.name)
        subprocess.run(['git', 'init', '-q', str(self.repo)], check=True)
        (self.repo / 'Makefile').write_text('old\n')
        subprocess.run(['git', '-C', str(self.repo), 'add', '.'], check=True)
        subprocess.run(['git', '-C', str(self.repo), '-c', 'user.name=Test',
                        '-c', 'user.email=test@example.invalid',
                        'commit', '-qm', 'Fixture'], check=True)
        self.bug = dict(id=293765, product='Base System', component='kern',
                        summary='Test', assigned_to='bugs@FreeBSD.org', status='New')
        self.payload = b'--- a/Makefile\n+++ b/Makefile\n@@ -1 +1 @@\n-old\n+new\n'
        encoded = base64.b64encode(self.payload).decode()
        self.attachments = [
            dict(id=10, is_patch=1, is_obsolete=1, data=encoded),
            dict(id=11, is_patch=0, is_obsolete=0, data=encoded),
            dict(id=12, is_patch=1, is_obsolete=0, data=encoded),
            dict(id=13, is_patch=1, is_obsolete=0, data='a'),  # must not read
        ]

    def response(self, url):
        response = Mock(headers={})
        if url.endswith('/attachment'):
            response.json.return_value = {'bugs': {'293765': self.attachments}}
        else:
            response.json.return_value = {'bugs': [self.bug]}
        return response

    def test_raw_attachment_filtering(self):
        with patch('requests.get', side_effect=self.response):
            result = getAttachmentsFromBugzilla.getAttachmentsFromBugzilla(
                '293765', False, raw=True)
        self.assertEqual([(12, self.payload)], result)

    def test_cli_git_backend(self):
        output = io.StringIO()
        with patch('requests.get', side_effect=self.response), \
                patch.dict(localConfiguration.freebsdProductToLocalRepoMap,
                           {'Base System': str(self.repo)}), \
                patch.object(sys, 'argv', ['patchQA.py', '--backend', 'git', '293765']), \
                contextlib.redirect_stdout(output):
            with self.assertRaises(SystemExit) as exc:
                runpy.run_path('patchQA.py', run_name='__main__')
        self.assertEqual(0, exc.exception.code)
        self.assertIn('attachment_id: 12', output.getvalue())
        self.assertIn('git backend: HEAD=', output.getvalue())
        self.assertIn('patch applied. (git check only; tree unchanged)', output.getvalue())
        self.assertEqual('old\n', (self.repo / 'Makefile').read_text())

    def test_default_still_calls_patch_ng_apply(self):
        # Use a small stand-in for the legacy PatchSet; this tests dispatch,
        # not patch-ng's own implementation.
        from unittest.mock import MagicMock
        legacy = MagicMock()
        legacy.__len__.return_value = 1
        legacy.__iter__.return_value = iter([Mock(target=b'Makefile')])
        legacy.attachment_id = 12
        legacy.apply.return_value = True
        with patch.object(getAttachmentsFromBugzilla, 'getAttachmentsFromBugzilla',
                          return_value=[legacy]) as fetch, \
                patch.dict(localConfiguration.freebsdProductToLocalRepoMap,
                           {'Base System': str(self.repo)}), \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertTrue(doOneBugReport.doOneBugReport(self.bug, True))
        fetch.assert_called_once_with('293765', False)
        legacy.apply.assert_called_once_with(0, str(self.repo), True)


if __name__ == '__main__':
    unittest.main()
