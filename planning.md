# Provenance Guard — Planning Document

---

## Architecture Narrative

Text enters through `POST /submit`. Here is every component it touches, in order:

1. **Rate Limiter** — Flask-Limiter checks the IP. If the limit is exceeded, the request gets a 429 before anything else happens.

2. **Content Ingestion** — The request is validated (text field present, non-empty, under 50k characters). A UUID is generated as `content_id` and a timestamp is recorded.

3. **Signal 1: LLM Classification** — The text is sent to `llama-3.3-70b-versatile` via Groq with a prompt asking it to score how likely the writing is AI-generated (0.0 = human, 1.0 = AI) and return a one-sentence rationale. This signal reads the text semantically: word choice, sentence rhythm, topic coherence, whether the structure feels templated.

4. **Signal 2: Stylometric Heuristics** — A pure-Python module computes four structural stats:
   - Sentence length variance: std dev of word counts per sentence
   - Type-token ratio: unique words / total words
   - Punctuation personality: density of !, ?, ;, dashes, ellipses
   - Burstiness: coefficient of variation of sentence lengths
   
   Each stat is normalized to 0-1 (human-like), then averaged and flipped to get an AI score. Skipped for texts under 30 words.

5. **Confidence Scorer** — Combines both signals: `combined = 0.6 * llm + 0.4 * stylo`. Assigns a band: `high_ai` (>= 0.75), `uncertain` (0.31-0.74), `high_human` (<= 0.30).

6. **Label Generator** — Maps the band to one of three plain-language label strings.

7. **Audit Logger** — Writes a row to SQLite with content_id, timestamp, both signal scores, combined score, band, label text, and status.

8. **API Response** — Returns content_id, attribution, confidence score, label, and both signal scores. The creator uses content_id if they want to appeal.

---

## Detection Signals

### Signal 1: LLM Classification (Groq)

| | |
|--|--|
| **Measures** | Whether the text reads as AI-generated based on vocabulary, rhythm, coherence, and tone |
| **Why it differs** | AI writing is fluent but predictable. It avoids odd phrasing, rarely takes stylistic risks, and holds a consistent tone that most humans don't |
| **Blind spots** | Polished formal human writing looks AI-like. AI prompted to sound casual can pass. Fails gracefully (score=0.5) if Groq is down |

### Signal 2: Stylometric Heuristics

| | |
|--|--|
| **Measures** | Four structural stats: sentence length variance, TTR, punctuation personality, burstiness |
| **Why it differs** | AI text is structurally uniform. Sentence lengths cluster, vocabulary repeats, punctuation is grammatically correct but expressively bland |
| **Blind spots** | Doesn't read meaning. Formal human writing scores as AI-like on all four metrics. Unreliable on texts under 30 words |

### Why both signals together

Signal 1 reads meaning. Signal 2 counts structure. They look at completely different things, so a text that tricks one often doesn't trick the other.

---

## False Positive Scenario

A poet submits a tightly-controlled villanelle. Repeated lines, restricted vocabulary, uniform line lengths — all required by the form. Both signals fire high.

1. **Score**: Combined lands around 0.70, just under the 0.75 threshold for `high_ai`. Falls in `uncertain`.

2. **Label**: The creator sees "we're not sure" and an invitation to appeal. Not "this is AI-generated."

3. **Appeal**: Creator submits a POST /appeal explaining the form. Status changes to `under_review`. A human reviewer looks at it.

4. **What the system does not do**: Auto-reclassify. Hide the uncertainty. Penalize the creator for appealing.

The 0.75 threshold for `high_ai` is higher than the 0.30 threshold for `high_human` on purpose. Calling a human's work AI-generated is a worse mistake than missing an AI submission.

---

## API Surface

### POST `/submit`

