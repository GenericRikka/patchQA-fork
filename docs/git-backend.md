# Experimental Git backend

patchQA historically applies patches to the configured working tree using
patch-ng. The new Git backend is opt-in:

    ./patchQA.py --backend git 293765

Use the existing localConfiguration.py repository mapping and skip settings.
The Git path needs Python 3, requests and Git. It does not import patch-ng.
The default remains patch-ng:

    ./patchQA.py --backend patch-ng 293765

## What the Git verdict means

For each selected attachment the checker resolves the repository's HEAD,
creates a temporary index, populates it using git read-tree, and checks the
attachment with git apply --cached --check. It runs from the repository root.
It neither applies the patch to the worktree nor stages anything in the real
index. It removes the temporary index, including on failure. Thus each PR
gets an independent check against committed content, even if an earlier run
or a user has modified the working tree or real index.

No --reject, --3way, whitespace fixing, or context-reduction options are used.
Git may still accept shifted hunk line numbers when the surrounding context
matches. A positive verdict is not a build test or a code review.

The output includes the attachment ID, HEAD, strip count, directory hint and
Git's diagnostics. For compatibility with existing log counts a positive
verdict prints "patch applied. (git check only; tree unchanged)"; no files
have actually been applied. "patch did not apply" means Git's application
check failed; "git backend error" covers setup, parsing and other failures
before the check. Individual errors do not stop the rest of the query.

## Path and attachment limits

The Git backend takes the first non-obsolete attachment marked as a patch in
Bugzilla's returned order. It reads the original bytes instead of using the
patch-ng parser. It does not automatically try another attachment when the
first fails. The legacy backend chooses its first usable parsed attachment,
so check the reported IDs before treating two results as comparable.

Standard repository-root Git diffs, format-patch files, unprefixed unified
diffs, common port-relative paths (including old SVN diff headers), and
port.orig/port sibling diffs are supported. For a ports PR with a leading
category/port in its summary, an otherwise port-local patch (Makefile,
distinfo, pkg-* or files/) is interpreted relative to that port. This is a
heuristic, especially for Makefile-only changes. Review directory and strip
in the log. Mixed/less common prefix conventions, absolute paths and arbitrary
historical path rewrites are not supported. There is deliberately no retry
with weaker context checks or arbitrary alternate directories.

## Comparing backends

1. Use a disposable clean clone/worktree for the legacy backend. It can leave
   changes behind after either verdict, including partial changes on failure.
2. Record git rev-parse HEAD for each configured tree and do not move HEAD
   while comparing. Run the same PR IDs against the same HEAD and attachments.
3. For an initial comparison use the Git backend before the legacy backend.
   Multiple Git checks are independent; for independent legacy checks use
   a fresh disposable tree at the same commit for each PR.
4. Save both logs, verify attachment IDs, and inspect git diff in the legacy
   tree. Compare the positive and negative verdicts rather than assuming
   either engine's reported success is proof of correct application.

Start with a small sample (e.g. 293765 and 301399), then try the previously
identified failure cohort. Track differing attachments, mapping errors and
backend errors separately from application failures. A historical verdict
cannot be reproduced precisely without the historical commit and attachment.

## Offline tests

From the repository root:

    python3 -m unittest discover -s tests -v

These tests use temporary Git repositories and mocked Bugzilla responses.
The legacy dispatch test uses a stub PatchSet; it does not exercise patch-ng
itself. There are no live Bugzilla requests. The actual FreeBSD repos and a
large corpus comparison are required to evaluate practical coverage.

Performance has not yet been measured on the full ports/src trees. Creating
an index for each check favors isolation over speed in this first experiment.
