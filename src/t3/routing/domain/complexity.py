SMALL = "small"
LARGE = "large"

MODEL_TYPES = frozenset({SMALL, LARGE})

_MODEL_TYPE_BY_LABEL = {
    "SIMPLE": SMALL,
    "MEDIUM": SMALL,
    "COMPLEX": LARGE,
    "REASONING": LARGE,
}

LABELS = frozenset(_MODEL_TYPE_BY_LABEL)


def required_model_type(label):

    try:
        return _MODEL_TYPE_BY_LABEL[label.upper()]
    except KeyError:
        raise ValueError(f"Unknown complexity label: {label}") from None
