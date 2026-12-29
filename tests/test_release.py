"""Release tooling: transforms applied, licence filled, and the scan blocks what must not ship."""
import json
import subprocess
from pathlib import Path

import pytest

from orchestrator import release

TEMPLATE = """{{PROJECT_NAME}} licence
>>> instructions that must not ship
Copyright (c) {{YEAR}} {{AUTHOR_NAME}}. Contact {{CONTACT}}.
"""
VALUES = {"PROJECT_NAME": "Demo", "YEAR": "2026", "AUTHOR_NAME": "Zyxw Qwerty", "CONTACT": "owner@example.com"}


def _repo(tmp_path: Path, files: dict[str, str]) -> Path:
    src = tmp_path / "src"
    src.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main", str(src)], check=True)
    for k, v in (("user.name", "Zyxw Qwerty"), ("user.email", "zqwerty@example.com")):
        subprocess.run(["git", "-C", str(src), "config", k, v], check=True)
    for rel, text in files.items():
        (src / rel).parent.mkdir(parents=True, exist_ok=True)
        (src / rel).write_text(text)
    (src / ".gitignore").write_text(".env\n")
    subprocess.run(["git", "-C", str(src), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(src), "commit", "-q", "-m", "init"], check=True)
    return src


def _rules(tmp_path: Path, extra: str = "") -> Path:
    p = tmp_path / "release.yaml"
    p.write_text("exclude: [private/]\nreplace:\n  - {from: /opt/projects, to: /opt/projects}\n" + extra)
    return p


def _tpl(tmp_path: Path) -> Path:
    p = tmp_path / "tpl.txt"
    p.write_text(TEMPLATE)
    return p


def test_clean_release_is_ready_licensed_history_free_and_refuses_to_push(tmp_path):
    src = _repo(tmp_path, {"app.py": "ROOT = '/opt/projects/tools'\n", "private/notes.md": "internal\n", ".env": "X=1\n"})
    res = release.build(src, tmp_path / "out", _rules(tmp_path), _tpl(tmp_path), VALUES, env_file=src / ".env", version="0.1")
    assert res.ready and res.findings == [] and res.blockers == []
    assert (res.repo / "app.py").read_text() == "ROOT = '/opt/projects/tools'\n"
    assert not (res.repo / "private").exists() and not (res.repo / ".env").exists()
    lic = (res.repo / "LICENSE").read_text()
    assert ">>>" not in lic and "{{" not in lic and "Zyxw Qwerty" in lic
    log = subprocess.run(["git", "-C", str(res.repo), "log", "--oneline"], capture_output=True, text=True).stdout.splitlines()
    assert len(log) == 1
    bare = tmp_path / "remote.git"
    subprocess.run(["git", "init", "-q", "--bare", str(bare)], check=True)
    push = subprocess.run(["git", "-C", str(res.repo), "push", str(bare), "main"], capture_output=True, text=True)
    assert push.returncode != 0 and "refused" in push.stderr


def test_scan_blocks_env_values_emails_identity_and_keys_without_printing_them(tmp_path):
    secret = "s3cr3tvalue-" + "a1b2c3d4e5f6"
    key = "sk-ant-" + "api03-" + "x" * 30
    src = _repo(tmp_path, {
        "notes.md": f"token is {secret}\nmail me at someone@realmail.org\nok: demo@example.com\nby Zyxw\n",
        "cfg.yaml": f"anthropic: {key}\n",
        ".env": f"LFO_API_TOKEN={secret}\nVLLM_MODEL=Qwen/Qwen2.5-1.5B-Instruct-long-name\n"})
    res = release.build(src, tmp_path / "out", _rules(tmp_path), _tpl(tmp_path), VALUES, env_file=src / ".env")
    rules = {(f.file, f.line, f.rule) for f in res.findings}
    assert ("notes.md", 1, "env-value:LFO_API_TOKEN") in rules
    assert ("notes.md", 2, "email") in rules and not any(f.line == 3 and f.file == "notes.md" for f in res.findings)
    assert ("notes.md", 4, "identity:Zyxw") in rules
    assert ("cfg.yaml", 1, "secret:anthropic-key") in rules
    assert not any("VLLM_MODEL" in f.rule for f in res.findings)  # a model name is not a secret
    assert not res.ready
    report = (res.out_dir / "report.md").read_text() + (res.out_dir / "report.json").read_text()
    assert secret not in report and key not in report and "realmail" not in report


