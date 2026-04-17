"""Conversation title generation helpers."""

from __future__ import annotations

import re
from difflib import SequenceMatcher
from typing import Any, Callable

from .config import AppConfig
from .text_utils import STOP_WORDS, is_meaningful_tag_candidate, normalize_tag_candidate, prompt_token_set


UNTITLED_CHAT = 'Untitled Chat'
TITLE_STOPWORDS = {
    'a', 'an', 'and', 'as', 'at', 'by', 'for', 'from', 'in', 'into', 'of', 'on', 'or', 'the', 'to', 'vs', 'with',
    'con', 'da', 'de', 'dei', 'del', 'della', 'delle', 'di', 'e', 'ed', 'gli', 'i', 'il', 'la', 'le', 'lo', 'ma',
    'o', 'per', 'su', 'tra', 'un', 'una', 'uno'
}
TITLE_ACRONYM_MAP = {
    'ai': 'AI', 'api': 'API', 'cli': 'CLI', 'csv': 'CSV', 'css': 'CSS', 'c#': 'C#', '.net': '.NET',
    'gpu': 'GPU', 'html': 'HTML', 'json': 'JSON', 'llm': 'LLM', 'ml': 'ML', 'ocr': 'OCR', 'pdf': 'PDF',
    'pkm': 'PKM', 'sql': 'SQL', 'ui': 'UI', 'ux': 'UX', 'vs': 'VS', 'wsl': 'WSL',
}
TITLE_PREFIX_PATTERNS = (
    r'^(how can i|how do i|can you|could you|would you|please)\s+',
    r'^(i need to|i want to|i have to|help me)\s+',
    r'^(what is|what are|which is|which are)\s+',
    r'^(tell me|show me|give me|explain me|explain|describe|summarize|perform)\s+',
    r'^(come posso|come faccio a|puoi|potresti|per favore)\s+',
    r'^(dimmi|spiega|descrivi|riassumi|traduci|mostrami|fammi vedere)\s+',
)
GENERIC_SYNTHETIC_TITLES = {
    'main colors',
    'main terms',
    'mins estimated',
    'estimated time',
    'practical blueprints',
}
GENERIC_TITLE_FILLER_WORDS = {
    'main', 'mins', 'estimated', 'time', 'read', 'overview', 'summary', 'quick', 'basic', 'general',
}
GENERIC_SYNTHETIC_TITLE_PATTERNS = (
    r'^main\s+\w+$',
    r'^\d+\s*mins?\s+estimated$',
    r'^estimated\s+time$',
)
CODE_SYMBOL_PATTERNS = (
    r'\bfn\s+([a-zA-Z_][a-zA-Z0-9_]*)',
    r'\bdef\s+([a-zA-Z_][a-zA-Z0-9_]*)',
    r'\bfunction\s+([a-zA-Z_][a-zA-Z0-9_]*)',
    r'\bclass\s+([a-zA-Z_][a-zA-Z0-9_]*)',
    r'\b([a-zA-Z_][a-zA-Z0-9_]*)\s*\(',
)

PhraseExtractor = Callable[[str, AppConfig], list[str]]


def extract_prompt_text(record: dict[str, Any]) -> str:
    """Extract normalized prompt text from a record title."""
    prompt = str(record.get('title', '')).strip()
    prompt = re.sub(r'^(Prompted|Asked|Hai chiesto:)\s*', '', prompt, flags=re.IGNORECASE)
    return re.sub(r'\s+', ' ', prompt).strip()


def format_candidate_title(text: str) -> str:
    """Format cleaned text into a readable title-like string."""
    if not text:
        return UNTITLED_CHAT

    words = re.split(r'\s+', text.strip())
    formatted_words: list[str] = []
    for index, word in enumerate(words):
        lowered = word.lower()
        if lowered in TITLE_ACRONYM_MAP:
            formatted_words.append(TITLE_ACRONYM_MAP[lowered])
        elif index > 0 and lowered in TITLE_STOPWORDS:
            formatted_words.append(lowered)
        elif word.isupper() and len(word) > 1:
            formatted_words.append(word)
        else:
            formatted_words.append(word[:1].upper() + word[1:])

    title = ' '.join(formatted_words).strip()
    return title[:120] if title else UNTITLED_CHAT


