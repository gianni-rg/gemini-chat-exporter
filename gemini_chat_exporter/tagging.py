"""Tag generation helpers and NLP-backed keyword extraction."""

from __future__ import annotations

import logging
import re
import unicodedata
from collections import Counter
from typing import List

from .config import AppConfig
from .text_utils import STOP_WORDS, is_meaningful_tag_candidate, normalize_tag_candidate

logger = logging.getLogger(__name__)

try:
    import yake
except ImportError:
    yake = None  # type: ignore[assignment]

try:
    import spacy
except ImportError:
    spacy = None  # type: ignore[assignment]


EXCLUDED_TAGS = {
    'user', 'model', 'tool', 'option', 'name', 'day', 'word', 'datum',
    'hai', 'utilizzato', 'dellassistente', 'qual', 'una', 'sono', 'era', 'inglese', 'italiano',
    'mean', 'dice', 'hai-creato', 'start-research', 'research-hai',
}
EXCLUDED_TAG_PREFIXES = (
    'hai-utilizzato',
    'utilizzato-una',
    'una-funzionalita',
)
EXCLUDED_TAG_SUBSTRINGS = (
    'funzionalita-dellassistente',
)
EXCLUDED_TAG_PARTS = {
    'http', 'https', 'www', 'com',
}
EXCLUDED_TITLE_PATTERNS = (
    r'^hai utilizzato una funzionalita',
)
EXCLUDED_TAG_START_WORDS = {
    'what', 'when', 'where', 'who', 'why', 'how', 'which', 'is', 'are', 'can', 'could', 'would', 'should',
    'write', 'give', 'provide', 'perform', 'tell', 'show', 'explain', 'describe', 'summarize',
    'come', 'quando', 'dove', 'chi', 'perche', 'cosa', 'quale', 'quali', 'quanto', 'quanti', 'quante',
}

_SPACY_NLP = None
_SPACY_MODEL_LOAD_FAILED = False


def slugify_filename(name: str) -> str:
    """Convert a string to a URL-safe slug for note filenames."""
    if not name:
        return "untitled"

    slug = unicodedata.normalize('NFKD', name).encode('ascii', 'ignore').decode('ascii').lower()
    slug = re.sub(r"[’']", '', slug)
    slug = re.sub(r'[^a-z0-9\s-]', ' ', slug)
    slug = re.sub(r'[\s_]+', '-', slug)
    slug = re.sub(r'-{2,}', '-', slug)
    slug = slug.strip('-')
    return slug[:150] if slug else "untitled"


def sanitize_tag(name: str) -> str:
    """Convert a string into a valid Obsidian tag, safe for YAML."""
    if not name:
        return ""

    normalized = unicodedata.normalize('NFKD', name).encode('ascii', 'ignore').decode('ascii').lower()

    segments = []
    for segment in normalized.split('/'):
        segment = re.sub(r"[’']", '', segment)
        segment = re.sub(r'[^a-z0-9\s\-_]', ' ', segment)
        segment = re.sub(r'[\s_]+', '-', segment)
        segment = re.sub(r'-{2,}', '-', segment)
        segment = segment.strip('-')
        if segment:
            segments.append(segment)

    sanitized = '/'.join(segments)
    if not sanitized or sanitized[0].isdigit():
        return ""

    return sanitized


def should_use_title_for_tag_extraction(title: str) -> bool:
    """Ignore known activity/telemetry titles that create noisy tags."""
    normalized_title = normalize_tag_candidate(title)
    if not normalized_title:
        return False

    return not any(re.match(pattern, normalized_title) for pattern in EXCLUDED_TITLE_PATTERNS)


def is_excluded_tag(tag: str) -> bool:
    """Filter exact and patterned tags that are known to be low-signal."""
    if not tag or tag in EXCLUDED_TAGS:
        return True

    parts = [part for part in re.split(r'[-/]+', tag) if part]
    if not parts:
        return True

    if parts[0] in EXCLUDED_TAG_START_WORDS:
        return True

    if any(part in EXCLUDED_TAG_PARTS for part in parts):
        return True

    if any(tag.startswith(prefix) for prefix in EXCLUDED_TAG_PREFIXES):
        return True

    return any(fragment in tag for fragment in EXCLUDED_TAG_SUBSTRINGS)


def get_spacy_nlp(config: AppConfig):
    """Load the configured spaCy model once, falling back gracefully when unavailable."""
    global _SPACY_NLP, _SPACY_MODEL_LOAD_FAILED

    if not config.enable_spacy_noun_phrases or _SPACY_MODEL_LOAD_FAILED or spacy is None:
        return None

    if _SPACY_NLP is not None:
        return _SPACY_NLP

    try:
        _SPACY_NLP = spacy.load(config.spacy_model, disable=['ner', 'textcat'])
    except OSError:
        logger.warning(
            "spaCy model '%s' not found. Install it with: uv run python -m spacy download %s. "
            "Continuing with YAKE-only tag extraction.",
            config.spacy_model,
            config.spacy_model,
        )
        _SPACY_MODEL_LOAD_FAILED = True
        return None

    return _SPACY_NLP


