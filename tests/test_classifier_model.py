import sys
import types

import pytest

from t3.agent.config import load_config
from t3.routing.infrastructure import complexity_classifier


@pytest.fixture
def env(monkeypatch):
    for name, value in {
        "NODE_ID": "n1",
        "MODEL_TYPE": "small",
        "ENGINE_URL": "http://127.0.0.1:8000",
        "ALLOWED_ENGINE_URLS": "http://127.0.0.1:8000",
        "PEER_ROUTER_URLS": "http://127.0.0.1:9000",
    }.items():
        monkeypatch.setenv(name, value)
    monkeypatch.delenv("CLASSIFIER_MODEL", raising=False)
    return monkeypatch


def test_classifier_model_defaults_to_built_in(env):
    assert load_config().classifier_model == complexity_classifier.MODEL_NAME


def test_classifier_model_from_env(env):
    env.setenv("CLASSIFIER_MODEL", "some-org/other-model")
    assert load_config().classifier_model == "some-org/other-model"


@pytest.fixture
def fake_transformers(monkeypatch):
    """Stand-in for transformers: the model's labels come from `labels`."""
    labels = {}
    loaded = []

    class Model:
        def __init__(self, name):
            loaded.append(name)
            self.config = types.SimpleNamespace(id2label=dict(labels))

        def eval(self):
            pass

    module = types.SimpleNamespace(
        AutoTokenizer=types.SimpleNamespace(from_pretrained=lambda name: object()),
        AutoModelForSequenceClassification=types.SimpleNamespace(
            from_pretrained=Model
        ),
    )
    monkeypatch.setitem(sys.modules, "transformers", module)
    monkeypatch.setattr(complexity_classifier, "_model", None)
    monkeypatch.setattr(complexity_classifier, "_tokenizer", None)
    return labels, loaded


def test_load_classifier_uses_given_model(fake_transformers):
    labels, loaded = fake_transformers
    labels.update({0: "SIMPLE", 1: "medium", 2: "COMPLEX", 3: "REASONING"})

    complexity_classifier.load_classifier("some-org/other-model")

    assert loaded == ["some-org/other-model"]


def test_load_classifier_rejects_unknown_labels(fake_transformers):
    labels, _ = fake_transformers
    labels.update({0: "POSITIVE", 1: "NEGATIVE"})

    with pytest.raises(ValueError, match="NEGATIVE"):
        complexity_classifier.load_classifier("some-org/sentiment")

    # Nothing half-loaded: the next call tries again
    assert complexity_classifier._model is None
