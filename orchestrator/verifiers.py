"""Verifier Library v0 (M1): deterministic screeners. Each returns a Verdict; none calls a model.

Screeners only flag (research document 2.5): a failed screener means the output is rejected for THIS attempt and the
cascade may escalate; a passed screener is not proof of correctness. LLM judges arrive with measured 2x2 tables later.
"""

from __future__ import annotations

import json
import re
from typing import Optional
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path


@dataclass
class Verdict:
    name: str
    passed: bool
    reason: str = ""


def nonempty(output: str) -> Verdict:
    return Verdict("nonempty", bool(output.strip()), "" if output.strip() else "empty output")


def no_fences(output: str) -> Verdict:
    ok = "```" not in output
    return Verdict("no_fences", ok, "" if ok else "markdown fences in output")


def json_valid(output: str) -> Verdict:
    try:
        json.loads(output)
        return Verdict("json_valid", True)
    except json.JSONDecodeError as exc:
        return Verdict("json_valid", False, f"invalid JSON: {exc}")


def yaml_valid(output: str) -> Verdict:
    import yaml

    try:
        yaml.safe_load(output)
        return Verdict("yaml_valid", True)
    except yaml.YAMLError as exc:
        return Verdict("yaml_valid", False, f"invalid YAML: {str(exc)[:120]}")


def compose_config(output: str) -> Verdict:
    """The output must be a Compose file, or the body of a `services:` block, that `docker compose config` accepts."""
    import yaml

    try:
        parsed = yaml.safe_load(output)
    except yaml.YAMLError as exc:
        return Verdict("compose_config", False, f"invalid YAML: {str(exc)[:120]}")
    if isinstance(parsed, dict) and "services" in parsed:
        text = output
    else:
        text = "services:\n" + "\n".join("  " + l if l.strip() else l for l in output.splitlines())
    with tempfile.TemporaryDirectory() as d:
        f = Path(d) / "compose.yaml"
        f.write_text(text, encoding="utf-8")
        try:
            r = subprocess.run(["docker", "compose", "-f", str(f), "config", "-q"], capture_output=True, text=True, timeout=60)
        except (FileNotFoundError, subprocess.TimeoutExpired) as exc:
            return Verdict("compose_config", False, f"docker compose unavailable: {exc}")
    return Verdict("compose_config", r.returncode == 0, "" if r.returncode == 0 else r.stderr.strip().splitlines()[-1][:160] if r.stderr.strip() else "compose config failed")


def normalise(output: str) -> str:
    """Deterministic enforcers applied before verification: strip markdown fences and surrounding whitespace.
    Sound (the text inside the fence is the deliverable); the no_fences verifier still reports that fences were emitted."""
    text = output.strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        text = "\n".join(lines).strip()
    return text


def json_keys(keys: list[str], output: str) -> Verdict:
    """The output is one JSON object carrying every named key with a non-empty value (a structural check for
    extraction tasks; it says nothing about whether the values are true)."""
    try:
        obj = json.loads(output)
    except json.JSONDecodeError as exc:
        return Verdict("json_keys", False, f"invalid JSON: {str(exc)[:80]}")
    if not isinstance(obj, dict):
        return Verdict("json_keys", False, "top level is not an object")
    missing = [k for k in keys if k not in obj or obj[k] in (None, "", [], {})]
    return Verdict("json_keys", not missing, "" if not missing else "missing or empty: " + ", ".join(missing))


def json_count(key: str, lo: int, hi: int, output: str) -> Verdict:
    """The JSON object's `key` is a list of lo to hi items. Added after the first M3 audit: the model returned two key
    points where the brief asked for three to five, and the shape check could not see it."""
    try:
        obj = json.loads(output)
    except json.JSONDecodeError as exc:
        return Verdict("json_count", False, f"invalid JSON: {str(exc)[:80]}")
    val = obj.get(key) if isinstance(obj, dict) else None
    if not isinstance(val, list):
        return Verdict("json_count", False, f"{key} is not a list")
    ok = lo <= len(val) <= hi
    return Verdict("json_count", ok, "" if ok else f"{key} has {len(val)} items, wanted {lo} to {hi}")


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()


