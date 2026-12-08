import pytest

from t3.routing.infrastructure.engine_metrics import parse_metrics

LLAMA = """\
# HELP llamacpp:prompt_tokens_total Number of prompt tokens processed.
# TYPE llamacpp:prompt_tokens_total counter
llamacpp:prompt_tokens_total 422
llamacpp:tokens_predicted_total 34
llamacpp:predicted_tokens_seconds nan
llamacpp:requests_processing 2
llamacpp:requests_deferred 0
"""


def test_parses_every_llamacpp_metric():
    metrics = parse_metrics(LLAMA)
    assert metrics["processing"] == 2
    assert metrics["deferred"] == 0
    assert metrics["engine"] == {
        "prompt_tokens_total": 422.0,
        "tokens_predicted_total": 34.0,
        "requests_processing": 2.0,
        "requests_deferred": 0.0,
    }


def test_missing_required_metrics_raise():
    with pytest.raises(ValueError):
        parse_metrics("llamacpp:prompt_tokens_total 1\n")
