"""Deterministic AI-tone, anti-disclaimer, and cleanliness checker for Chinese long-form drafts."""

from __future__ import annotations

import math
import re
from typing import Any

CONTRAST_PIVOT_RE = re.compile(
    r"(?:(?:不只是|不是|并非)[^。！？\n]{1,35}?而是|与其说[^。！？\n]{1,35}?不如说)"
)
LONG_PREMODIFIER_RE = re.compile(
    r"(?:(?!的)[\u4e00-\u9fffA-Za-z0-9“”\"《》「」（）()]){21,}的[\u4e00-\u9fffA-Za-z0-9]{2,12}"
)
CLAUSE_OPENER_RE = re.compile(
    r"^(?:[^的]{0,12}?(?:不代表|剪开了|列为|看成|跟着|里面是|指的是|意味着|需要|避免|而是|还是|不是|就是|都是|也是|才是|是))"
)
CONCLUSION_COLON_RE = re.compile(
    r"(?<![说指表写称答问叹道])"
    r"(?:核心是|关键在于|关键是|本质上|本质是|一句话总结|换句话说|结论是|答案是|"
    r"现实是|真相是|换言之|说白了|这意味着|更重要的是|底层逻辑是)"
    r"\s*[：:]"
)
AI_CLICHE_WORDS = [
    "赋能",
    "抓手",
    "全面提升",
    "深度剖析",
    "全方位",
    "颠覆性",
    "里程碑式",
    "降维打击",
    "值得一提的是",
    "总而言之",
    "显而易见",
    "在当今时代",
]
DISCLAIMER_PATTERNS = [
    r"不构成(?:通用)?法律意见",
    r"不构成投资建议",
    r"无法替代[^。！？\n]{0,16}核验",
    r"视具体制度为准",
    r"以实际制度为准",
    r"仅供[^。！？\n]{0,12}参考",
    r"不代表[^。！？\n]{0,12}立场",
]
MACRO_HOOK_RE = re.compile(r"^(?:随着|近年来|近些年|在当今|众所周知|不可否认|伴随)")
CONTROL_LEAK_RE = re.compile(r"(?:来源索引|审校结论|作者待办|待核事项|BeforeConfirmation)")
RAW_URL_RE = re.compile(r"https?://\S+")
RETIRED_FM_KEYS = {"stage", "queue_no", "published_at", "platform_evidence"}


def _strip_frontmatter_and_code(text: str) -> tuple[list[str], str, int]:
    """Strip YAML frontmatter and fenced code blocks; return retired keys, clean body, body start line."""
    lines = text.splitlines()
    retired_found: list[str] = []
    start_idx = 0

    if lines and lines[0].strip() == "---":
        for idx in range(1, len(lines)):
            stripped = lines[idx].strip()
            if stripped == "---":
                fm_lines = lines[1:idx]
                for fm in fm_lines:
                    key = fm.split(":", 1)[0].strip()
                    if key in RETIRED_FM_KEYS:
                        retired_found.append(key)
                start_idx = idx + 1
                break

    body_lines = lines[start_idx:]
    cleaned_lines: list[str] = []
    in_code = False
    for line in body_lines:
        if line.strip().startswith("```"):
            in_code = not in_code
            cleaned_lines.append("")
            continue
        cleaned_lines.append("" if in_code else line)

    return retired_found, "\n".join(cleaned_lines), start_idx + 1


def _find_line_matches(lines: list[str], pattern: re.Pattern[str], base_line: int) -> list[dict[str, Any]]:
    hits: list[dict[str, Any]] = []
    for offset, line in enumerate(lines):
        for match in pattern.finditer(line):
            hits.append(
                {
                    "line": base_line + offset,
                    "match": match.group(0),
                    "context": line.strip()[:120],
                }
            )
    return hits


def _detect_dense_enumeration(lines: list[str], base_line: int) -> list[dict[str, Any]]:
    hits: list[dict[str, Any]] = []
    clause_split_re = re.compile(r"[，。；！？\n]")
    for offset, line in enumerate(lines):
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or stripped.startswith("|"):
            continue
        for clause in clause_split_re.split(stripped):
            if clause.count("、") >= 3:
                hits.append({"line": base_line + offset, "clause": clause[:120]})
    return hits


def _detect_long_premodifiers(lines: list[str], base_line: int) -> list[dict[str, Any]]:
    """Detect >20-char premodifiers before '的' within a single non-list clause fragment."""
    hits: list[dict[str, Any]] = []
    frag_split_re = re.compile(r"[，。；！？：:、\s]+")
    for offset, line in enumerate(lines):
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or stripped.startswith("|"):
            continue
        for raw_frag in frag_split_re.split(stripped):
            frag = raw_frag
            for _ in range(2):
                cleaned = CLAUSE_OPENER_RE.sub("", frag)
                if cleaned == frag:
                    break
                frag = cleaned
            for match in LONG_PREMODIFIER_RE.finditer(frag):
                hits.append(
                    {
                        "line": base_line + offset,
                        "match": match.group(0),
                        "context": stripped[:120],
                    }
                )
    return hits


