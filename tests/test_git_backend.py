# SPDX-License-Identifier: BSD-2-Clause
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch as mock_patch

from gitBackend import check_patch


def diff(path, old, new, prefixed=True):
    a = 'a/' if prefixed else ''
    b = 'b/' if prefixed else ''
    return ('--- %s%s\n+++ %s%s\n@@ -1 +1 @@\n-%s\n+%s\n'
            % (a, path, b, path, old, new)).encode()


class GitBackendTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.repo = Path(self.temp.name)
        self.git('init', '-q')
        self.git('config', 'user.name', 'Test')
        self.git('config', 'user.email', 'test@example.invalid')
        self.write('Makefile', 'top-level\n')
        self.write('cad/foo/Makefile', 'PORTVERSION=1\n')
        self.write('cad/foo/distinfo', 'old\n')
        self.write('UPDATING', 'newer header\nold header\n')
        self.git('add', '.')
        self.git('commit', '-qm', 'Fixture')
        self.head = self.git('rev-parse', 'HEAD').strip().decode()

    def git(self, *args):
        return subprocess.check_output(['git', '-C', str(self.repo), *args],
                                       stderr=subprocess.STDOUT)

    def write(self, name, content):
        path = self.repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)

    def check(self, data, summary='cad/foo: Update', product='Ports & Packages'):
        return check_patch(self.repo, data, summary, product)

    def test_git_diff_and_format_patch(self):
        self.write('cad/foo/Makefile', 'PORTVERSION=2\n')
        raw = self.git('diff')
        self.git('add', '.')
        self.git('commit', '-qm', 'Update')
        mail = self.git('format-patch', '-1', '--stdout')
        self.git('reset', '--hard', self.head)
        for data in (raw, mail):
            with self.subTest(data=data[:30]):
                result = self.check(data)
                self.assertEqual('applies', result.verdict, result.detail)
                self.assertEqual(self.head, result.head)
                self.assertEqual(1, result.strip)
                self.assertEqual('', result.directory)
        self.assertEqual(b'', self.git('status', '--porcelain'))

    def test_multi_file_failure_does_not_change_anything(self):
        raw = (diff('cad/foo/Makefile', 'PORTVERSION=1', 'PORTVERSION=2') +
               diff('UPDATING', 'missing context', 'new text'))
        result = self.check(raw)
        self.assertEqual('does-not-apply', result.verdict)
        self.assertIn('UPDATING', result.detail)
        self.assertEqual(b'', self.git('status', '--porcelain'))
        self.assertEqual('PORTVERSION=1\n', (self.repo / 'cad/foo/Makefile').read_text())

    def test_scope_and_strict_context(self):
        raw = (b'--- a/UPDATING\n+++ b/UPDATING\n@@ -1,2 +1,3 @@\n'
               b' old header\n+note\n missing context\n')
        result = self.check(raw)
        self.assertEqual('does-not-apply', result.verdict)

    def test_dirty_and_staged_changes_are_ignored_and_preserved(self):
        self.write('cad/foo/Makefile', 'PORTVERSION=9\n')
        self.git('add', 'cad/foo/Makefile')
        self.write('cad/foo/distinfo', 'dirty\n')
        self.write('untracked', 'keep\n')
        before = self.git('status', '--porcelain')
        staged = self.git('diff', '--cached')
        index = (self.repo / '.git/index').read_bytes()
        raw = diff('cad/foo/Makefile', 'PORTVERSION=1', 'PORTVERSION=2')
        for _ in range(2):
            result = self.check(raw)
            self.assertEqual('applies', result.verdict, result.detail)
        self.assertEqual(before, self.git('status', '--porcelain'))
        self.assertEqual(staged, self.git('diff', '--cached'))
        self.assertEqual(index, (self.repo / '.git/index').read_bytes())
        self.assertEqual('dirty\n', (self.repo / 'cad/foo/distinfo').read_text())
        self.assertEqual('keep\n', (self.repo / 'untracked').read_text())

    def test_raw_root_relative(self):
        result = self.check(diff('cad/foo/Makefile', 'PORTVERSION=1', 'PORTVERSION=2', False))
        self.assertEqual('applies', result.verdict, result.detail)
        self.assertEqual(0, result.strip)
        self.assertEqual('', result.directory)

    def test_port_relative_raw_and_svn(self):
        for old, new in (('Makefile', 'Makefile'),
                         ('Makefile\t(revision 123)', 'Makefile\t(working copy)')):
            raw = ('--- %s\n+++ %s\n@@ -1 +1 @@\n-PORTVERSION=1\n+PORTVERSION=2\n'
                   % (old, new)).encode()
            result = self.check(raw)
            self.assertEqual('applies', result.verdict, result.detail)
            self.assertEqual('cad/foo', result.directory)

    def test_port_relative_git_with_summary(self):
        result = self.check(diff('Makefile', 'PORTVERSION=1', 'PORTVERSION=2'))
        self.assertEqual('applies', result.verdict, result.detail)
        self.assertEqual('cad/foo', result.directory)

    def test_sibling_port_diff(self):
        raw = (b'--- foo.orig/Makefile\n+++ foo/Makefile\n@@ -1 +1 @@\n'
               b'-PORTVERSION=1\n+PORTVERSION=2\n')
        result = self.check(raw)
        self.assertEqual('applies', result.verdict, result.detail)
        self.assertEqual(1, result.strip)
        self.assertEqual('cad/foo', result.directory)

    def test_src_does_not_use_ports_summary_hint(self):
        result = self.check(diff('Makefile', 'top-level', 'changed'),
                            'cad/foo: example', 'Base System')
        self.assertEqual('applies', result.verdict, result.detail)
        self.assertEqual('', result.directory)

    def test_new_and_deleted_files(self):
        raw = (b'--- /dev/null\n+++ b/cad/foo/pkg-descr\n@@ -0,0 +1 @@\n+Description\n'
               b'--- a/cad/foo/distinfo\n+++ /dev/null\n@@ -1 +0,0 @@\n-old\n')
        result = self.check(raw)
        self.assertEqual('applies', result.verdict, result.detail)
        self.assertFalse((self.repo / 'cad/foo/pkg-descr').exists())
        self.assertTrue((self.repo / 'cad/foo/distinfo').exists())

    def test_rename(self):
        self.git('mv', 'cad/foo/distinfo', 'cad/foo/distinfo.new')
        raw = self.git('diff', '--cached', '-M')
        self.git('reset', '--hard', self.head)
        result = self.check(raw)
        self.assertEqual('applies', result.verdict, result.detail)

    def test_no_prefix_git_diff(self):
        self.write('cad/foo/Makefile', 'PORTVERSION=2\n')
        raw = self.git('diff', '--no-prefix')
        result = self.check(raw)
        self.assertEqual('applies', result.verdict, result.detail)
        self.assertEqual(0, result.strip)

    def test_malformed_and_empty_patches_are_errors(self):
        for data in (b'', b'not a patch', b'--- a/Makefile\n+++ b/Makefile\n'):
            self.assertEqual('error', self.check(data).verdict)

    def test_no_path_traversal_or_git_metadata(self):
        for path in ('../escape', '.git/config', '/outside'):
            raw = diff(path, 'old', 'new', False)
            self.assertNotEqual('applies', self.check(raw).verdict)

    def test_wrong_repository_root(self):
        result = check_patch(self.repo / 'cad/foo', diff('Makefile', 'top-level', 'changed'))
        self.assertEqual('error', result.verdict)

    def test_inherited_git_index_and_worktree_cannot_redirect_check(self):
        with mock_patch.dict(os.environ, {'GIT_INDEX_FILE': str(self.repo / 'unrelated'),
                                          'GIT_WORK_TREE': '/nonexistent'}):
            result = self.check(diff('cad/foo/Makefile', 'PORTVERSION=1', 'PORTVERSION=2'))
        self.assertEqual('applies', result.verdict, result.detail)
        self.assertFalse((self.repo / 'unrelated').exists())


if __name__ == '__main__':
    unittest.main()