**Request:** `{ "text": string, "creator_id": string (optional) }`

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
  "label": "...",
  "timestamp": "ISO8601"
}
```

### POST `/appeal`

**Request:** `{ "content_id": uuid, "creator_id": string, "reasoning": string }`

**Response:** `{ "appeal_id": uuid, "content_id": uuid, "status": "under_review", "message": string }`

### GET `/log`

Returns audit log entries. Params: `?limit=N&offset=N`

### GET `/status/<content_id>`

Returns the current status and classification for a content_id.

---

## Architecture Diagram

### Submission Flow

```
                    +---------------------------------------------+
                    |              POST /submit                    |
                    |         { text, creator_id }                |
                    +------------------+---------------------------+
                                       |
                                       v
                    +---------------------------------------------+
                    |              Rate Limiter                    |
                    |   Flask-Limiter: 10/min per IP              |
                    +------------------+---------------------------+
                                       |
                                       v
                    +---------------------------------------------+
                    |           Content Ingestion                  |
                    |   validate text, generate content_id        |
                    +----------+-----------------+-----------------+
                               |                 |
                    (raw text) |                 | (raw text)
                               v                 v
             +---------------------+   +---------------------------+
             |  Signal 1: Groq LLM |   |  Signal 2: Stylometrics   |
             |  llama-3.3-70b      |   |  - sentence length var    |
             |  llm_score (0-1)    |   |  - type-token ratio       |
             |  [semantic]         |   |  - punctuation density    |
             +----------+----------+   |  - burstiness             |
                        |              |  stylometric_score (0-1)  |
                        |              |  [structural]             |
                        |              +----------+----------------+
                        |                         |
                        +----------+--------------+
                                   |
                                   v
                    +---------------------------------------------+
                    |           Confidence Scorer                  |
                    |   combined = 0.6*llm + 0.4*stylo            |
                    |   band: high_ai / uncertain / high_human    |
                    +------------------+---------------------------+
                                       |
                                       v
                    +---------------------------------------------+
                    |           Label Generator                    |
                    |   band -> plain-language label text         |
                    +------------------+---------------------------+
                                       |
                                       v
                    +---------------------------------------------+
                    |            Audit Logger (SQLite)             |
                    +------------------+---------------------------+
                                       |
                                       v
                    +---------------------------------------------+
                    |              API Response                    |
                    +---------------------------------------------+
```

### Appeal Flow

```
                    +---------------------------------------------+
                    |              POST /appeal                    |
                    |   { content_id, creator_id, reasoning }     |
                    +------------------+---------------------------+
                                       |
                                       v
                    +---------------------------------------------+
                    |    Rate Limiter (5/hour per IP)             |
                    +------------------+---------------------------+
                                       |
                                       v
                    +---------------------------------------------+
                    |    Validate content_id exists               |
                    |    Status must not be "under_review"        |
                    +------------------+---------------------------+
                                       |
                                       v
                    +---------------------------------------------+
                    |    Update status to "under_review"          |
                    +------------------+---------------------------+
                                       |
                                       v
                    +---------------------------------------------+
                    |    Audit Logger: insert appeal row          |
                    +------------------+---------------------------+
                                       |
                                       v
                    +---------------------------------------------+
                    |    API Response { appeal_id, status }      |
                    +---------------------------------------------+
```

---

## Transparency Label Variants

### high_ai (combined_score >= 0.75)
> "Our system detected strong signals that this content was generated by AI ({score}% confidence). This label is shown to give readers context. If you're the creator and believe this is incorrect, you can submit an appeal."

### high_human (combined_score <= 0.30)
> "Our system found strong signals that this content was written by a human ({score}% confidence). This label is shown to give readers context about this work's origin."

### uncertain (0.30 < combined_score < 0.75)
> "Our system isn't sure whether this content was written by a human or generated by AI ({score}% confidence). The writing shows mixed signals. If you're the creator, you can submit an appeal to provide more context."

---

## Database Schema

```sql
CREATE TABLE classifications (
    content_id        TEXT PRIMARY KEY,
    creator_id        TEXT NOT NULL,
    timestamp         TEXT NOT NULL,
    text_snippet      TEXT,
    llm_score         REAL,
    stylometric_score REAL,
    combined_score    REAL NOT NULL,
    confidence_band   TEXT NOT NULL,
    label_text        TEXT NOT NULL,
    status            TEXT DEFAULT 'classified'
);

