"""Release tooling: build a sanitised, licensed copy of this repository for publication. It never publishes.

Why it exists: the owner's rule is that nothing goes on an internet host without a sanitised, licensed version
first (/opt/projects/CLAUDE.md §6). The development repository carries machine paths, the owner's tool inventory
and session history, and its own history can never be scrubbed by editing files. So a release is a fresh
repository with one commit, built from the tracked files of HEAD, never from the working tree (untracked files and
`runs/` cannot leak by construction; `.env`, which the development repository tracks as the owner's recovery copy since
13 September 2026, is left out by the code whatever the rules say, and the scan for .env values stays behind that).

The design is deliberately two-sided:
  - transforms are simple and deterministic (exclude paths, substitute a file with another tracked file, literal
    replacements that block the release when they stop matching, fill the licence, list .env in .gitignore);
  - the scan is strict and blocks the release. It does not try to be clever about what is safe: anything that
    looks like a secret, a value from `.env`, a machine path, the host name, the login name, the git identity, a
    tailnet address or an e-mail address outside an allowlist is a finding, and the release is NOT READY until
    the rules in config/release.yaml say otherwise. Findings name the file, line and rule, never the secret.

The built repository gets a pre-push hook that refuses, so pushing is a deliberate act by the owner.
"""
from __future__ import annotations

import fnmatch
import getpass
import json
import re
import socket
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

import yaml

SECRET_PATTERNS = {
    "anthropic-key": r"sk-ant-[A-Za-z0-9_-]{16,}",
    "openai-style-key": r"\bsk-(?:proj-|svcacct-|admin-)?[A-Za-z0-9_-]{32,}",
    "github-token": r"\b(ghp|gho|ghs|ghu)_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}",
    "aws-access-key": r"\bAKIA[0-9A-Z]{16}\b",
    "private-key": r"-----BEGIN [A-Z ]*PRIVATE KEY-----",
    "slack-token": r"\bxox[abprs]-[A-Za-z0-9-]{10,}",
    "jwt": r"\beyJ[A-Za-z0-9_-]{16,}\.[A-Za-z0-9_-]{16,}\.[A-Za-z0-9_-]{8,}",
    "assigned-secret": r"(?i)\b[A-Z0-9_]*(password|secret|token|api_key)[A-Z0-9_]*\s*[:=]\s*['\"]?[A-Za-z0-9/+_\-]{20,}",
}
# Records of the owner's AI sessions: a link opens the conversation, a transcript path names a project folder on the machine.
# A bare mention of the transcripts folder (~/.claude/projects) is documentation, not a record, and is not matched.
SESSION_PATTERNS = {
    "claude-link": r"claude\.ai/code/session_[A-Za-z0-9]+",
    "transcript-path": r"\.claude[A-Za-z-]*/projects/-[^/\s`'\"]+/",
}
EMAIL = r"\b[A-Za-z0-9._%+-]+@([A-Za-z0-9-]+\.)+[A-Za-z]{2,}\b"
TAILNET_IP = r"\b100\.(6[4-9]|[7-9][0-9]|1[01][0-9]|12[0-7])\.[0-9]{1,3}\.[0-9]{1,3}\b"
SECRETISH_ENV_KEY = re.compile(r"KEY|TOKEN|SECRET|PASSWORD|PASS|SALT|AUTH", re.I)


@dataclass
class Finding:
    """One scan hit: file, line and rule. The matched text is deliberately not kept."""
    file: str
    line: int
    rule: str

    def __str__(self) -> str:
        return f"{self.file}:{self.line}  {self.rule}"


@dataclass
class ReleaseResult:
    """Where the release was built, whether it is ready, and why not."""
    out_dir: Path
    repo: Path
    ready: bool
    findings: list = field(default_factory=list)
    blockers: list = field(default_factory=list)
    files: int = 0


def load_rules(path: Path) -> dict:
    """config/release.yaml: exclude (globs), substitute (file shipped from another tracked file), replace (literal
    from/to, optional `files` glob and `optional: true`), allow (rule + file glob), allow_email_domains, forbid_terms."""
    rules = (yaml.safe_load(path.read_text()) if path.exists() else None) or {}
    rules.setdefault("exclude", [])
    rules.setdefault("substitute", [])
    rules.setdefault("replace", [])
    rules.setdefault("allow", [])
    rules.setdefault("allow_email_domains", ["example.com", "example.org", "example.net"])
    rules.setdefault("forbid_terms", [])
    return rules


