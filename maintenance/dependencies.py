"""Read-only planner and bounded candidate tools for the four executable samples."""

import argparse
import gzip
import hashlib
import http.client
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zipfile


MSAL = "AzureAD/microsoft-authentication-library-for-dotnet"
IDWEB = "AzureAD/microsoft-identity-web"
CLIENT = "Microsoft.Identity.Client"
WEB = "Microsoft.Identity.Web"
PACKAGES = {
    CLIENT: MSAL, CLIENT + ".Desktop": MSAL, CLIENT + ".Extensions.Msal": MSAL,
    WEB: IDWEB, WEB + ".MicrosoftGraph": IDWEB,
}
PROJECTS = {
    f"{chapter}/{project}/{project}.csproj": framework
    for chapter in ("1. Desktop app calls Web API", "2. Web API now calls Microsoft Graph")
    for project, framework in (("TodoListClient", "net472"), ("TodoListService", "net9.0"))
}
NUGET = "https://api.nuget.org"
REG = NUGET + "/v3/registration5-gz-semver2"
STABLE = r"(?:0|[1-9]\d*)(?:\.(?:0|[1-9]\d*)){2,3}"
SHA = r"[0-9a-f]{40}"


class Blocked(ValueError):
    pass


def require(condition, reason):
    if not condition:
        raise Blocked(reason)


def version(v):
    require(isinstance(v, str) and re.fullmatch(STABLE, v), f"unsupported stable pin: {v}")
    parts = tuple(map(int, v.split(".")))
    return parts + (0,) * (4 - len(parts))


def run(*args):
    result = subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=100)
    require(result.returncode == 0, f"{args[0]} {args[1]} failed (exit {result.returncode})")
    return result.stdout


def git(*args):
    return run("git", *args)


def github(route, paginate=False):
    flags = ["--paginate", "--slurp"] if paginate else []
    value = json.loads(run("gh", "api", "--hostname", "github.com", *flags, route))
    return [item for page in value for item in page] if paginate else value


def fetch(url, limit):
    require(url.startswith(NUGET + "/"), "unexpected NuGet host")
    with urllib.request.urlopen(url, timeout=40) as response:
        require(response.geturl().startswith(NUGET + "/"), "unexpected NuGet redirect")
        stream = response
        if response.headers.get("Content-Encoding", "").lower() == "gzip":
            stream = gzip.GzipFile(fileobj=response)
        data = stream.read(limit + 1)
    require(len(data) <= limit, "NuGet evidence exceeds size limit")
    return data


def newest(package, get_json):
    prefix = f"{REG}/{package.lower()}/"
    index = get_json(prefix + "index.json")
    require(len(index["items"]) == index["count"] > 0, "incomplete NuGet registration")
    versions = []
    for page in index["items"]:
        if "items" not in page:
            require(page["@id"].startswith(prefix + "page/"), "unexpected NuGet registration page")
            page = get_json(page["@id"])
        require(len(page["items"]) == page["count"] > 0, "incomplete NuGet registration page")
        for item in page["items"]:
            entry = item["catalogEntry"]
            require(entry["id"].lower() == package.lower(), "mismatched NuGet registration")
            v = entry["version"]
            if "-" in v:
                continue
            require(type(entry["listed"]) is bool, "missing NuGet listing evidence")
            if entry["listed"]:
                version(v)
                versions.append(v)
    require(versions, f"no listed stable release: {package}")
    return max(versions, key=version)


