import torch
import time

from transformers import (
    AutoTokenizer,
    AutoModelForSequenceClassification
)
# The model used for classifying the complexity of queries is 
# "cnuland/llm-d-sc-complexity-v2". 
# This model is loaded using the Hugging Face Transformers library, which provides the 
# necessary tools for tokenization and sequence classification. 
# The `classify_query` function takes a text input, tokenizes it, 
# and passes it through the model to obtain a predicted complexity label. 
# The model is set to evaluation mode to ensure that it does not update 
# its parameters during inference.
MODEL_NAME = "cnuland/llm-d-sc-complexity-v2"

tokenizer = AutoTokenizer.from_pretrained(MODEL_NAME)

model = AutoModelForSequenceClassification.from_pretrained(
    MODEL_NAME
)

model.eval()


def classify_query(text):

    inputs = tokenizer(
        text,
        return_tensors="pt",
        truncation=True,
        padding=True
    )

    with torch.inference_mode():
        outputs = model(**inputs)

    logits = outputs.logits

    predicted_class_id = torch.argmax(
        logits, dim=1
    ).item()

    label = model.config.id2label[predicted_class_id]

    return label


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