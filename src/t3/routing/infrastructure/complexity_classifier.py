"""Classify query complexity with the "cnuland/llm-d-sc-complexity-v2" model.

The model is loaded through Hugging Face Transformers and run in evaluation
mode, so inference never updates its parameters. torch and transformers are
imported lazily: install them with the `routing` extra.
"""

import time
from threading import Lock

MODEL_NAME = "cnuland/llm-d-sc-complexity-v2"

_tokenizer = None
_model = None
_load_lock = Lock()


def load_classifier():

    global _tokenizer, _model

    with _load_lock:

        if _model is not None:
            return

        from transformers import (
            AutoModelForSequenceClassification,
            AutoTokenizer
        )

        tokenizer = AutoTokenizer.from_pretrained(MODEL_NAME)

        model = AutoModelForSequenceClassification.from_pretrained(
            MODEL_NAME
        )

        model.eval()

        _tokenizer, _model = tokenizer, model


def classify_query(text):

    import torch

    load_classifier()

    inputs = _tokenizer(
        text,
        return_tensors="pt",
        truncation=True,
        padding=True
    )

    with torch.inference_mode():
        outputs = _model(**inputs)

    predicted_class_id = torch.argmax(outputs.logits, dim=1).item()

    return _model.config.id2label[predicted_class_id]


if __name__ == "__main__":

    while True:

        text = input("Enter query: ")

        if text.lower() == "exit":
            break

        start = time.perf_counter()

        label = classify_query(text)

        end = time.perf_counter()

        print("Predicted complexity:", label)

        print("Routing latency:", (end - start) * 1000, "ms")