def published(package):
    v = newest(package, lambda url: json.loads(fetch(url, 16_000_000)))
    slug = package.lower()
    url = f"{NUGET}/v3-flatcontainer/{slug}/{v}/{slug}.{v}.nupkg"
    data = fetch(url, 40_000_000)
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        specs = [i for i in archive.infolist() if i.filename.lower() == slug + ".nuspec"]
        require(len(specs) == 1 and specs[0].file_size < 1_000_000, "missing package manifest")
        metadata = ET.fromstring(archive.read(specs[0])).find("{*}metadata")
        require(metadata is not None and
                metadata.findtext("{*}id", "").lower() == slug and
                metadata.findtext("{*}version") == v, "package identity differs from registration")
        origin = metadata.find("{*}repository")
        repo = PACKAGES[package]
        require(origin is not None and origin.get("type") == "git" and
                origin.get("url", "").rstrip("/").removesuffix(".git").lower() ==
                f"https://github.com/{repo}".lower(), f"unverified package repository: {package}")
        commit = origin.get("commit", "")
        require(re.fullmatch(SHA, commit), f"missing source commit: {package}")
        frameworks = sorted({m[1].lower() for i in archive.infolist() if i.file_size > 0
                             and (m := re.fullmatch(r"(?:ref|lib)/([^/]+)/[^/]+\.dll", i.filename, re.I))})
    release = github(f"repos/{repo}/releases/tags/{v}")
    require(release["tag_name"] == v and release["draft"] is False and
            release["prerelease"] is False and release["published_at"], "not a published stable release")
    tag = github(f"repos/{repo}/git/ref/tags/{v}")["object"]
    if tag["type"] == "tag" and re.fullmatch(SHA, tag["sha"]):
        tag = github(f"repos/{repo}/git/tags/{tag['sha']}")["object"]
    require(tag["type"] == "commit" and tag["sha"] == commit,
            f"release tag differs from package source commit: {package}")
    return {"version": v, "url": url, "sha256": hashlib.sha256(data).hexdigest(),
            "release": f"https://github.com/{repo}/releases/tag/{v}", "commit": commit,
            "frameworks": frameworks}


def compatible(target, assets):
    if "netstandard2.0" in assets:
        return True
    if target == "net472":
        return any(x in assets for x in ("net45", "net451", "net452", "net46", "net461",
                                          "net462", "net47", "net471", "net472"))
    return target == "net9.0" and any(x in assets for x in (
        "netstandard2.1", "net5.0", "net6.0", "net7.0", "net8.0", "net9.0"))


def inventory(data, path):
    root = ET.fromstring(data)
    properties = root.findall("{*}PropertyGroup")
    tfms = [(x.tag.split("}")[-1], x.text) for group in properties for x in group
            if x.tag.split("}")[-1] in ("TargetFramework", "TargetFrameworks", "TargetFrameworkVersion")]
    target = PROJECTS[path]
    allowed = [[("TargetFramework", target)]]
    if target == "net472":
        allowed.append([("TargetFrameworkVersion", "v4.7.2")])
    require(tfms in allowed, f"runtime policy changed: {path}")
    result = {}
    for group in root.iter():
        for node in group.findall("{*}PackageReference"):
            package = node.get("Include") or node.get("Update") or ""
            if not package.lower().startswith("microsoft.identity"):
                continue
            require(package in PACKAGES and group in root.findall("{*}ItemGroup")
                    and not group.attrib and set(node.attrib) <= {"Include", "Version"}
                    and node.get("Include") == package, f"unsupported identity reference: {package}")
            children = list(node)
            if "Version" in node.attrib:
                require(not children, f"ambiguous pin: {package}")
                pin = node.get("Version")
            else:
                require(len(children) == 1 and children[0].tag.split("}")[-1] == "Version"
                        and not children[0].attrib and not list(children[0]), f"not a literal pin: {package}")
                pin = children[0].text
            version(pin)
            require(package not in result, f"duplicate identity reference: {package}")
            result[package] = pin
    require(result, f"no direct identity references: {path}")
    return result


def baseline(base):
    require(re.fullmatch(SHA, base), "expected a full base commit SHA")
    return {path: git("show", f"{base}:{path}") for path in PROJECTS}


def remote_base(repo):
    require(re.fullmatch(r"[a-zA-Z0-9_.-]+/[a-zA-Z0-9_.-]+", repo or ""), "invalid repository")
    branch = github(f"repos/{repo}")["default_branch"]
    sha = github(f"repos/{repo}/git/ref/heads/{urllib.parse.quote(branch, safe='/')}")["object"]["sha"]
    return branch, sha