def title_in_input(output: str, context: Optional[dict]) -> Verdict:
    """The JSON "title" occurs verbatim (ignoring case, punctuation and emoji) in the input the model saw. Added after
    the first M3 audit: invented or mangled titles passed every shape check. Needs the input as context; without it
    the verdict is recorded as skipped rather than guessed."""
    if not context or not context.get("input"):
        return Verdict("title_in_input", True, "skipped: no input context")
    try:
        obj = json.loads(output)
    except json.JSONDecodeError as exc:
        return Verdict("title_in_input", False, f"invalid JSON: {str(exc)[:80]}")
    title = obj.get("title") if isinstance(obj, dict) else None
    if not isinstance(title, str) or not _norm(title):
        return Verdict("title_in_input", False, "no title")
    t = _norm(title)
    if t in _norm(context["input"]):
        return Verdict("title_in_input", True)
    # near-copies pass (a small model drops an emoji or a word); invented titles share few words with any one line
    words = [w for w in t.split() if len(w) >= 3] or t.split()
    best = max((sum(w in ln for w in words) / len(words) for ln in (set(_norm(l).split()) for l in context["input"].splitlines()) if ln), default=0.0)
    need = float(context.get("title_match_min", 0.6))
    ok = best >= need
    return Verdict("title_in_input", ok, "" if ok else f"title shares {best:.0%} of its words with the closest input line (need {need:.0%}): {title[:60]!r}")


_WORDS: Optional[set] = None


def _wordlist() -> set:
    global _WORDS
    if _WORDS is None:
        p = Path(__file__).resolve().parent.parent / "config" / "wordlist-en.txt"
        _WORDS = {ln.strip() for ln in p.read_text(encoding="utf-8").splitlines() if ln and not ln.startswith("#")}
    return _WORDS


def dictionary_rate(output: str, context: Optional[dict]) -> Verdict:
    """At least `dictionary_rate_min` (context, default 0.7) of the alphabetic words of three or more letters are in the
    English word list (config/wordlist-en.txt, derived from the newsletter corpus). A cheap deterministic screen for OCR
    and transcription output: garbage fails, real text passes; it cannot see a wrong but plausible word."""
    tokens = [w for w in re.findall(r"[A-Za-z]+", output) if len(w) >= 3]
    if not tokens:
        return Verdict("dictionary_rate", False, "no words of three or more letters")
    # a capitalised word is taken as a name (Parlophone, Nyasaland, Wesker): the list cannot hold every name, and
    # rejecting correct lines for their names sent six paid corrections to the cloud for nothing on 12 September 2026
    known = sum(1 for w in tokens if w.lower() in _wordlist() or (w[0].isupper() and w[1:].islower()))
    rate = known / len(tokens)
    words = tokens
    need = float((context or {}).get("dictionary_rate_min", 0.7))
    return Verdict("dictionary_rate", rate >= need, "" if rate >= need else f"{rate:.0%} of {len(words)} words are in the dictionary (need {need:.0%})")


def json_urls_in_input(output: str, context: Optional[dict]) -> Verdict:
    """Every URL in the JSON "links" list occurs in the input. Added after the second M3 audit: the local model invented
    plausible URLs when the input had none (the extractor strips tracking links), and nothing caught it."""
    if not context or "input" not in context:
        return Verdict("json_urls_in_input", True, "skipped: no input context")
    try:
        obj = json.loads(output)
    except json.JSONDecodeError as exc:
        return Verdict("json_urls_in_input", False, f"invalid JSON: {str(exc)[:80]}")
    links = obj.get("links") if isinstance(obj, dict) else None
    if links in (None, []):
        return Verdict("json_urls_in_input", True)
    if not isinstance(links, list):
        return Verdict("json_urls_in_input", False, "links is not a list")
    inp = context["input"]
    bad = [str(u) for u in links if str(u).strip() not in inp]
    return Verdict("json_urls_in_input", not bad, "" if not bad else f"{len(bad)} link(s) not in the input, e.g. {bad[0][:60]!r}")


def epub_word_count(path: str) -> int:
    """Words in an EPUB's XHTML text (standard library only: an EPUB is a zip of XHTML files)."""
    import html as _html
    import zipfile
    words = 0
    with zipfile.ZipFile(path) as z:
        for name in z.namelist():
            if name.endswith((".xhtml", ".html", ".htm")):
                t = z.read(name).decode("utf-8", "replace")
                t = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", t, flags=re.S)
                words += len(re.findall(r"[A-Za-z']+", _html.unescape(re.sub(r"<[^>]+>", " ", t))))
    return words


