"""A small text classifier for the hosted demo: what does the customer mean?

The laptop version asks a local qwen2.5:7b model. A free web host cannot run that, so there the same question
("which of these ten things did the customer mean?") goes to this file: logistic regression over short letter
sequences, trained on understanding/train.txt. Letter sequences rather than whole words, because Roman Hindi has no
fixed spelling (dunga / doonga / dunga). It only picks a label. The rules, dates, amounts and spoken lines are the
same agent code as everywhere else.

    python small_model.py            score the saved model on understanding/heldout.txt
    python small_model.py --train    retrain from understanding/train.txt (needs numpy), then score

Prediction needs only the standard library.
"""
from __future__ import annotations
import json
import math
import re
import sys
from functools import lru_cache
from pathlib import Path

DATA = Path(__file__).resolve().parent / "understanding"
WEIGHTS = DATA / "weights.json"
MIN_CONFIDENCE = 0.35        # below this the agent asks again instead of guessing
SURE = {"hardship": 0.45, "want_human": 0.45, "already_paid": 0.45}      # these end the call: be surer


def features(text: str) -> dict[str, float]:
    """Words, word pairs and 2-5 letter pieces of each word, scaled to unit length."""
    words = re.findall(r"[a-z0-9]+", text.lower().replace("'", ""))
    f: dict[str, float] = {}
    for w in words:
        f["w:" + w] = f.get("w:" + w, 0) + 1.5
        padded = f"<{w}>"
        for n in (2, 3, 4, 5):
            for i in range(len(padded) - n + 1):
                k = padded[i:i + n]
                f[k] = f.get(k, 0) + 0.5
    for a, b in zip(["^"] + words, words + ["$"]):
        f[f"p:{a} {b}"] = 1.0
    size = math.sqrt(sum(v * v for v in f.values())) or 1.0
    return {k: v / size for k, v in f.items()}


@lru_cache(maxsize=1)
def _model() -> dict:
    return json.loads(WEIGHTS.read_text(encoding="utf-8"))


def predict(text: str) -> tuple[str, float]:
    """(label, confidence 0..1)."""
    m = _model()
    scores = list(m["bias"])
    for k, v in features(text).items():
        row = m["weights"].get(k)
        if row:
            for i, w in enumerate(row):
                scores[i] += v * w
    top = max(scores)
    exp = [math.exp(s - top) for s in scores]
    best = max(range(len(exp)), key=exp.__getitem__)
    return m["labels"][best], exp[best] / sum(exp)


def classify(text: str) -> tuple[str, float]:
    label, p = predict(text)
    return (label if p >= SURE.get(label, MIN_CONFIDENCE) else "unclear"), p


# ---------------------------------------------------------------------- training and scoring
def load(name: str) -> list[tuple[str, str]]:
    rows = []
    for line in (DATA / name).read_text(encoding="utf-8").splitlines():
        if line.strip() and not line.startswith("#"):
            label, text = line.split("|", 1)
            rows.append((label.strip(), text.strip()))
    return rows


def train(l2: float = 0.0001, steps: int = 1200, rate: float = 8.0) -> None:
    import numpy as np
    rows = load("train.txt")
    labels = sorted({label for label, _ in rows})
    feats = [features(t) for _, t in rows]
    seen: dict[str, int] = {}
    for f in feats:
        for k in f:
            seen[k] = seen.get(k, 0) + 1
    vocab = {k: i for i, k in enumerate(sorted(k for k, n in seen.items() if n > 1 or k.startswith("w:")))}
    x = np.zeros((len(rows), len(vocab)))
    for r, f in enumerate(feats):
        for k, v in f.items():
            if k in vocab:
                x[r, vocab[k]] = v
    y = np.zeros((len(rows), len(labels)))
    for r, (label, _) in enumerate(rows):
        y[r, labels.index(label)] = 1
    weight = (len(rows) / (len(labels) * y.sum(0)))[y.argmax(1)][:, None]      # rare labels count as much as common ones
    w, b = np.zeros((len(vocab), len(labels))), np.zeros(len(labels))
    for _ in range(steps):
        z = x @ w + b
        p = np.exp(z - z.max(1, keepdims=True))
        p /= p.sum(1, keepdims=True)
        err = (p - y) * weight / len(rows)
        w -= rate * (x.T @ err + l2 * w)
        b -= rate * err.sum(0)
    WEIGHTS.write_text(json.dumps({"labels": labels, "bias": [round(float(v), 3) for v in b],
                                   "weights": {k: [round(float(v), 2) for v in w[i]] for k, i in vocab.items()}},
                                  separators=(",", ":")), encoding="utf-8")
    _model.cache_clear()


def score(name: str, show: bool = True) -> tuple[int, int]:
    rows = load(name)
    right = 0
    for label, text in rows:
        got, p = classify(text)
        right += got == label
        if show and got != label:
            print(f"  wanted {label:<13} got {got:<13} {p:.2f}  {text}")
    print(f"{name}: {right}/{len(rows)} right")
    return right, len(rows)


if __name__ == "__main__":
    if "--train" in sys.argv:
        train()
    score("train.txt", show=False)
    score("heldout.txt")