def extract_keywords_fallback(text: str, config: AppConfig) -> List[str]:
    """Fallback to simple word-frequency tags when NLP extraction yields nothing."""
    if not text:
        return []

    normalized_text = normalize_tag_candidate(text)
    words = normalized_text.split()

    keywords = [
        word for word in words
        if word not in STOP_WORDS
        and len(word) > 2
        and not word.isdigit()
        and word.isalpha()
    ]

    word_counts = Counter(keywords)
    return [word for word, count in word_counts.most_common(config.max_keywords_per_note)]


def extract_keyphrases_with_yake(text: str, config: AppConfig) -> List[str]:
    """Extract phrase-level keyword candidates with YAKE."""
    normalized_text = normalize_tag_candidate(text[:config.tag_analysis_char_limit])
    if not normalized_text or yake is None:
        return []

    extractor = yake.KeywordExtractor(
        lan='en',
        n=config.max_tag_ngram_size,
        dedupLim=0.85,
        dedupFunc='seqm',
        windowsSize=1,
        top=max(config.max_keywords_per_note * 3, 20),
        stopwords=STOP_WORDS,
    )

    try:
        return [keyword for keyword, score in extractor.extract_keywords(normalized_text)]
    except Exception as exc:
        logger.warning("YAKE keyword extraction failed: %s", exc)
        return []


def extract_noun_phrases_with_spacy(text: str, config: AppConfig) -> List[str]:
    """Extract noun phrases with spaCy when the configured model is available."""
    nlp = get_spacy_nlp(config)
    if nlp is None:
        return []

    try:
        doc = nlp(text[:config.tag_analysis_char_limit])
    except Exception as exc:
        logger.warning("spaCy noun-phrase extraction failed: %s", exc)
        return []

    if not doc.has_annotation('DEP'):
        return []

    phrases: List[str] = []
    for chunk in doc.noun_chunks:
        terms = [
            token.text.lower()
            for token in chunk
            if not token.is_stop and not token.is_punct and not token.like_num
        ]
        if len(terms) > config.max_noun_phrase_words:
            continue
        candidate = ' '.join(part for part in terms if part and part != '-pron-')
        if is_meaningful_tag_candidate(candidate):
            phrases.append(candidate)

    return phrases


def build_tag_analysis_text(text: str, title: str = "") -> str:
    """Build a weighted analysis string for tag extraction."""
    analysis_parts = []
    if title and should_use_title_for_tag_extraction(title):
        analysis_parts.append(title)
    if text:
        analysis_parts.append(text)
    return '\n'.join(part for part in analysis_parts if part).strip()


def rank_tag_candidates(candidates: List[str], phrase_weight: int, word_weight: int) -> Counter[str]:
    """Convert raw phrase candidates into weighted, sanitized tags."""
    ranked_candidates: Counter[str] = Counter()

    for phrase in candidates:
        if not is_meaningful_tag_candidate(phrase):
            continue

        tag = sanitize_tag(phrase)
        if not tag:
            continue

        weight = phrase_weight if ' ' in normalize_tag_candidate(phrase) else word_weight
        ranked_candidates[tag] += weight

    return ranked_candidates


def select_top_ranked_tags(ranked_candidates: Counter[str], config: AppConfig) -> List[str]:
    """Prefer phrase tags and limit generic single-word tags."""
    phrase_tags: List[str] = []
    single_word_tags: List[str] = []

    for tag, score in ranked_candidates.most_common():
        if is_excluded_tag(tag):
            continue

        if '-' in tag or '/' in tag:
            phrase_tags.append(tag)
        else:
            single_word_tags.append(tag)

    selected_tags = phrase_tags[:config.max_keywords_per_note]
    remaining_slots = config.max_keywords_per_note - len(selected_tags)
    if remaining_slots > 0:
        selected_tags.extend(single_word_tags[:min(remaining_slots, config.max_single_word_tags)])

    return selected_tags[:config.max_keywords_per_note]


def add_source_tag_candidates(
    config: AppConfig,
    ranked_candidates: Counter[str],
    text: str,
    yake_phrase_weight: int,
    yake_word_weight: int,
    spacy_phrase_weight: int,
    spacy_word_weight: int,
) -> None:
    """Extract and merge tag candidates for a specific text source."""
    if not text:
        return

    if yake_phrase_weight > 0 or yake_word_weight > 0:
        ranked_candidates.update(
            rank_tag_candidates(extract_keyphrases_with_yake(text, config), yake_phrase_weight, yake_word_weight)
        )
    ranked_candidates.update(
        rank_tag_candidates(extract_noun_phrases_with_spacy(text, config), spacy_phrase_weight, spacy_word_weight)
    )


def extract_keywords(config: AppConfig, text: str, title: str = "") -> List[str]:
    """Extract phrase-aware tags by combining YAKE and optional spaCy noun phrases."""
    if not text and not title:
        return []

    analysis_text = build_tag_analysis_text(text, title)
    if not analysis_text:
        return []

    ranked_candidates: Counter[str] = Counter()
    add_source_tag_candidates(config, ranked_candidates, title, 0, 0, 6, 3)
    add_source_tag_candidates(config, ranked_candidates, text, 5, 3, 4, 2)

    if ranked_candidates:
        selected_tags = select_top_ranked_tags(ranked_candidates, config)
        if selected_tags:
            return selected_tags

    return [tag for tag in extract_keywords_fallback(analysis_text, config) if not is_excluded_tag(tag)]