def audio_seconds(path: str) -> float:
    import subprocess
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=nw=1:nk=1", path], capture_output=True, text=True, timeout=60)
    if r.returncode != 0 or not r.stdout.strip():
        raise ValueError(f"ffprobe could not read {path}: {r.stderr.strip()[:120]}")
    return float(r.stdout.strip())


def audio_duration(output: str, context: Optional[dict]) -> Verdict:
    """The narration's length fits the book: seconds within [low, high] of words / wpm * 60. Catches an empty, cut-off or
    runaway narration; it cannot hear mispronunciation. The output is the audio file's path; the input is the e-book."""
    ctx = context or {}
    src = (ctx.get("input_paths") or [None])[0]
    path = output.strip()
    if not path or not Path(path).is_file():
        return Verdict("audio_duration", False, f"no audio file at {path[:80]!r}")
    if not src or not Path(src).is_file():
        return Verdict("audio_duration", True, "skipped: no input e-book in context")
    try:
        secs = audio_seconds(path)
        words = epub_word_count(src) if src.lower().endswith(".epub") else 0
    except (ValueError, OSError) as exc:
        return Verdict("audio_duration", False, str(exc)[:160])
    if words == 0:
        return Verdict("audio_duration", secs > 1, "no word count for this input; only checked that audio exists")
    expected = words / float(ctx.get("narration_wpm", 150)) * 60
    low, high = float(ctx.get("narration_ratio_low", 0.6)), float(ctx.get("narration_ratio_high", 1.6))
    ratio = secs / expected
    ok = low <= ratio <= high
    return Verdict("audio_duration", ok, "" if ok else f"{secs/60:.1f} min of audio for {words} words (expected about {expected/60:.1f} min; ratio {ratio:.2f})")


CONTEXT_VERIFIERS = {"title_in_input": title_in_input, "dictionary_rate": dictionary_rate, "json_urls_in_input": json_urls_in_input, "audio_duration": audio_duration}


def run_verifiers(names: list[str], output: str, context: Optional[dict] = None) -> list[Verdict]:
    out = []
    for n in names:
        if n in CONTEXT_VERIFIERS:
            out.append(CONTEXT_VERIFIERS[n](output, context))
            continue
        if n.startswith("regex:"):
            ok = re.search(n[6:], output) is not None
            out.append(Verdict(n, ok, "" if ok else "pattern not found"))
        elif n.startswith("json_keys:"):
            out.append(json_keys(n[10:].split(","), output))
        elif n.startswith("json_count:"):
            key, lo, hi = n[11:].split(",")
            out.append(json_count(key, int(lo), int(hi), output))
        elif n.startswith("check:"):
            out.append(Verdict(n, True, "declared check recorded; compiled checks arrive with the first structured task type"))
        elif n in REGISTRY:
            out.append(REGISTRY[n](output))
        else:
            out.append(Verdict(n, False, f"unknown verifier {n}"))
    return out


REGISTRY = {"nonempty": nonempty, "no_fences": no_fences, "json_valid": json_valid, "yaml_valid": yaml_valid, "compose_config": compose_config}


def json_drop_keys(text: str, keys: list[str]) -> str:
    """Remove the named keys from a JSON object output; anything that is not a JSON object is returned unchanged.
    A deterministic fix-up (rewrite rule R2): a small model that keeps adding a key the brief forbids is corrected by
    code, and the checks then judge what is left."""
    try:
        obj = json.loads(text)
    except json.JSONDecodeError:
        return text
    if not isinstance(obj, dict):
        return text
    changed = False
    for k in keys:
        if k in obj:
            obj.pop(k); changed = True
    return json.dumps(obj, ensure_ascii=False, indent=2) if changed else text


POSTPROCESS_OPS = {"json_drop_keys": lambda text, step: json_drop_keys(text, list(step.get("keys", [])))}


def postprocess(text: str, steps: list[dict]) -> str:
    """Apply a template's postprocess steps in order; an unknown op is an error, never silently skipped."""
    for st in steps:
        op = st.get("op")
        if op not in POSTPROCESS_OPS:
            raise ValueError(f"unknown postprocess op {op!r}; known {sorted(POSTPROCESS_OPS)}")
        text = POSTPROCESS_OPS[op](text, st)
    return text