def tracked_files(src: Path) -> list[str]:
    """The paths git tracks in the source repository; untracked files can never enter a release."""
    out = subprocess.run(["git", "-C", str(src), "ls-files", "-z"], capture_output=True, check=True)
    return [p for p in out.stdout.decode().split("\0") if p]


NEVER_RELEASED = (".env",)  # file names left out at any depth, whatever config/release.yaml says


def excluded(rel: str, patterns: list[str]) -> bool:
    """Whether a tracked path is never released (a .env at any depth: the development repository tracks the owner's
    secrets as a recovery copy) or matches one of the release rules' exclude globs or folder prefixes."""
    if rel.rsplit("/", 1)[-1] in NEVER_RELEASED:
        return True
    return any(fnmatch.fnmatch(rel, p) or rel.startswith(p.rstrip("/") + "/") for p in patterns)


def env_secret_values(env_file: Path) -> dict[str, str]:
    """Values from .env that must never appear in a release: every secret-looking key, plus any long value.
    Short or boolean-like values (ports, 'true', a time zone) would flag half the repository and are skipped."""
    vals = {}
    if not env_file.exists():
        return vals
    for raw in env_file.read_text().splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        v = v.strip().strip("'\"")
        # A secret-looking key, or a URL carrying credentials (scheme://user:pass@host). Model names, paths and ports are not secrets.
        if len(v) >= 8 and (SECRETISH_ENV_KEY.search(k) or re.search(r"://[^/\s:@]+:[^/\s@]+@", v)):
            vals[k.strip()] = v
    return vals


def identity_terms(src: Path) -> list[str]:
    """Words that identify this machine or its owner, discovered rather than written into a tracked file."""
    terms = {getpass.getuser(), socket.gethostname(), str(Path.home())}
    name = subprocess.run(["git", "-C", str(src), "config", "user.name"], capture_output=True, text=True).stdout.strip()
    email = subprocess.run(["git", "-C", str(src), "config", "user.email"], capture_output=True, text=True).stdout.strip()
    terms.update([name, *name.split()])
    if email:  # the address and its local part; a provider domain ("github", "users") is not an identity
        terms.update([email, email.split("@")[0]])
    return sorted(t for t in terms if t and len(t) >= 4)


def _allowed(hit: str, rel: str, allow: list[dict]) -> bool:
    """An allow entry names a rule ("email") or a rule with its detail ("secret:jwt"); the file glob defaults to every file."""
    return any((hit == a.get("rule") or hit.startswith(str(a.get("rule")) + ":")) and fnmatch.fnmatch(rel, a.get("file", "*")) for a in allow)


def scan_text(rel: str, text: str, rules: dict, env_values: dict[str, str], terms: list[str], public: tuple = ()) -> list[Finding]:
    """Every line checked against every rule; one finding per line per rule. Never includes the matched text.
    `public` holds values the owner declared public (the licence contact): an e-mail equal to one is not a finding."""
    found = []
    public_l = {p.lower() for p in public if p}
    domains = [d.lower() for d in rules["allow_email_domains"]]
    # Whole words only: a host named after a common word must not flag every longer word containing it.
    term_res = [(t, re.compile(r"(?<![A-Za-z0-9])" + re.escape(t) + r"(?![A-Za-z0-9])", re.I)) for t in terms + list(rules["forbid_terms"])]
    for n, line in enumerate(text.splitlines(), 1):
        for pub in public_l:  # a declared public value is not scanned at all, so the name inside the address is not an identity finding
            line = re.sub(re.escape(pub), " ", line, flags=re.I)
        hits = []
        for name, pat in SECRET_PATTERNS.items():
            if re.search(pat, line):
                hits.append(f"secret:{name}")
        for name, pat in SESSION_PATTERNS.items():
            if re.search(pat, line):
                hits.append(f"session:{name}")
        for key, val in env_values.items():
            if val in line:
                hits.append(f"env-value:{key}")
        for m in re.finditer(EMAIL, line):
            dom = m.group(0).split("@", 1)[1].lower()
            if not any(dom == d or dom.endswith("." + d) for d in domains):
                hits.append("email")
        if re.search(TAILNET_IP, line) or ".ts.net" in line:
            hits.append("tailnet")
        for t, rx in term_res:
            if rx.search(line):
                hits.append(f"identity:{t}" if t in terms else f"term:{t}")
        for h in dict.fromkeys(hits):
            if not _allowed(h, rel, rules["allow"]):
                found.append(Finding(rel, n, h))
    return found