def _extract_paragraphs(lines: list[str]) -> tuple[list[str], bool]:
    """Extract prose paragraphs and note whether the first block was a lead blockquote."""
    paragraphs: list[str] = []
    buf: list[str] = []
    first_is_quote = False
    buf_is_quote = False

    def flush() -> None:
        nonlocal first_is_quote
        if buf:
            if not paragraphs and buf_is_quote:
                first_is_quote = True
            paragraphs.append("".join(buf))
            buf.clear()

    for line in lines:
        s = line.strip()
        if not s or s.startswith("#") or s.startswith("---") or s.startswith("|") or s.startswith("!["):
            flush()
            buf_is_quote = False
            continue
        if s.startswith("> "):
            if not buf:
                buf_is_quote = True
            s = s[2:].strip()
        buf.append(s)
    flush()
    return paragraphs, first_is_quote


def jev_semantic_probe(sentences: list[str], enabled: bool = False) -> dict[str, Any]:
    """Reserved v2/v3 hook for optional System-One semantic AI-tone probing."""
    if not enabled:
        return {
            "enabled": False,
            "status": "reserved_for_v2_v3",
            "sentence_count": len(sentences),
        }
    raise NotImplementedError("Semantic probe requires explicit v2/v3 activation and JEV_API_KEY.")


def analyze_draft(text: str, path_label: str = "<memory>") -> dict[str, Any]:
    """Analyze a Markdown draft and return structured AI-tone and cleanliness metrics."""
    retired_fm, body, base_line = _strip_frontmatter_and_code(text)
    lines = body.splitlines()
    char_count = len(re.sub(r"\s+", "", body))
    k_chars = max(char_count / 1000.0, 0.2)

    contrast_hits = _find_line_matches(lines, CONTRAST_PIVOT_RE, base_line)
    premodifier_hits = _detect_long_premodifiers(lines, base_line)
    colon_hits = _find_line_matches(lines, CONCLUSION_COLON_RE, base_line)
    enum_hits = _detect_dense_enumeration(lines, base_line)

    cliche_re = re.compile("|".join(re.escape(w) for w in AI_CLICHE_WORDS))
    cliche_hits = _find_line_matches(lines, cliche_re, base_line)

    disclaimer_re = re.compile("|".join(DISCLAIMER_PATTERNS))
    disclaimer_hits = _find_line_matches(lines, disclaimer_re, base_line)

    control_leaks = _find_line_matches(lines, CONTROL_LEAK_RE, base_line)
    raw_urls = _find_line_matches(lines, RAW_URL_RE, base_line)

    paragraphs, first_is_quote = _extract_paragraphs(lines)
    prose_paragraphs = paragraphs[1:] if first_is_quote and len(paragraphs) > 1 else paragraphs
    first_150 = "".join(prose_paragraphs)[:150]
    macro_cliche_open = bool(MACRO_HOOK_RE.match(first_150))

    para_lengths = [len(p) for p in paragraphs]
    longest_uniform_streak = 0
    cur_streak = 0
    for plen in para_lengths:
        if 80 <= plen <= 240:
            cur_streak += 1
            longest_uniform_streak = max(longest_uniform_streak, cur_streak)
        else:
            cur_streak = 0

    sentences = [s.strip() for s in re.split(r"[。！？\n]+", body) if len(s.strip()) >= 4]
    sent_lengths = [len(s) for s in sentences]
    sent_mean = sum(sent_lengths) / len(sent_lengths) if sent_lengths else 0.0
    sent_std = (
        math.sqrt(sum((x - sent_mean) ** 2 for x in sent_lengths) / len(sent_lengths))
        if sent_lengths
        else 0.0
    )

    contrast_rate = round(len(contrast_hits) / k_chars, 2)
    flags: list[str] = []
    if (len(contrast_hits) >= 3 and contrast_rate > 1.5) or len(contrast_hits) >= 6 or contrast_rate > 2.0:
        flags.append("excessive_contrast_pivot")
    if len(premodifier_hits) >= 3:
        flags.append("long_premodifier_overuse")
    if len(colon_hits) >= 2:
        flags.append("conclusion_colon_overuse")
    if len(enum_hits) >= 5 or sum(1 for h in enum_hits if h["clause"].count("、") >= 4) >= 2:
        flags.append("dense_enumeration_overuse")
    if len(cliche_hits) >= 2:
        flags.append("ai_cliche_words")
    if len(disclaimer_hits) >= 2:
        flags.append("disclaimer_overload")
    if macro_cliche_open:
        flags.append("weak_macro_opening")
    if longest_uniform_streak >= 6:
        flags.append("monotonous_paragraph_rhythm")
    if retired_fm or control_leaks or raw_urls:
        flags.append("control_metadata_leak")

    severity_score = (
        (2 if "excessive_contrast_pivot" in flags else 0)
        + (2 if "disclaimer_overload" in flags else 0)
        + (2 if "control_metadata_leak" in flags else 0)
        + (1 if "long_premodifier_overuse" in flags else 0)
        + (1 if "conclusion_colon_overuse" in flags else 0)
        + (1 if "dense_enumeration_overuse" in flags else 0)
        + (1 if "ai_cliche_words" in flags else 0)
        + (1 if "weak_macro_opening" in flags else 0)
        + (1 if "monotonous_paragraph_rhythm" in flags else 0)
    )
    if severity_score >= 4:
        risk_level = "HIGH"
    elif severity_score >= 2:
        risk_level = "MEDIUM"
    else:
        risk_level = "LOW"

    return {
        "file": path_label,
        "char_count": char_count,
        "tone_risk_level": risk_level,
        "severity_score": severity_score,
        "flags": flags,
        "detectors": {
            "contrast_pivot": {
                "count": len(contrast_hits),
                "per_1k_chars": contrast_rate,
                "hits": contrast_hits,
            },
            "long_premodifier": {
                "count": len(premodifier_hits),
                "hits": premodifier_hits,
            },
            "conclusion_colon": {
                "count": len(colon_hits),
                "hits": colon_hits,
            },
            "dense_enumeration": {
                "count": len(enum_hits),
                "hits": enum_hits,
            },
            "ai_cliche": {
                "count": len(cliche_hits),
                "hits": cliche_hits,
            },
            "disclaimer_bloat": {
                "count": len(disclaimer_hits),
                "disclaimer_overload": len(disclaimer_hits) >= 2,
                "hits": disclaimer_hits,
            },
            "cleanliness_guard": {
                "retired_frontmatter_keys": retired_fm,
                "control_leaks": control_leaks,
                "raw_urls_in_body": raw_urls,
            },
        },
        "rhythm_and_hook": {
            "first_150_chars": first_150,
            "macro_cliche_open": macro_cliche_open,
            "paragraph_count": len(paragraphs),
            "paragraph_avg_chars": round(sum(para_lengths) / len(para_lengths), 1) if para_lengths else 0.0,
            "longest_uniform_streak": longest_uniform_streak,
            "sentence_count": len(sentences),
            "sentence_len_mean": round(sent_mean, 1),
            "sentence_len_std": round(sent_std, 1),
        },
        "jev_semantic_probe": jev_semantic_probe(sentences, enabled=False),
    }


