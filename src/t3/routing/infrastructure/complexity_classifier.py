import time
from threading import Lock

from t3.routing.domain.complexity import LABELS

MODEL_NAME = "cnuland/llm-d-sc-complexity-v2"

_tokenizer = None
_model = None
_load_lock = Lock()


def load_classifier(model_name=MODEL_NAME):

    global _tokenizer, _model

    with _load_lock:
        if _model is not None:
            return

        from transformers import AutoModelForSequenceClassification, AutoTokenizer

        tokenizer = AutoTokenizer.from_pretrained(model_name)

        model = AutoModelForSequenceClassification.from_pretrained(model_name)

        # Fail at startup, not on every query, if the model speaks other labels
        unknown = {str(l).upper() for l in model.config.id2label.values()} - LABELS
        if unknown:
            raise ValueError(
                f"Classifier {model_name} has labels the router cannot map:"
                f" {sorted(unknown)}; update routing/domain/complexity.py"
            )

        model.eval()

        _tokenizer, _model = tokenizer, model


def classify_query(text):

    import torch

    load_classifier()

    inputs = _tokenizer(text, return_tensors="pt", truncation=True, padding=True)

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