def fill_licence(template: str, values: dict[str, str]) -> tuple[str, list[str]]:
    """The my-licensing project's template: four {{PLACEHOLDERS}} and a >>> instruction block that must not ship."""
    text = "\n".join(l for l in template.splitlines() if not l.startswith(">>>")) + "\n"
    missing = []
    for key in ("PROJECT_NAME", "YEAR", "AUTHOR_NAME", "CONTACT"):
        v = (values.get(key) or "").strip()
        if not v:
            missing.append(key)
            continue
        text = text.replace("{{" + key + "}}", v)
    if re.search(r"\{\{[A-Z_]+\}\}", text) and not missing:
        missing.append("unknown placeholder left in the template")
    return text, missing


def ensure_env_ignored(gitignore: Path) -> None:
    """A released .gitignore always lists .env. The development repository tracks .env on purpose and so need not
    ignore it; a public copy that did not would let the deployer's first `git add -A` after install.sh commit secrets."""
    text = gitignore.read_text() if gitignore.exists() else ""
    if ".env" in (line.strip() for line in text.splitlines()):
        return
    gitignore.write_text(text + ("" if not text or text.endswith("\n") else "\n") + ".env\n")


PRE_PUSH = """#!/bin/sh
# Installed by `lfo release build`. Publishing is the owner's decision; remove this hook deliberately to push.
echo "refused: this release copy has not been approved for publication (remove .git/hooks/pre-push to push)" >&2
exit 1
"""


