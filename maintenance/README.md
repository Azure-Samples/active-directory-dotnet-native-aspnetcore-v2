# Dependency maintenance CLI

Run trusted `maintenance/dependencies.py` with Python 3.10+ and Git from the
repository root. Online commands also need `gh` with read access to public
releases, the repository, and its pull requests. They never push or open PRs.

```
python maintenance/dependencies.py plan --output PLAN
python maintenance/dependencies.py apply --plan PLAN
python maintenance/dependencies.py check --plan PLAN --base BASE_SHA
python maintenance/dependencies.py recheck --plan PLAN --base BASE_SHA
python -m unittest discover -s maintenance -p "test_*.py" -v
```

Keep PLAN outside the candidate checkout. `plan` derives the repository from
`GITHUB_REPOSITORY` (or `--repo OWNER/REPO`); its `base` is the checked-out
HEAD, which must match the repository's default branch tip. JSON `status` is
`update`, `skip` (current or overlapping PR), or `blocked` (exit 1).
`apply` and `check` are offline; run them only for an `update`. `recheck`
repeats candidate validation and refreshes the remote base, release evidence,
and overlap checks immediately before publication. A nonzero exit means stop.

The allowlist covers direct MSAL and Microsoft.Identity.Web package references
in the two desktop/API pairs, including the classic MSBuild namespace and
child `Version` elements. The planner records the current framework/pins for
every project and the latest **listed stable** NuGet registration version,
exact `.nupkg` URL and SHA-256, nonempty `ref`/`lib` DLL asset groups, verified
package source commit, and corresponding published GitHub release. The release
tag must resolve to the commit in the package manifest. Missing evidence is a
block, not a license to pick an older release. Only unchanged or increasing
stable literal pins are supported. Any open PR targeting the default branch
that touches a proposed project (including its prior name on rename) suppresses
the whole candidate, regardless of author or title.

Compatibility is a conservative asset check for the current `net472` and
`net9.0` targets, **not** a substitute for restoring, building, and running
the functional checks on Windows. The updater never edits a runtime, test,
workflow, lockfile, or a non-identity dependency. There are no project
lockfiles in this baseline. If restore requires other checked-in edits, or
if a runtime is dropped, stop and request a separate maintainer-reviewed
migration with release evidence and a sample/test/CI coverage plan.
