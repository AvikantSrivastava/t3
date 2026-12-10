"""HTTP clients for the gateway and the engines. Each request returns one
record: the line that goes into requests.jsonl.

All timestamps are this machine's wall clock (time.time()); durations use
time.perf_counter(). Nothing here retries: a failed request is a result.
"""

import json
import threading
import time

import requests

_local = threading.local()


def session():

    if not hasattr(_local, "session"):
        _local.session = requests.Session()

    return _local.session


def _base(record, target):

    return {
        "target": target,
        "sent_at": time.time(),
        "first_token_at": None,
        "done_at": None,
        "latency_s": None,
        "ttft_s": None,
        "tpot_s": None,
        "output_tokens": None,
        "status": "error",
        "error": None,
        **record,
    }


def _status_of(response):

    return "ok" if response.ok else f"http_{response.status_code}"


def chat_body(prompt, *, stream, max_tokens=None, temperature=None, ignore_eos=False,
              cache_prompt=None, id_slot=None):

    body = {"messages": [{"role": "user", "content": prompt}], "stream": stream}

    if max_tokens is not None:
        body["max_tokens"] = max_tokens
    if temperature is not None:
        body["temperature"] = temperature
    if ignore_eos:
        body["ignore_eos"] = True
    if cache_prompt is not None:
        body["cache_prompt"] = cache_prompt
    if id_slot is not None:
        body["id_slot"] = id_slot
    if stream:
        body["stream_options"] = {"include_usage": True}

    return body


def parse_sse_line(line):
    """One `data: {...}` line of an OpenAI-style stream, or None."""

    if isinstance(line, bytes):
        line = line.decode("utf-8", "replace")

    if not line.startswith("data: "):
        return None

    payload = line[6:].strip()

    if payload == "[DONE]":
        return None

    try:
        return json.loads(payload)
    except ValueError:
        return None


def engine_chat(engine_url, prompt, *, target, record=None, stream=True, timeout=600,
                keep_text=False, **body_options):
    """POST /v1/chat/completions straight to an engine."""

    out = _base(record or {}, target)
    body = chat_body(prompt, stream=stream, **body_options)
    start = time.perf_counter()
    first = last = None
    chunks = 0
    text = []

    try:
        with session().post(
            f"{engine_url}/v1/chat/completions", json=body, stream=stream, timeout=timeout
        ) as response:
            out["status"] = _status_of(response)

            if not response.ok:
                out["error"] = response.text[:300]
            elif stream:
                for line in response.iter_lines():
                    event = parse_sse_line(line)
                    if event is None:
                        continue

                    delta = (event.get("choices") or [{}])[0].get("delta") or {}
                    piece = delta.get("content") or delta.get("reasoning_content")

                    if piece:
                        now = time.perf_counter()
                        first = first or now
                        last = now
                        chunks += 1
                        if keep_text:
                            text.append(piece)

                    if event.get("timings"):
                        out["timings"] = event["timings"]
                    if event.get("usage"):
                        out["usage"] = event["usage"]
            else:
                data = response.json()
                message = data["choices"][0]["message"]
                content = message.get("content") or ""
                text.append(content)
                out["timings"] = data.get("timings")
                out["usage"] = data.get("usage")
                out["answer_chars"] = len(content)

    except (requests.RequestException, ValueError, KeyError, IndexError) as exc:
        out["status"] = "error"
        out["error"] = f"{type(exc).__name__}: {exc}"[:300]

    end = time.perf_counter()
    out["done_at"] = out["sent_at"] + (end - start)
    out["latency_s"] = end - start

    if first is not None:
        out["ttft_s"] = first - start
        out["first_token_at"] = out["sent_at"] + (first - start)

    out["output_tokens"] = output_tokens(out, chunks)

    if first is not None and last is not None and out["output_tokens"] and out["output_tokens"] > 1:
        out["tpot_s"] = (last - first) / (out["output_tokens"] - 1)

    if keep_text:
        out["answer"] = "".join(text)

    return out


def output_tokens(out, chunks):

    usage = out.get("usage") or {}
    timings = out.get("timings") or {}

    return usage.get("completion_tokens") or timings.get("predicted_n") or chunks or None


def gateway_query(gateway_url, prompt, *, target="gateway", record=None, timeout=600,
                  keep_text=False):
    """POST /query through the gateway: the whole T3 path."""

    out = _base(record or {}, target)
    start = time.perf_counter()

    try:
        response = session().post(f"{gateway_url}/query", json={"text": prompt}, timeout=timeout)
        out["status"] = _status_of(response)

        if response.ok:
            data = response.json()
            answer = data.get("answer") or ""
            out["answer_chars"] = len(answer)
            for key in ("worker", "proxy", "complexity", "model_type"):
                out[key] = data.get(key)
            if keep_text:
                out["answer"] = answer
        else:
            out["error"] = response.text[:300]

    except (requests.RequestException, ValueError) as exc:
        out["status"] = "error"
        out["error"] = f"{type(exc).__name__}: {exc}"[:300]

    end = time.perf_counter()
    out["done_at"] = out["sent_at"] + (end - start)
    out["latency_s"] = end - start
    return out


def tokenize(engine_url, text, timeout=60):

    response = session().post(
        f"{engine_url}/tokenize", json={"content": text, "add_special": False}, timeout=timeout
    )
    response.raise_for_status()
    return response.json()["tokens"]


def detokenize(engine_url, tokens, timeout=60):

    response = session().post(f"{engine_url}/detokenize", json={"tokens": tokens}, timeout=timeout)
    response.raise_for_status()
    return response.json()["content"]


def erase_slots(engine_url, timeout=30):
    """Empty every slot so the next request starts with a cold cache. Best effort."""

    try:
        slots = session().get(f"{engine_url}/slots", timeout=timeout).json()
        for slot in slots:
            session().post(f"{engine_url}/slots/{slot['id']}?action=erase", timeout=timeout)
        return True
    except (requests.RequestException, ValueError, KeyError, TypeError):
        return False


def get_json(url, timeout=5):

    response = session().get(url, timeout=timeout)
    response.raise_for_status()
    return response.json()