def build(src: Path, out_dir: Path, rules_path: Path, licence_template: Optional[Path], licence_values: dict[str, str],
          env_file: Optional[Path] = None, version: str = "") -> ReleaseResult:
    """Build the release under out_dir/repo and write out_dir/report.md and report.json. Refuses a non-empty out_dir."""
    out_dir = out_dir.resolve()
    if out_dir.exists() and any(out_dir.iterdir()):
        raise FileExistsError(f"{out_dir} is not empty; a release never overwrites an earlier one")
    if subprocess.run(["git", "-C", str(src), "rev-parse", "--git-dir"], capture_output=True).returncode != 0:
        raise ValueError(f"{src} is not a git repository; a release is built from tracked files only")
    rules = load_rules(rules_path)
    repo = out_dir / "repo"
    repo.mkdir(parents=True)
    head = subprocess.run(["git", "-C", str(src), "rev-parse", "--short", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()
    dirty = subprocess.run(["git", "-C", str(src), "status", "--porcelain", "--untracked-files=no"], capture_output=True, text=True).stdout.strip()
    blockers = []
    if dirty:
        blockers.append("the source has uncommitted changes to tracked files; the release is built from HEAD, so commit first")
    env_values = env_secret_values(env_file) if env_file else {}
    # The licence contact is public in LICENSE only (its scan below allows it). Everywhere else it is scanned like any
    # other address, so it cannot spread into documents unnoticed; a reviewed allow rule accepts it in a named file.
    terms = identity_terms(src)
    findings: list[Finding] = []
    count = 0
    tracked = tracked_files(src)
    # substitute: the file at `file` is shipped with the content of the tracked file `from`, which never ships itself.
    subs = {s["file"]: s["from"] for s in rules["substitute"]}
    for target, source in subs.items():
        if source not in tracked:
            blockers.append(f"substitute rule for {target}: {source} is not a tracked file")
    shipped = [(rel, subs.get(rel, rel)) for rel in tracked
               if rel not in subs.values() and (rel in subs or not excluded(rel, rules["exclude"]))]
    shipped += [(t, s) for t, s in subs.items() if t not in tracked and s in tracked]
    replace_hits = [0] * len(rules["replace"])
    for rel, source in shipped:
        blob = subprocess.run(["git", "-C", str(src), "show", f"HEAD:{source}"], capture_output=True)
        if blob.returncode != 0:  # tracked but deleted in the working tree only, or a missing substitute (a blocker above)
            continue
        data = blob.stdout
        dest = repo / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            dest.write_bytes(data)
            findings.extend(scan_text(rel, data.decode("latin-1"), rules, env_values, terms))
            count += 1
            continue
        for i, r in enumerate(rules["replace"]):
            if fnmatch.fnmatch(rel, r.get("files", "*")) and r["from"] in text:
                replace_hits[i] += 1
                text = text.replace(r["from"], r["to"])
        dest.write_text(text)
        mode = int(subprocess.run(["git", "-C", str(src), "ls-files", "-s", source], capture_output=True, text=True).stdout.split()[0], 8)
        dest.chmod(mode & 0o777)
        findings.extend(scan_text(rel, text, rules, env_values, terms))
        count += 1
    for r, hits in zip(rules["replace"], replace_hits):
        # A rewrite that stopped matching means the text it guarded was edited, and the new wording ships unreviewed.
        if not hits and not r.get("optional"):
            blockers.append(f"replace rule matched nothing (mark it optional: true or remove it): {r['from']!r}")
    ensure_env_ignored(repo / ".gitignore")
    if licence_template and licence_template.exists():
        lic, missing = fill_licence(licence_template.read_text(), licence_values)
        (repo / "LICENSE").write_text(lic)
        # The licence names the author and a contact on purpose; everything else is still scanned.
        findings.extend(scan_text("LICENSE", lic, {**rules, "allow": rules["allow"] + [{"rule": "email", "file": "LICENSE"}, {"rule": "identity", "file": "LICENSE"}]}, env_values, terms))
        if missing:
            blockers.append("LICENSE is incomplete; set " + ", ".join(f"release.licence.{m.lower()}" for m in missing))
    else:
        blockers.append("no licence template found; set release.licence_template to the my-licensing project's template")
    subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True)
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
    author = licence_values.get("AUTHOR_NAME") or "release"
    subprocess.run(["git", "-C", str(repo), "-c", f"user.name={author}", "-c", "user.email=release@example.invalid",
                    "commit", "-q", "-m", f"Release {version or head} (sanitised copy of {head})"], check=True)
    hook = repo / ".git" / "hooks" / "pre-push"
    hook.write_text(PRE_PUSH)
    hook.chmod(0o755)
    ready = not findings and not blockers
    res = ReleaseResult(out_dir, repo, ready, findings, blockers, count)
    write_report(res, head, version)
    return res


def write_report(res: ReleaseResult, head: str, version: str) -> None:
    """report.md (for a person) and report.json (for scripts) beside the built repository; findings name file, line and rule only."""
    status = "READY for the owner's review" if res.ready else "NOT READY"
    lines = [f"# Release report: {version or head}", "", f"**Status:** {status}", "",
             f"Built from commit {head}; {res.files} files; repository at `repo/` with one commit and a pre-push hook that refuses.", ""]
    if res.blockers:
        lines += ["## Blockers", ""] + [f"- {b}" for b in res.blockers] + [""]
    if res.findings:
        by_rule: dict[str, int] = {}
        for f in res.findings:
            by_rule[f.rule] = by_rule.get(f.rule, 0) + 1
        lines += ["## Findings by rule", "", "| Rule | Lines |", "|---|---|"] + [f"| {k} | {v} |" for k, v in sorted(by_rule.items())] + [""]
        lines += ["## Findings", "", "Each is a file, a line and the rule that matched. The matched text is never printed.", ""]
        lines += [f"- `{f}`" for f in res.findings] + [""]
    lines += ["## What a reviewer still does", "", "- Read the diff of anything the rules changed.",
              "- Run the rookie test on the copy: `bin/rookie-test.sh <out>/repo`.", "- Decide whether to publish. This tool never does."]
    (res.out_dir / "report.md").write_text("\n".join(lines) + "\n")
    (res.out_dir / "report.json").write_text(json.dumps({"ready": res.ready, "head": head, "version": version, "files": res.files,
                                                          "blockers": res.blockers, "findings": [f.__dict__ for f in res.findings]}, indent=1))
