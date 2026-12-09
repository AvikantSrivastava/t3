from t3.devtools.kvbench import analyze

# Your first measured run: 5050-token prompt, 302 MB blob
RUN = {
    "tokens": 5113,
    "blob_mb": 302.451064,
    "cold_prompt_s": 4.090419,
    "cold_request_s": 5.0,
    "warm_prompt_s": 0.127289,
    "warm_request_s": 1.0,
    "checkpoint_s": 0.417,
    "save_s": 0.1,
    "restore_s": 0.241,
    "engine_restore_s": 0.042,
    "reuse": 5046 / 5050,
}


def test_analyze_matches_the_measured_run():
    a = analyze(RUN, [1, 10])

    assert round(a["prefill_speedup"], 1) == 32.1
    assert round(a["end_to_end_speedup"], 1) == 5.2
    assert round(a["upload_s"], 3) == 0.317 and round(a["download_s"], 3) == 0.199


def test_slow_links_lose_and_break_even_sits_between():
    a = analyze(RUN, [1, 10])

    # 2 × 302 MB = 4.84 Gbit over 1 Gbit/s takes longer than recomputing
    assert a["links"][1][1] < 1 < a["links"][10][1]
    assert 1 < a["break_even_gbps"] < 10


def test_never_pays_off_when_fixed_costs_exceed_recompute():
    a = analyze(RUN | {"cold_prompt_s": 0.2}, [100])
    assert a["break_even_gbps"] is None
