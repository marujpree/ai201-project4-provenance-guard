import os
import uuid
from datetime import datetime, timezone

from dotenv import load_dotenv
from flask import Flask, jsonify, request
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address

load_dotenv()

from database import (
    get_classification,
    get_log_entries,
    init_db,
    log_appeal,
    log_classification,
)
from labels import generate_label
from signals.llm_signal import classify_with_llm
from signals.stylometric import classify_with_stylometrics

app = Flask(__name__)

limiter = Limiter(
    get_remote_address,
    app=app,
    storage_uri="memory://",
)

with app.app_context():
    init_db()


# ── Submission ────────────────────────────────────────────────────────────────

@app.route("/submit", methods=["POST"])
@limiter.limit("10 per minute")
def submit():
    data = request.get_json(silent=True)
    if not data or "text" not in data:
        return jsonify({"error": "text field is required"}), 400

    text = data["text"].strip()
    if not text:
        return jsonify({"error": "text cannot be empty"}), 400
    if len(text) > 50_000:
        return jsonify({"error": "text exceeds maximum length of 50,000 characters"}), 400

    creator_id = data.get("creator_id", "anonymous")
    content_id = str(uuid.uuid4())
    timestamp = datetime.now(timezone.utc).isoformat()

    # Signal 1 — LLM classification (Groq)
    llm_result = classify_with_llm(text)
    llm_score = llm_result["score"]

    # Signal 2 — Stylometric heuristics
    stylo_result = classify_with_stylometrics(text)
    stylometric_score = stylo_result["score"]  # None if text < 50 words

    # Combined confidence: 60% LLM + 40% stylometric
    # Falls back to LLM-only for short texts where stylometrics are unreliable
    if stylometric_score is not None:
        confidence_score = round(0.6 * llm_score + 0.4 * stylometric_score, 3)
    else:
        confidence_score = llm_score

    label_data = generate_label(confidence_score)

    log_classification(
        content_id=content_id,
        creator_id=creator_id,
        timestamp=timestamp,
        text_snippet=text[:200],
        llm_score=llm_score,
        stylometric_score=stylometric_score,
        combined_score=confidence_score,
        confidence_band=label_data["band"],
        label_text=label_data["text"],
        status="classified",
    )

    return jsonify({
        "content_id": content_id,
        "status": "classified",
        "attribution": label_data["attribution"],
        "confidence_score": round(confidence_score, 3),
        "confidence_band": label_data["band"],
        "llm_score": round(llm_score, 3),
        "stylometric_score": stylometric_score,
        "stylometric_breakdown": stylo_result.get("breakdown"),
        "label": label_data["text"],
        "llm_rationale": llm_result.get("rationale", ""),
        "timestamp": timestamp,
    })


# ── Appeals ───────────────────────────────────────────────────────────────────

@app.route("/appeal", methods=["POST"])
@limiter.limit("5 per hour")
def appeal():
    data = request.get_json(silent=True)
    if not data:
        return jsonify({"error": "JSON body required"}), 400

    content_id = data.get("content_id", "").strip()
    creator_id = data.get("creator_id", "").strip()
    reasoning = data.get("reasoning", "").strip()

    if not content_id:
        return jsonify({"error": "content_id is required"}), 400
    if not creator_id:
        return jsonify({"error": "creator_id is required"}), 400
    if not reasoning:
        return jsonify({"error": "reasoning is required"}), 400

    record = get_classification(content_id)
    if record is None:
        return jsonify({"error": "content_id not found"}), 404
    if record["status"] == "under_review":
        return jsonify({"error": "an appeal is already under review for this content"}), 409

    appeal_id = str(uuid.uuid4())
    timestamp = datetime.now(timezone.utc).isoformat()

    log_appeal(
        appeal_id=appeal_id,
        content_id=content_id,
        creator_id=creator_id,
        reasoning=reasoning,
        timestamp=timestamp,
    )

    return jsonify({
        "appeal_id": appeal_id,
        "content_id": content_id,
        "status": "under_review",
        "message": "Your appeal has been received and is under review.",
    })


# ── Status ────────────────────────────────────────────────────────────────────

@app.route("/status/<content_id>", methods=["GET"])
@limiter.limit("30 per minute")
def status(content_id):
    record = get_classification(content_id)
    if record is None:
        return jsonify({"error": "content_id not found"}), 404

    return jsonify({
        "content_id": record["content_id"],
        "attribution": record["confidence_band"].replace("high_", ""),
        "confidence_score": record["combined_score"],
        "label": record["label_text"],
        "status": record["status"],
    })


# ── Audit Log ─────────────────────────────────────────────────────────────────

@app.route("/log", methods=["GET"])
@limiter.limit("30 per minute")
def get_log():
    limit = min(request.args.get("limit", 50, type=int), 200)
    offset = request.args.get("offset", 0, type=int)
    entries = get_log_entries(limit=limit, offset=offset)
    return jsonify({"entries": entries, "count": len(entries)})


if __name__ == "__main__":
    app.run(debug=True, port=5000)
