import re
import statistics


def _split_sentences(text: str) -> list:
    parts = re.split(r'(?<=[.!?])\s+', text.strip())
    return [p.strip() for p in parts if p.strip()]


def _tokenize(text: str) -> list:
    return re.findall(r"\b[a-zA-Z']+\b", text.lower())


def _sentence_length_variance(sentences: list) -> float:
    """High std dev → human-like variation. Returns 0–1 human-likeness."""
    if len(sentences) < 2:
        return 0.5
    lengths = [len(s.split()) for s in sentences]
    try:
        std = statistics.stdev(lengths)
    except statistics.StatisticsError:
        return 0.5
    # 0 std = robot-uniform; 15+ std = clearly human
    return min(std / 15.0, 1.0)


def _type_token_ratio(words: list) -> float:
    """Unique words / total words. Higher diversity → more human-like."""
    if len(words) < 5:
        return 0.5
    ttr = len(set(words)) / len(words)
    # 0.3 = repetitive, 0.8+ = diverse
    score = (ttr - 0.3) / (0.8 - 0.3)
    return max(0.0, min(1.0, score))


def _punctuation_personality(text: str, word_count: int) -> float:
    """
    Counts 'personality' punctuation: !, ?, ;, —, –, ellipses.
    AI tends toward neutral, comma-and-period prose.
    Returns 0–1 human-likeness.
    """
    if word_count == 0:
        return 0.5
    count = len(re.findall(r'[!?;]|[—–]|\.{2,}', text))
    # Expect roughly 1 personality mark per 20 words in human text
    score = min(count / max(word_count / 20.0, 1), 1.0)
    return score


def _burstiness(sentences: list) -> float:
    """
    Coefficient of variation (std/mean) of sentence lengths.
    High burstiness → irregular, human-like rhythm.
    Returns 0–1 human-likeness.
    """
    if len(sentences) < 3:
        return 0.5
    lengths = [len(s.split()) for s in sentences]
    mean = statistics.mean(lengths)
    if mean == 0:
        return 0.5
    try:
        std = statistics.stdev(lengths)
    except statistics.StatisticsError:
        return 0.5
    cv = std / mean
    # 0 = perfectly uniform; 0.6+ = bursty human rhythm
    return min(cv / 0.6, 1.0)


def classify_with_stylometrics(text: str) -> dict:
    """
    Returns:
        {
          "score": float | None,   # 0.0 = human-like, 1.0 = AI-like
          "breakdown": dict,
          "word_count": int
        }

    Returns score=None for texts under 50 words — statistics are too
    unstable at that length to be meaningful.
    """
    words = _tokenize(text)
    word_count = len(words)

    if word_count < 30:
        return {
            "score": None,
            "breakdown": {"skipped": "text too short (< 30 words) for reliable stylometrics"},
            "word_count": word_count,
        }

    sentences = _split_sentences(text)

    sent_var  = _sentence_length_variance(sentences)
    ttr       = _type_token_ratio(words)
    punct     = _punctuation_personality(text, word_count)
    burst     = _burstiness(sentences)

    # Average the four human-likeness sub-scores, then invert for AI score
    human_score = (sent_var + ttr + punct + burst) / 4.0
    ai_score    = 1.0 - human_score

    return {
        "score": round(ai_score, 3),
        "breakdown": {
            "sentence_length_variance": round(sent_var, 3),
            "type_token_ratio":         round(ttr, 3),
            "punctuation_personality":  round(punct, 3),
            "burstiness":               round(burst, 3),
        },
        "word_count": word_count,
    }
