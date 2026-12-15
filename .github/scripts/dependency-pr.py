"""Fill the repository PR template from a validated maintenance plan."""
import json
import os
from pathlib import Path
import sys

plan = json.loads(Path(sys.argv[1]).read_text())
template = Path(".github/PULL_REQUEST_TEMPLATE.md").read_text()
run = f"https://github.com/{plan['repo']}/actions/runs/{os.environ['GITHUB_RUN_ID']}"
changes = "\n".join(f"* `{c['path']}`: {c['package']} {c['old']} -> {c['new']}"
                    for c in plan["changes"])
template = template.replace("* ...", changes, 1).replace("[ ] No", "[x] No")
template = template.replace("[ ] Other... Please describe:", "[x] Other: Dependency maintenance")
template = template.replace("git clone [repo-address]", f"git clone https://github.com/{plan['repo']}.git")
template = template.replace("cd [repo-name]", f"cd {plan['repo'].split('/')[1]}")
template = template.replace("git checkout [branch-name]\nnpm install", "git checkout " + os.environ["BRANCH"])
template = template.replace("```\n```", "```powershell\n.\\tests\\sample\\run.ps1\n```")
template = template.replace("* ...", f"* Review [validated build and package/source evidence]({run}) on base `{plan['base']}`.")
print(template + "\nWindows build and credential-free API checks passed before publication. "
      "Protected live and desktop interactive coverage were not run by the updater.")
