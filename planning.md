# Provenance Guard — Planning Document

## Milestone 1: Architecture & Design

---

## Architecture Narrative

A piece of text enters Provenance Guard through a single front door: `POST /submit`. Here is every component it touches, in order:

1. **Rate Limiter** — Before anything else, Flask-Limiter checks whether the submitting IP has exceeded the allowed request rate. If so, the request is rejected with a 429 before any processing begins.

2. **Content Ingestion** — The request body is validated (text field present, non-empty, within length bounds). A unique `content_id` is generated (UUID4) and a timestamp is recorded. This is the record that will live in the audit log.

3. **Signal 1 — LLM Classification (Groq)** — The raw text is sent to `llama-3.3-70b-versatile` via the Groq API with a carefully constructed prompt asking it to assess whether the writing reads as human-authored or AI-generated, and to return a probability score (0.0 = definitely human, 1.0 = definitely AI) with a brief rationale. This signal captures *semantic and stylistic coherence holistically* — word choice, sentence rhythm, how ideas connect, tonal consistency. It sees the text the way a careful reader would.

4. **Signal 2 — Stylometric Heuristics** — In parallel (or immediately after), a pure-Python module computes four structural statistics from the text:
   - **Sentence length variance** — standard deviation of word counts per sentence. AI text tends to be more uniform; human writing spikes and dips.
   - **Type-token ratio (TTR)** — unique words ÷ total words. AI writing reuses vocabulary in predictable patterns; humans wander more.
   - **Punctuation density** — punctuation characters ÷ total characters. Humans use dashes, ellipses, and fragments; AI defaults to grammatically clean prose.
   - **Burstiness index** — coefficient of variation of sentence lengths. High burstiness → more human-like rhythm.
   
   Each statistic is normalized against empirical baselines and combined into a single stylometric score (0.0 = human-like, 1.0 = AI-like).

5. **Confidence Scorer** — The two signal scores are combined using a weighted average:
   - LLM score: **60%** weight (semantic signal is richer but slower and externally dependent)
   - Stylometric score: **40%** weight (structural signal is fast, deterministic, and free)
   
   The result is a `combined_score` from 0.0 to 1.0. The scorer also computes a `confidence_band`:
   - `high_ai` if combined_score ≥ 0.75
   - `uncertain` if 0.30 < combined_score < 0.75
   - `high_human` if combined_score ≤ 0.30

6. **Label Generator** — Maps the confidence band to a plain-language transparency label (exact text documented below and in the README).

7. **Audit Logger** — Writes a structured record to SQLite: `content_id`, `timestamp`, `llm_score`, `stylometric_score`, `combined_score`, `confidence_band`, `label_text`, `status` (initially `"classified"`).

8. **API Response** — Returns the `content_id`, attribution result, confidence score, label text, and status as JSON. The caller uses the `content_id` for any future appeal.

---

## Detection Signals

### Signal 1: LLM-Based Classification (Groq)

| Property | Detail |
|----------|--------|
| **What it measures** | Holistic semantic and stylistic coherence — whether the text "reads" as machine-generated based on vocabulary, rhythm, topic coherence, and tonal consistency |
| **Why it differs** | AI models produce text that is statistically fluent but often lacks the idiosyncratic choices, tonal shifts, and structural risk-taking of human writers |
| **Blind spots** | (1) Very polished human writing (edited essays, formal correspondence) can look AI-like. (2) AI prompted to mimic informal human style may evade detection. (3) The LLM may exhibit biases toward certain dialects or writing cultures as "more human." (4) External API dependency — if Groq is down, this signal fails entirely |

### Signal 2: Stylometric Heuristics

| Property | Detail |
|----------|--------|
| **What it measures** | Four structural statistics: sentence length variance, type-token ratio (vocabulary diversity), punctuation density, and burstiness index |
| **Why it differs** | AI-generated text is statistically more uniform — sentence lengths cluster around a mean, vocabulary recycles, punctuation is grammatically correct but sparse in personality. Human writing is noisier in all four dimensions |
| **Blind spots** | (1) Does not capture semantic content at all — a human who writes in tight, uniform prose (technical writing, journalism) may score as AI-like. (2) Short texts (< ~100 words) produce unstable statistics — variance is meaningless over 3 sentences. (3) AI writing produced with a "be informal and varied" prompt may produce human-like statistics while remaining AI-generated |

### Why These Two Are Genuinely Independent

Signal 1 is **semantic** — it evaluates meaning, coherence, and style holistically through another language model. Signal 2 is **structural** — it counts characters, words, and punctuation without reading meaning at all. A text can fool one while failing the other, which is exactly what makes the combination more informative.

---

## False Positive Scenario: A Human Writer Misclassified

**Scenario**: A poet submits a tightly-controlled villanelle — repetitive by design, metrically regular, with uniform line lengths and restricted vocabulary (the form demands it). Both signals fire high-AI.

