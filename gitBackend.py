# SPDX-License-Identifier: BSD-2-Clause
"""Experimental, non-mutating Git patch checks against a committed tree."""

import os
import re
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class GitResult:
    verdict: str
    head: str = ''
    strip: int = 0
    directory: str = ''
    detail: str = ''


class GitBackendError(Exception):
    pass


def _git(repo, env, *args, patch=None):
    return subprocess.run(
        ['git', '-c', 'core.splitIndex=false', '-c', 'core.sparseCheckout=false',
         '-c', 'index.sparse=false', '-c', 'apply.ignoreWhitespace=no',
         '-C', str(repo), *args],
        input=patch, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        env=env, timeout=120, check=False,
    )


def _require(result):
    if result.returncode:
        raise GitBackendError(result.stderr.decode('utf-8', errors='replace').strip()
                              or 'git exited with status %d' % result.returncode)
    return result.stdout


def _port(summary):
    # A leading category/port in a ports PR is a useful, bounded hint.
    match = re.match(r'^([A-Za-z0-9_+.-]+/[A-Za-z0-9_+.-]+)(?=[:\s]|$)', summary)
    if match and all(part not in ('.', '..') for part in match[1].split('/')):
        return match[1]
    return None


def _strip(patch, port):
    # Leave the actual patch parsing to Git. Only identify conventional
    # pathname prefixes; do not strip arbitrary absolute/sibling directories.
    git_headers = re.findall(br'^diff --git (.+)$', patch, re.MULTILINE)
    if git_headers:
        prefixed = [h.startswith((b'a/', b'"a/')) for h in git_headers]
        if all(prefixed):
            return 1
        if not any(prefixed):
            return 0
        raise GitBackendError('mixed Git pathname prefixes')

    pairs = re.findall(br'^--- ([^\r\n]+)\r?\n\+\+\+ ([^\r\n]+)', patch,
                       re.MULTILINE)
    if pairs:
        ab = [old.startswith((b'a/', b'/dev/null')) and
              new.startswith((b'b/', b'/dev/null')) for old, new in pairs]
        if all(ab):
            return 1
        if any(ab):
            raise GitBackendError('mixed unified-diff pathname prefixes')
        if port:
            name = port.split('/')[1].encode()
            siblings = [old.startswith(name + b'.orig/') and
                        new.startswith(name + b'/') for old, new in pairs]
            if all(siblings):
                return 1
    return 0


def _paths(repo, env, patch, strip):
    output = _require(_git(repo, env, 'apply', '--numstat', '-z',
                           '-p%d' % strip, '--', patch=patch))
    paths = []
    fields = iter(output.split(b'\0'))
    for field in fields:
        if not field:
            continue
        parts = field.split(b'\t', 2)
        if len(parts) != 3:
            raise GitBackendError('unexpected git apply --numstat output')
        path = parts[2]
        if path:
            paths.append(path)
        else:
            # Git can report a rename/copy as two NUL-delimited names.
            try:
                paths.extend((next(fields), next(fields)))
            except StopIteration:
                raise GitBackendError('incomplete rename/copy path') from None
    if not paths:
        raise GitBackendError('no file changes found')
    for path in paths:
        if not path or path.startswith(b'/') or any(
                part.lower() in (b'', b'.', b'..', b'.git') for part in path.split(b'/')):
            raise GitBackendError('unsafe or ambiguous patch path: %r' % path)
    return paths


def _directory(paths, port):
    if not port:
        return ''
    # A port-local Makefile is ambiguous with the top-level Makefile.
    # Require all paths to look port-local before using the summary hint.
    def port_local(path):
        return (path in (b'Makefile', b'distinfo', b'pkg-descr', b'pkg-plist') or
                path.startswith((b'files/', b'pkg-')) and
                (b'/' not in path or path.startswith(b'files/')))
    if all(port_local(path) for path in paths):
        return port
    return ''


def check_patch(repo, patch, summary='', product=''):
    """Return a verdict against HEAD without touching the actual index/worktree.

    Each invocation builds an independent index from the recorded commit.
    Git checks every hunk together; it never receives --reject or --3way.
    """
    head = ''
    strip = 0
    directory = ''
    try:
        repo = Path(repo).resolve()
        # Do not let an inherited index, work tree or Git directory redirect us.
        env = {key: value for key, value in os.environ.items()
               if not key.startswith('GIT_')}
        env['GIT_OPTIONAL_LOCKS'] = '0'
        env['GIT_TERMINAL_PROMPT'] = '0'
        env['LC_ALL'] = 'C'
        root = os.fsdecode(_require(_git(repo, env, 'rev-parse', '--show-toplevel')).rstrip(b'\n'))
        if Path(root).resolve() != repo:
            raise GitBackendError('configured repository must be its worktree root')
        head = _require(_git(repo, env, 'rev-parse', '--verify', 'HEAD^{commit}')).decode().strip()
        port = _port(summary) if product == 'Ports & Packages' else None
        strip = _strip(patch, port)
        with tempfile.TemporaryDirectory(prefix='patchqa-index-') as tmp:
            env['GIT_INDEX_FILE'] = os.path.join(tmp, 'index')
            _require(_git(repo, env, 'read-tree', head))
            paths = _paths(repo, env, patch, strip)
            directory = _directory(paths, port)
            args = ['apply', '--cached', '--check', '--verbose',
                    '--whitespace=nowarn', '-p%d' % strip]
            if directory:
                args.append('--directory=' + directory)
            result = _git(repo, env, *args, '--', patch=patch)
            detail = result.stderr.decode('utf-8', errors='replace').strip()
            if result.returncode:
                return GitResult('does-not-apply', head, strip, directory,
                                 detail or 'git exited with status %d' % result.returncode)
            return GitResult('applies', head, strip, directory, detail)
    except (GitBackendError, OSError, subprocess.SubprocessError) as exc:
        return GitResult('error', head, strip, directory, str(exc))
