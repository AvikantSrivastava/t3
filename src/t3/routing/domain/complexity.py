"""Map a query's complexity label to the class of model that should serve it."""

SMALL = "small"
LARGE = "large"

MODEL_TYPES = frozenset({SMALL, LARGE})

_MODEL_TYPE_BY_LABEL = {
    "SIMPLE": SMALL,
    "MEDIUM": SMALL,
    "COMPLEX": LARGE,
    "REASONING": LARGE,
}


def required_model_type(label):

    try:
        return _MODEL_TYPE_BY_LABEL[label.upper()]
    except KeyError:
        raise ValueError(f"Unknown complexity label: {label}") from None