def overlaps(repo, branch, paths):
    pulls = github(f"repos/{repo}/pulls?state=open&base={urllib.parse.quote(branch, safe='')}&per_page=100",
                   paginate=True)
    matches = []
    for pr in pulls:
        route = f"repos/{repo}/pulls/{int(pr['number'])}"
        detail = github(route)
        require(detail["head"]["sha"] == pr["head"]["sha"], "PR changed during overlap check")
        files = github(route + "/files?per_page=100", paginate=True)
        require(len(files) == detail["changed_files"] and len(files) <= 3000, "incomplete PR file list")
        if any(f["filename"] in paths or f.get("previous_filename") in paths for f in files):
            matches.append(pr["number"])
    return sorted(matches)


def changes_for(contents, evidence):
    changes = []
    for path in sorted(contents):
        for package, old in sorted(inventory(contents[path], path).items()):
            item = evidence[package]
            new = item["version"]
            require(version(new) >= version(old), f"feed would downgrade {package} in {path}")
            require(compatible(PROJECTS[path], item["frameworks"]),
                    f"{package} {new}: no supported asset for {PROJECTS[path]}; "
                    "runtime migration needs documented release evidence and separate maintainer review")
            if version(new) > version(old):
                changes.append({"path": path, "package": package, "old": old, "new": new})
    return changes


def make_plan(base, repo, contents, get_evidence=published, get_base=remote_base, get_overlap=overlaps):
    branch, tip = get_base(repo)
    require(base == tip, "trusted base is not the remote default branch tip")
    projects = {path: {"framework": PROJECTS[path], "pins": inventory(data, path)}
                for path, data in contents.items()}
    names = {p for item in projects.values() for p in item["pins"]}
    evidence = {p: get_evidence(p) for p in sorted(names)}
    changes = changes_for(contents, evidence)
    prs = get_overlap(repo, branch, {c["path"] for c in changes}) if changes else []
    require((branch, tip) == get_base(repo), "default branch changed during planning")
    reason = "overlap" if prs else ("updates available" if changes else "current")
    return {"schema": 1, "repo": repo, "branch": branch, "base": base,
            "status": "update" if changes and not prs else "skip", "reason": reason,
            "projects": projects, "evidence": evidence, "changes": changes, "overlap": prs}


def validated(plan, base):
    require(plan["schema"] == 1 and plan["status"] == "update" and not plan["overlap"]
            and plan["base"] == base, "not an update plan for the trusted base")
    contents = baseline(base)
    changes = changes_for(contents, plan["evidence"])
    require(changes and changes == plan["changes"], "candidate instructions differ from inventory/evidence")
    return contents, changes


def pattern(package):
    name = re.escape(package.encode())
    return re.compile(rb'(<PackageReference\s+Include="' + name +
                      rb'"(?:\s+Version="|>\s*<Version>))(' + STABLE.encode() +
                      rb')("(?=\s*/>)|</Version>(?=\s*</PackageReference>))')


def normalize(data):
    return data.replace(b"\r\n", b"\n")


def selected(changes):
    return {change["path"] for change in changes}


def apply(plan):
    base = git("rev-parse", "HEAD").decode().strip()
    originals, changes = validated(plan, base)
    outputs = {}
    for path in sorted(selected(changes)):
        file = Path(path)
        require(not file.is_symlink() and file.resolve() == Path.cwd() / file,
                f"not a regular checkout path: {path}")
        data = file.read_bytes()
        require(normalize(data) == normalize(originals[path]), f"sample differs from base: {path}")
        for c in (c for c in changes if c["path"] == path):
            def replace(m):
                require(m[2].decode() == c["old"], "old version differs")
                return m[1] + c["new"].encode() + m[3]
            data, n = pattern(c["package"]).subn(replace, data)
            require(n == 1, "pin location is ambiguous or unsupported")
        outputs[file] = data
    for file, data in outputs.items():
        file.write_bytes(data)