def test_allow_rule_accepts_a_reviewed_finding_in_one_file_only(tmp_path):
    src = _repo(tmp_path, {"words.txt": "zyxw\n", "other.txt": "zyxw\n"})
    res = release.build(src, tmp_path / "out", _rules(tmp_path, "allow:\n  - {rule: identity, file: words.txt}\n"), _tpl(tmp_path), VALUES)
    assert [(f.file, f.rule) for f in res.findings] == [("other.txt", "identity:Zyxw")]


def test_missing_contact_blocks_and_uncommitted_changes_block(tmp_path):
    src = _repo(tmp_path, {"app.py": "x = 1\n"})
    (src / "app.py").write_text("x = 'sk-ant-api03-" + "y" * 30 + "'\n")  # working tree only: HEAD is what ships
    res = release.build(src, tmp_path / "out", _rules(tmp_path), _tpl(tmp_path), {**VALUES, "CONTACT": ""})
    assert not res.ready and res.findings == []
    assert any("contact" in b for b in res.blockers) and any("uncommitted" in b for b in res.blockers)
    assert (res.repo / "app.py").read_text() == "x = 1\n"
    assert json.loads((res.out_dir / "report.json").read_text())["ready"] is False


def test_refuses_to_overwrite_or_to_build_from_a_non_repository(tmp_path):
    src = _repo(tmp_path, {"a.txt": "a\n"})
    out = tmp_path / "out"
    out.mkdir()
    (out / "keep.txt").write_text("earlier release")
    with pytest.raises(FileExistsError):
        release.build(src, out, _rules(tmp_path), _tpl(tmp_path), VALUES)
    assert (out / "keep.txt").read_text() == "earlier release"
    plain = tmp_path / "plain"
    plain.mkdir()
    with pytest.raises(ValueError):
        release.build(plain, tmp_path / "out2", _rules(tmp_path), _tpl(tmp_path), VALUES)


def test_the_public_contact_is_accepted_in_licence_only_and_elsewhere_only_by_an_allow_rule(tmp_path):
    """15 September 2026: the contact was exempt in every file, so the owner's address reached HANDOVER.md in a READY
    release. The owner's rule: name and e-mail on purpose in LICENSE, not baked into everything."""
    addr = "zyxw.qwerty@realmail.org"
    src = _repo(tmp_path, {"config.yaml": f"contact: {addr}\n", "notes.md": f"the contact is {addr}\n"})
    rules = _rules(tmp_path, "allow:\n  - {rule: email, file: config.yaml}\n  - {rule: identity, file: config.yaml}\n")
    res = release.build(src, tmp_path / "out", rules, _tpl(tmp_path), {**VALUES, "CONTACT": addr})
    assert addr in (res.repo / "LICENSE").read_text()
    assert {f.file for f in res.findings} == {"notes.md"} and ("notes.md", 1, "email") in {(f.file, f.line, f.rule) for f in res.findings}
    assert not res.ready


def test_a_released_gitignore_always_lists_env(tmp_path):
    """The development repository tracks .env on purpose, so its .gitignore may not list it; a public copy must, or
    the first `git add -A` after install.sh commits the deployer's secrets."""
    src = _repo(tmp_path, {"app.py": "x = 1\n"})
    (src / ".gitignore").write_text("runs/\n")
    subprocess.run(["git", "-C", str(src), "commit", "-q", "-am", "no .env ignore"], check=True)
    res = release.build(src, tmp_path / "out", _rules(tmp_path), _tpl(tmp_path), VALUES)
    assert ".env" in (res.repo / ".gitignore").read_text().split() and "runs/" in (res.repo / ".gitignore").read_text()
    (tmp_path / "b").mkdir()
    bare = _repo(tmp_path / "b", {"app.py": "x = 1\n"})
    (bare / ".gitignore").unlink()
    subprocess.run(["git", "-C", str(bare), "commit", "-q", "-am", "no gitignore"], check=True)
    res2 = release.build(bare, tmp_path / "out2", _rules(tmp_path), _tpl(tmp_path), VALUES)
    assert (res2.repo / ".gitignore").read_text().split() == [".env"]