def check_draft_tone(draft_markdown: str) -> dict[str, Any]:
    """Run deterministic AI-tone, anti-disclaimer, and cleanliness checks on a draft."""
    return analyze_draft(draft_markdown, path_label="<draft>")


def format_markdown_report(result: dict[str, Any]) -> str:
    """Format analysis JSON into a concise human-readable report."""
    det = result["detectors"]
    rhy = result["rhythm_and_hook"]
    lines = [
        f"# AI-Tone & Cleanliness Report: {result['file']}",
        f"- Char count (no whitespace): `{result['char_count']}` | Risk: **{result['tone_risk_level']}** (score {result['severity_score']})",
        f"- Flags: `{', '.join(result['flags']) if result['flags'] else 'none'}`",
        "",
        "| Check | Hits | Details |",
        "|---|---:|---|",
        f"| contrast_pivot | {det['contrast_pivot']['count']} | {det['contrast_pivot']['per_1k_chars']} per 1k chars |",
        f"| long_premodifier | {det['long_premodifier']['count']} | - |",
        f"| conclusion_colon | {det['conclusion_colon']['count']} | quoted speech exempted |",
        f"| dense_enumeration | {det['dense_enumeration']['count']} | - |",
        f"| ai_cliche | {det['ai_cliche']['count']} | - |",
        f"| disclaimer_bloat | {det['disclaimer_bloat']['count']} | overload={det['disclaimer_bloat']['disclaimer_overload']} |",
        f"| control_leak | {len(det['cleanliness_guard']['retired_frontmatter_keys']) + len(det['cleanliness_guard']['control_leaks']) + len(det['cleanliness_guard']['raw_urls_in_body'])} | retired={det['cleanliness_guard']['retired_frontmatter_keys']} |",
        "",
        f"- Paragraphs: `{rhy['paragraph_count']}` (avg `{rhy['paragraph_avg_chars']}` chars, uniform streak `{rhy['longest_uniform_streak']}`)",
        f"- Sentence length mean / std: `{rhy['sentence_len_mean']}` / `{rhy['sentence_len_std']}`",
        f"- First 150 chars: `{rhy['first_150_chars']}`",
    ]
    return "\n".join(lines)