def validate_bytes(path, old, candidate, changes):
    old_pins = inventory(old, path)
    new_pins = inventory(candidate, path)
    expected = dict(old_pins)
    for c in changes:
        expected[c["package"]] = c["new"]
    require(new_pins == expected, f"candidate package versions differ: {path}")
    # Mask approved version bytes in each input independently, not by running apply.
    def masked(data, pins):
        for c in changes:
            match, *rest = pattern(c["package"]).finditer(data)
            require(not rest and match[2].decode() == pins[c["package"]], "ambiguous candidate pin")
            data = data[:match.start(2)] + b"__PIN__" + data[match.end(2):]
        return normalize(data)
    require(masked(old, old_pins) == masked(candidate, new_pins), f"non-version edit: {path}")


def check(plan, base):
    originals, changes = validated(plan, base)
    expected = selected(changes)
    require(not git("ls-files", "--others", "--exclude-standard", "-z"), "untracked candidate files")
    require(not (git("diff", "--cached", "--name-only", "-z", base, "--") and
                 git("diff", "--name-only", "-z", "--")), "mixed staged and unstaged candidate")
    # Inspect the effective tree versus base, including already-committed changes.
    raw = git("diff", "--raw", "--no-renames", "--no-ext-diff", "--no-textconv", "-z", base, "--")
    fields = raw.split(b"\0")[:-1]
    paths = set()
    for info, pathname in zip(fields[::2], fields[1::2]):
        mode, newmode, _, _, status = info.split()
        path = pathname.decode("utf-8")
        require(mode == b":100644" and newmode == b"100644" and status == b"M"
                and path in expected, f"out-of-policy candidate change: {path}")
        paths.add(path)
    require(paths == expected, "candidate file set does not equal the plan")
    for path in paths:
        file = Path(path)
        require(not file.is_symlink() and file.resolve() == Path.cwd() / file, "symlink in candidate path")
        validate_bytes(path, originals[path], file.read_bytes(), [c for c in changes if c["path"] == path])


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    subs = parser.add_subparsers(dest="command", required=True)
    planner = subs.add_parser("plan")
    planner.add_argument("--output", type=Path, required=True)
    planner.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY"))
    for name in ("apply", "check", "recheck"):
        sub = subs.add_parser(name)
        sub.add_argument("--plan", type=Path, required=True)
        if name != "apply":
            sub.add_argument("--base", required=True)
        if name == "recheck":
            sub.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY"))
    args = parser.parse_args(argv)
    if args.command == "plan":
        result = {"schema": 1, "status": "blocked", "repo": args.repo}
    try:
        require(Path.cwd().resolve() == Path(git("rev-parse", "--show-toplevel").decode().strip()).resolve(),
                "run from the candidate repository root")
        if args.command == "plan":
            base = git("rev-parse", "HEAD").decode().strip()
            result["base"] = base
            result = make_plan(base, args.repo, baseline(base))
        else:
            plan = json.loads(args.plan.read_text(encoding="utf-8"))
            if args.command == "apply":
                apply(plan)
            else:
                check(plan, args.base)
                if args.command == "recheck":
                    require(args.repo == plan["repo"], "publication repository differs from plan")
                    require(make_plan(args.base, args.repo, baseline(args.base)) == plan,
                            "publication recheck differs from plan; stop")
    except (ValueError, KeyError, TypeError, AttributeError, IndexError, OSError, EOFError,
            http.client.HTTPException, subprocess.SubprocessError, ET.ParseError, zipfile.BadZipFile) as exc:
        if args.command != "plan":
            print(f"blocked: {exc}", file=sys.stderr)
            return 1
        result["reason"] = str(exc)
    if args.command == "plan":
        args.output.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        print(f"{result['status']}: {result['reason']}")
        return int(result["status"] == "blocked")
    print(f"{args.command}: passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