CREATE TABLE appeals (
    appeal_id   TEXT PRIMARY KEY,
    content_id  TEXT NOT NULL REFERENCES classifications(content_id),
    creator_id  TEXT NOT NULL,
    reasoning   TEXT NOT NULL,
    timestamp   TEXT NOT NULL
);
```

---

## Rate Limiting

| Endpoint | Limit | Why |
|----------|-------|-----|
| POST `/submit` | 10/min per IP | Covers a creator uploading a batch of poems. Stops automated flooding. |
| POST `/appeal` | 5/hr per IP | Appeals are deliberate. Low limit stops someone probing the classifier by spamming appeals. |
| GET `/log` | 30/min per IP | Read-only, higher limit is fine. Still capped to prevent bulk scraping. |
| GET `/status` | 30/min per IP | Same as /log. |

---

## Milestone 2: Full Spec

### Signal Output Formats

**Signal 1 (LLM):**
- Output: `{"score": float, "rationale": str}`
- score: 0.0 = human, 1.0 = AI
- temperature=0.1 for consistent responses
- Fallback: `{"score": 0.5, "rationale": "Signal unavailable"}` on any error

**Signal 2 (Stylometrics):**
- Output: `{"score": float | None, "breakdown": dict, "word_count": int}`
- score: 0.0 = human-like structure, 1.0 = AI-like structure
- None if text is under 30 words
- breakdown contains the four sub-scores

**Combination:**
```
combined_score = (0.6 * llm_score) + (0.4 * stylometric_score)
```
LLM gets more weight because it reads the actual content. Stylometrics is faster but less reliable on short or formal text.

---

### Uncertainty Representation

| combined_score | band | attribution |
|----------------|------|-------------|
| >= 0.75 | `high_ai` | `ai` |
| 0.31 to 0.74 | `uncertain` | `uncertain` |
| <= 0.30 | `high_human` | `human` |

A score of 0.6 means the system leans AI but won't say so confidently. The label says "we're not sure" and offers an appeal path. A 0.6 and a 0.74 both land in uncertain, but the user sees the different percentages.

The thresholds are asymmetric: high_ai needs >= 0.75 but high_human only needs <= 0.30. Falsely calling a human's work AI-generated is the worse mistake, so the AI label requires a higher bar.

Short-text floor: texts under 30 words skip stylometrics. Combined score equals the LLM score in that case.

---

### Appeals Workflow

**Who can appeal:** Anyone with a valid content_id.

**What they send:** content_id, creator_id, reasoning (all required).

**What happens:**
1. System checks content_id exists and isn't already under_review
2. Updates status to "under_review"
3. Inserts an appeals row with the creator's reasoning
4. Returns appeal_id and confirmation

**What a reviewer sees (GET /log):** The original scores, the label the creator saw, and their verbatim reasoning in one combined record.

---

### Edge Cases

**1. Formal poetry (villanelles, sonnets)**
The form requires repetition and restricted vocabulary. Stylometrics will score these as AI-like. The LLM may or may not recognize the form. Expected outcome: 0.55-0.72, landing in uncertain. The 0.75 threshold keeps it from hitting high_ai unless both signals are very strong.

**2. AI prompted to sound informal**
Prompting an LLM to write with typos, varied sentences, and casual language can clear the stylometric signal. The LLM signal is the only remaining check, and it's not reliable against well-crafted informal AI writing. This is the hardest case.

**3. Very short text (under 30 words)**
Not enough data for meaningful stats. Stylometrics is skipped, LLM score used alone.

**4. Formal human writing (legal, academic)**
Clean grammar, consistent sentence length, limited vocabulary — all look AI-like on both signals. A lawyer's brief will likely score as high_ai even if they wrote every word.

---

## AI Tool Plan

### M3: Submission endpoint + Signal 1
- Provide: Signal 1 output format, POST /submit spec, architecture diagram, DB schema
- Ask for: Flask skeleton with POST /submit stub + classify_with_llm function
- Verify: Test the function directly on 3 inputs before wiring it into the route

### M4: Signal 2 + confidence scoring
- Provide: Signal 2 output format, combination weights, short-text floor rule
- Ask for: classify_with_stylometrics + the combination logic in submit()
- Verify: Do scores differ meaningfully between clearly AI and clearly human text?

### M5: Labels, appeals, rate limiting
- Provide: Label variant strings, appeals workflow, POST /appeal spec
- Ask for: Label generator function + appeal endpoint
- Verify: All 3 label variants reachable, appeal changes status to under_review, GET /log shows both
