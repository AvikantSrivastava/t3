SEGMENT_TOKENS = 256


def generate_answer(query, logged_tokens, engine, between_segments):

    prompt = engine.prompt(query.messages, query.thinking)
    tokens = list(logged_tokens)
    usage = {"prompt_tokens": 0, "cached_tokens": 0}
    first_segment = True

    while len(tokens) < query.max_tokens:
        if not first_segment:
            between_segments()

        tokens_before = len(tokens)
        limit = min(SEGMENT_TOKENS, query.max_tokens - tokens_before)

        for chunk in engine.segment(prompt, tokens, limit):
            if "finished" in chunk:
                break
            tokens += chunk["tokens"]
            yield chunk

        if first_segment:
            usage = chunk["usage"]
            usage["prompt_tokens"] -= len(logged_tokens)
            first_segment = False

        if chunk["finished"] or len(tokens) == tokens_before:
            break

    yield {"done": True, **usage}