def test_a_substitute_rule_ships_another_tracked_file_in_place_and_not_itself(tmp_path):
    src = _repo(tmp_path, {"HANDOVER.md": "private history\n", "docs/release/HANDOVER.md": "public handover, /opt/projects/x\n"})
    rules = _rules(tmp_path, "substitute:\n  - {file: HANDOVER.md, from: docs/release/HANDOVER.md}\n")
    res = release.build(src, tmp_path / "out", rules, _tpl(tmp_path), VALUES)
    assert res.ready, (res.blockers, res.findings)
    assert (res.repo / "HANDOVER.md").read_text() == "public handover, /opt/projects/x\n"  # replacements and the scan still apply
    assert not (res.repo / "docs" / "release" / "HANDOVER.md").exists()
    missing = _rules(tmp_path, "substitute:\n  - {file: HANDOVER.md, from: docs/nope.md}\n")
    res2 = release.build(src, tmp_path / "out2", missing, _tpl(tmp_path), VALUES)
    assert not res2.ready and any("docs/nope.md" in b for b in res2.blockers)


def test_a_replace_rule_that_matches_nothing_blocks_unless_optional(tmp_path):
    """A rewrite that silently stopped matching (the text it targets was edited) would let the old wording ship."""
    src = _repo(tmp_path, {"app.py": "ROOT = '/opt/projects/tools'\n"})
    stale = _rules(tmp_path, "  - {from: no longer here, to: x}\n  - {from: also gone, to: y, optional: true}\n")
    res = release.build(src, tmp_path / "out", stale, _tpl(tmp_path), VALUES)
    assert not res.ready and res.findings == []
    assert [b for b in res.blockers if "matched nothing" in b] == ["replace rule matched nothing (mark it optional: true or remove it): 'no longer here'"]


def test_claude_session_links_and_transcript_paths_are_findings(tmp_path):
    src = _repo(tmp_path, {"notes.md": "see https://claude.ai/code/session_01AbCdEfGhIjKlMnOpQrStUv\n"
                                       "log ~/.claude/projects/-media-x-y/0a1b2c3d-1111-2222-3333-444455556666.jsonl\n"
                                       "the folder ~/.claude/projects holds transcripts\n"})
    res = release.build(src, tmp_path / "out", _rules(tmp_path), _tpl(tmp_path), VALUES)
    assert [(f.line, f.rule) for f in res.findings] == [(1, "session:claude-link"), (2, "session:transcript-path")]


def test_current_openai_key_shapes_are_caught(tmp_path):
    k1 = "sk-proj-" + "Ab1_" * 12
    k2 = "sk-svcacct-" + "Zx9-" * 12
    src = _repo(tmp_path, {"notes.md": f"a {k1}\nb {k2}\n"})
    res = release.build(src, tmp_path / "out", _rules(tmp_path), _tpl(tmp_path), VALUES)
    assert [(f.line, f.rule) for f in res.findings] == [(1, "secret:openai-style-key"), (2, "secret:openai-style-key")]


def test_a_tracked_env_never_enters_a_release(tmp_path):
    """Since 13 September 2026 the development repository tracks .env as the owner's recovery copy. A release must
    still never contain it, even with rules that forget it: the exclusion is in the code, and the scan (which looks
    for .env values) stays behind it. .env.example still ships."""
    fake = lambda c: c * 16 + "-" + c * 15  # built at run time, so this file carries no secret-looking literal
    src = _repo(tmp_path, {"app.py": "print('/opt/projects/hi')\n", ".env.example": "API_TOKEN=\n", "docker/.env": "NESTED_SECRET=" + fake("b") + "\n"})
    (src / ".gitignore").write_text("")
    (src / ".env").write_text("API_TOKEN=" + fake("a") + "\n")
    subprocess.run(["git", "-C", str(src), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(src), "commit", "-q", "-m", "track .env"], check=True)
    assert ".env" in subprocess.run(["git", "-C", str(src), "ls-files"], capture_output=True, text=True).stdout.split()
    res = release.build(src, tmp_path / "out", _rules(tmp_path), _tpl(tmp_path), VALUES, env_file=src / ".env", version="0.1")
    assert res.ready and res.blockers == [] and res.findings == []
    assert not (res.repo / ".env").exists() and not (res.repo / "docker" / ".env").exists() and (res.repo / ".env.example").exists()
    assert release.excluded(".env", []) and release.excluded("docker/.env", []) and not release.excluded(".env.example", [])


def test_the_licence_template_setting_names_its_project_by_placeholder():
    # the owner's licensing project was renamed on 14 September 2026 (its stage and mode changed)
    from orchestrator.settings import BY_KEY
    assert BY_KEY["release.licence_template"].default.startswith("{project:my-licensing}/")