**How the system handles it:**

1. **Confidence score**: The combined score lands around 0.70 — high, but not above the 0.75 `high_ai` threshold. It falls in the `uncertain` band.

2. **Transparency label**: The user sees the *uncertain* variant — "Our system isn't sure" — not "This is AI-generated." This is intentional: the asymmetry between false-positive harm (wrongly accusing a human) and false-negative harm (missing AI content) is baked into the threshold design. The `high_ai` band requires a higher bar (≥ 0.75) than the `high_human` band (≤ 0.30).

3. **Appeal path**: The creator sees the `uncertain` label and their `content_id` in the response. They submit a `POST /appeal` with their reasoning ("This is a villanelle — the form requires repetition by design"). The appeal captures their text, logs it alongside the original decision, and sets status to `"under_review"`. A human moderator reviews.

4. **What the system does NOT do**: It does not auto-reclassify. It does not hide the uncertainty. It does not punish the creator for appealing.

**Design implication**: The threshold asymmetry (0.75 for `high_ai` vs 0.30 for `high_human`) is the primary safeguard against false positives. It is not accidental — it reflects the principle stated in the spec: *a false positive is worse than a false negative on a creative writing platform.*

---

## API Surface

### POST `/submit`
Accepts a piece of text for attribution analysis.

**Request body:**
```json
{
  "text": "string (required)",
  "creator_id": "string (optional, for rate limiting per user)"
}
```

**Response:**
```json
{
  "content_id": "uuid",
  "status": "classified",
  "attribution": "ai | human | uncertain",
  "confidence_score": 0.82,
  "confidence_band": "high_ai | high_human | uncertain",
  "llm_score": 0.85,
  "stylometric_score": 0.76,
  "label": "This content was likely generated by AI (82% confidence)...",
  "timestamp": "ISO8601"
}
```

---

### POST `/appeal`
Allows a creator to contest a classification.

**Request body:**
```json
{
  "content_id": "uuid (required)",
  "creator_id": "string (required)",
  "reasoning": "string (required)"
}
```

**Response:**
```json
{
  "appeal_id": "uuid",
  "content_id": "uuid",
  "status": "under_review",
  "message": "Your appeal has been received and is under review."
}
```

---

### GET `/log`
Returns recent audit log entries (last 50 by default).

**Query params:** `?limit=N&offset=N`

**Response:**
```json
{
  "entries": [
    {
      "content_id": "uuid",
      "timestamp": "ISO8601",
      "llm_score": 0.85,
      "stylometric_score": 0.76,
      "combined_score": 0.82,
      "confidence_band": "high_ai",
      "status": "classified",
      "appeal": null
    }
  ],
  "total": 120
}
```

---

### GET `/status/<content_id>`
Returns the current classification and status for a piece of content.

**Response:**
```json
{
  "content_id": "uuid",
  "attribution": "ai",
  "confidence_score": 0.82,
  "label": "...",
  "status": "classified | under_review | reviewed"
}
```

---

## Architecture Diagram

### Submission Flow

```
                    ┌─────────────────────────────────────────────┐
                    │              POST /submit                    │
                    │         { text, creator_id }                │
                    └──────────────────┬──────────────────────────┘
                                       │
                                       ▼
                    ┌─────────────────────────────────────────────┐
                    │              Rate Limiter                    │
                    │   (Flask-Limiter: 10/min per IP)            │
                    │   429 Too Many Requests if exceeded         │
                    └──────────────────┬──────────────────────────┘
                                       │
                                       ▼
                    ┌─────────────────────────────────────────────┐
                    │           Content Ingestion                  │
                    │   validate text → generate content_id       │
                    │   record timestamp                          │
                    └──────────┬───────────────────┬─────────────┘
                               │                   │
                    (raw text) │                   │ (raw text)
                               ▼                   ▼
             ┌─────────────────────┐   ┌───────────────────────────┐
             │  Signal 1: Groq LLM │   │  Signal 2: Stylometrics   │
             │  llama-3.3-70b      │   │  - sentence length var    │
             │  → llm_score (0–1)  │   │  - type-token ratio       │
             │                     │   │  - punctuation density    │
             │  [semantic signal]  │   │  - burstiness index       │
             └─────────┬───────────┘   │  → stylometric_score (0–1)│
                       │               │  [structural signal]      │
                       │               └──────────┬────────────────┘
                       │                          │
                       └──────────┬───────────────┘
                                  │  (llm_score + stylometric_score)
                                  ▼
                    ┌─────────────────────────────────────────────┐
                    │           Confidence Scorer                  │
                    │   combined = 0.6*llm + 0.4*stylo            │
                    │   band: high_ai / uncertain / high_human    │
                    └──────────────────┬──────────────────────────┘
                                       │ (combined_score, band)
                                       ▼
                    ┌─────────────────────────────────────────────┐
                    │           Label Generator                    │
                    │   band → plain-language label text          │
                    └──────────────────┬──────────────────────────┘
                                       │ (label_text)
                                       ▼
                    ┌─────────────────────────────────────────────┐
                    │            Audit Logger (SQLite)             │
                    │   INSERT: content_id, scores, label,        │
                    │   status="classified", timestamp            │
                    └──────────────────┬──────────────────────────┘
                                       │
                                       ▼
                    ┌─────────────────────────────────────────────┐
                    │              API Response                    │
                    │   { content_id, attribution, score,         │
                    │     confidence_band, label, status }        │
                    └─────────────────────────────────────────────┘
```