def clean_prompt_for_title(prompt: str) -> str:
    """Remove common prompt scaffolding to get a title seed."""
    cleaned = re.sub(r'\s+', ' ', prompt).strip().strip("?.!,:;\"'")
    for pattern in TITLE_PREFIX_PATTERNS:
        cleaned = re.sub(pattern, '', cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(
        r'\b(i need to|i want to|i have to|help me|please|per favore)\b',
        ' ',
        cleaned,
        flags=re.IGNORECASE,
    )
    cleaned = re.sub(r'^(me|mi)\s+', '', cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r'\s+', ' ', cleaned).strip(' -_/')
    return cleaned


def normalize_reference_title(text: str) -> str:
    """Normalize title text for alignment scoring."""
    normalized = normalize_tag_candidate(text)
    normalized = re.sub(r'^hai chiesto\s*', '', normalized)
    normalized = re.sub(r'^you asked\s*', '', normalized)
    return normalized.strip()


def is_low_quality_synthetic_title(title: str) -> bool:
    """Filter generic or low-information synthetic titles."""
    normalized = normalize_reference_title(title)
    if not normalized:
        return True
    if normalized in GENERIC_SYNTHETIC_TITLES:
        return True
    if any(re.match(pattern, normalized) for pattern in GENERIC_SYNTHETIC_TITLE_PATTERNS):
        return True
    if re.search(r'\bmins?\b.*\bestimated\b', normalized):
        return True
    if re.search(r'\bestimated\b.*\btime\b', normalized):
        return True
    if normalized.startswith('me the '):
        return True
    return len(normalized.split()) < 2


def build_non_generic_fallback_title(text: str) -> str:
    """Build a less generic fallback title using ordered content words."""
    normalized_text = normalize_reference_title(text)
    words = [
        word for word in normalized_text.split()
        if len(word) > 2 and word not in STOP_WORDS and word not in GENERIC_TITLE_FILLER_WORDS
    ]
    if words:
        return format_candidate_title(' '.join(words[:8]))
    return format_candidate_title(text)


def looks_like_code_prompt(text: str) -> bool:
    """Detect whether a prompt looks like source code or code-like syntax."""
    if not text:
        return False

    lowered = text.lower()
    code_markers = (
        '```', 'fn ', 'def ', 'class ', 'public static', 'console.log', '->', '=>', '::',
        '{', '}', ';', 'let ', 'const ', 'var ', 'import ', 'return '
    )
    marker_hits = sum(1 for marker in code_markers if marker in lowered)
    symbol_count = sum(1 for character in text if character in '{}();<>=:_')
    return marker_hits >= 2 or symbol_count >= 6


def detect_code_language(text: str) -> str:
    """Best-effort language detection for code-like prompts."""
    lowered = text.lower()
    if 'fn ' in lowered or '::' in lowered or 'let ' in lowered:
        return 'Rust'
    if 'def ' in lowered or 'import ' in lowered and ':' in text:
        return 'Python'
    if 'public static' in lowered or 'namespace ' in lowered or 'using ' in lowered:
        return 'C#'
    if 'select ' in lowered or ' from ' in lowered or ' where ' in lowered:
        return 'SQL'
    if 'function ' in lowered or 'console.log' in lowered or '=>' in lowered:
        return 'JavaScript'
    return 'Code'


def extract_code_symbol_name(text: str) -> str | None:
    """Extract likely function or class symbol from a code-like prompt."""
    for pattern in CODE_SYMBOL_PATTERNS:
        match = re.search(pattern, text)
        if match:
            symbol = match.group(1).strip('_')
            if symbol:
                return symbol
    return None


def build_code_aware_title(text: str) -> str:
    """Build a more stable synthetic title for code snippets."""
    language = detect_code_language(text)
    symbol = extract_code_symbol_name(text)
    if symbol:
        symbol_words = re.sub(r'[_\-]+', ' ', symbol).strip()
        return format_candidate_title(f'{language} {symbol_words}')

    cleaned = re.sub(r'[^a-zA-Z0-9_\s]', ' ', text)
    cleaned = re.sub(r'\s+', ' ', cleaned).strip()
    snippet_words = cleaned.split()[:6]
    if snippet_words:
        return format_candidate_title(f"{language} {' '.join(snippet_words)}")
    return format_candidate_title(f'{language} snippet')


def choose_title_seed_from_prompts(prompts: list[str]) -> str:
    """Choose the most informative prompt segment as the title seed."""
    segments: list[str] = []
    for prompt in prompts[:2]:
        segments.extend(re.split(r'\s+-\s+|[\n\r]+|[.?!;,]+', prompt))

    cleaned_segments = [clean_prompt_for_title(segment) for segment in segments]
    cleaned_segments = [segment for segment in cleaned_segments if segment]
    if not cleaned_segments:
        return prompts[0]

    def segment_score(segment: str) -> tuple[int, int]:
        tokens = [
            token for token in prompt_token_set(segment)
            if token not in GENERIC_TITLE_FILLER_WORDS and not token.isdigit()
        ]
        return (len(tokens), len(segment))

    return max(cleaned_segments, key=segment_score)


def select_title_candidate_phrase(
    config: AppConfig,
    text: str,
    noun_phrase_extractor: PhraseExtractor,
    keyphrase_extractor: PhraseExtractor,
) -> str:
    """Pick the strongest phrase candidate for a synthetic title."""
    base_tokens = prompt_token_set(text)
    candidates: list[str] = []
    candidates.extend(noun_phrase_extractor(text, config))
    candidates.extend(keyphrase_extractor(text, config))

    for candidate in candidates:
        normalized = normalize_tag_candidate(candidate)
        candidate_tokens = prompt_token_set(candidate)
        words = normalized.split()
        if not (2 <= len(words) <= 8 and is_meaningful_tag_candidate(normalized)):
            continue
        if base_tokens:
            coverage = len(candidate_tokens & base_tokens) / len(base_tokens)
            if coverage < 0.45:
                continue
            return candidate
    return text


def generate_candidate_conversation_title(
    config: AppConfig,
    records: list[dict[str, Any]],
    noun_phrase_extractor: PhraseExtractor,
    keyphrase_extractor: PhraseExtractor,
) -> str:
    """Generate a deterministic conversation title from raw prompt text."""
    prompts = [prompt for prompt in (extract_prompt_text(record) for record in records) if prompt]
    if not prompts:
        return UNTITLED_CHAT

    cleaned = choose_title_seed_from_prompts(prompts) or prompts[0]
    if looks_like_code_prompt(cleaned):
        return build_code_aware_title(cleaned)

    phrase = select_title_candidate_phrase(config, cleaned, noun_phrase_extractor, keyphrase_extractor)
    candidate_title = format_candidate_title(phrase)
    if is_low_quality_synthetic_title(candidate_title):
        fallback_title = build_non_generic_fallback_title(cleaned)
        if not is_low_quality_synthetic_title(fallback_title):
            return fallback_title
        prompt_fallback_title = build_non_generic_fallback_title(prompts[0])
        if not is_low_quality_synthetic_title(prompt_fallback_title):
            return prompt_fallback_title
    return candidate_title


def title_similarity_score(reference_title: str, record_title: str) -> float:
    """Compute similarity between a reference title and a record title."""
    if not reference_title or not record_title:
        return 0.0
    if reference_title == record_title:
        return 1.0

    ratio_score = SequenceMatcher(None, reference_title, record_title).ratio()
    reference_tokens = prompt_token_set(reference_title)
    record_tokens = prompt_token_set(record_title)
    token_score = 0.0
    if reference_tokens and record_tokens:
        union = reference_tokens | record_tokens
        token_score = len(reference_tokens & record_tokens) / len(union) if union else 0.0
    return (0.65 * token_score) + (0.35 * ratio_score)


def finalize_chat_title(title: str) -> str:
    """Normalize and cap a chat title for export."""
    title = str(title or '').strip()
    if len(title) > 80:
        truncated = title[:77]
        if ' ' in truncated:
            title = title[:truncated.rfind(' ')] + '...'
        else:
            title = title[:77] + '...'
    return title if title else UNTITLED_CHAT


def extract_chat_title(record: dict[str, Any]) -> str:
    """Extract a clean chat title from the record."""
    title = record.get('title', '')
    title = re.sub(r'^Prompted\s+', '', title, flags=re.IGNORECASE)
    title = re.sub(r'^Asked\s+', '', title, flags=re.IGNORECASE)
    title = re.sub(r'^You asked:\s*', '', title, flags=re.IGNORECASE)
    title = re.sub(r'^Hai chiesto:\s*', '', title, flags=re.IGNORECASE)
    title = re.sub(r'^Search\s+', '', title, flags=re.IGNORECASE)
    return finalize_chat_title(title)