### Appeal Flow

```
                    ┌─────────────────────────────────────────────┐
                    │              POST /appeal                    │
                    │   { content_id, creator_id, reasoning }     │
                    └──────────────────┬──────────────────────────┘
                                       │
                                       ▼
                    ┌─────────────────────────────────────────────┐
                    │              Rate Limiter                    │
                    │   (5/hour per IP — appeals aren't spam)     │
                    └──────────────────┬──────────────────────────┘
                                       │
                                       ▼
                    ┌─────────────────────────────────────────────┐
                    │          Appeal Validator                    │
                    │   lookup content_id → must exist            │
                    │   status must NOT be "under_review"         │
                    └──────────────────┬──────────────────────────┘
                                       │
                                       ▼
                    ┌─────────────────────────────────────────────┐
                    │          Status Updater                      │
                    │   UPDATE content: status = "under_review"   │
                    └──────────────────┬──────────────────────────┘
                                       │
                                       ▼
                    ┌─────────────────────────────────────────────┐
                    │           Audit Logger (SQLite)              │
                    │   INSERT appeal: appeal_id, content_id,     │
                    │   creator_id, reasoning, timestamp           │
                    │   (linked to original classification record) │
                    └──────────────────┬──────────────────────────┘
                                       │
                                       ▼
                    ┌─────────────────────────────────────────────┐
                    │              API Response                    │
                    │   { appeal_id, content_id,                  │
                    │     status: "under_review", message }       │
                    └─────────────────────────────────────────────┘
```

---

## Transparency Label Variants

These are the exact strings the label generator will return. They will be reproduced verbatim in the README.

### high_ai (combined_score ≥ 0.75)
> "Our system detected strong signals that this content was generated by AI (confidence: {score}%). This label is shown to give readers context. If you're the creator and believe this is incorrect, you can submit an appeal."

### high_human (combined_score ≤ 0.30)
> "Our system found strong signals that this content was written by a human (confidence: {score}%). This label is shown to give readers context about this work's origin."

### uncertain (0.30 < combined_score < 0.75)
> "Our system isn't sure whether this content was written by a human or generated by AI (confidence: {score}%). The writing shows mixed signals. If you're the creator, you can submit an appeal to provide more context."

---

## Database Schema

```sql
-- classifications table
CREATE TABLE classifications (
    content_id     TEXT PRIMARY KEY,
    timestamp      TEXT NOT NULL,
    text_snippet   TEXT,              -- first 200 chars, for log readability
    llm_score      REAL NOT NULL,
    stylometric_score REAL NOT NULL,
    combined_score REAL NOT NULL,
    confidence_band TEXT NOT NULL,    -- 'high_ai' | 'uncertain' | 'high_human'
    label_text     TEXT NOT NULL,
    status         TEXT DEFAULT 'classified'  -- 'classified' | 'under_review' | 'reviewed'
);

-- appeals table
CREATE TABLE appeals (
    appeal_id      TEXT PRIMARY KEY,
    content_id     TEXT NOT NULL REFERENCES classifications(content_id),
    creator_id     TEXT NOT NULL,
    reasoning      TEXT NOT NULL,
    timestamp      TEXT NOT NULL
);
```

---

## Rate Limiting Rationale

| Endpoint | Limit | Reasoning |
|----------|-------|-----------|
| POST `/submit` | 10 requests / minute per IP | A human submitting original work rarely needs more than a few submissions per minute. 10/min blocks automated flooding while allowing a creator uploading a batch of poems. |
| POST `/appeal` | 5 requests / hour per IP | Appeals are deliberate actions. Low limit prevents appeal-spamming to probe the classifier. An hour window gives room for legitimate use without enabling abuse. |
| GET `/log` | 30 requests / minute per IP | Read-only; higher limit acceptable. Still bounded to prevent log scraping at scale. |
| GET `/status` | 30 requests / minute per IP | Same rationale as `/log`. |

---

## Milestone 1 Checkpoint

- [x] Path a piece of text takes through the system described end-to-end, every component named
- [x] Two detection signals chosen with blind spots documented
- [x] False positive scenario traced through confidence scoring, labeling, and appeal flow
- [x] API surface defined (4 endpoints with request/response shapes)
- [x] Submission flow diagram drawn with labeled arrows
- [x] Appeal flow diagram drawn with labeled arrows
