# Heuristic router for selecting the most appropriate worker based on query complexity 
# and worker availability.
def select_worker(label, proxy_id, gossip_workers):
#gossip workers is a list of dictionaries, each 
# representing a worker node in the system.
#it is stored in the proxy node and is updated through gossip protocol.
    # Step 1: Determine required model type

    if label.upper() in ["SIMPLE", "MEDIUM"]:
        model_type = "small"

    elif label.upper() in ["COMPLEX", "REASONING"]:
        model_type = "large"

    else:
        raise ValueError("Unknown complexity label")

    candidates = []

    # Step 2: Shortlist eligible workers
#herusitic shortlisting
    for worker in gossip_workers:

        if worker["id"] == proxy_id:#need to declare the proxy id
            #preventing the node from being both the proxy and worker for the same request
            continue

        if not worker["healthy"]:
            continue

        if worker["model_type"] != model_type:
            continue
        if worker["processing"] is None or worker["deferred"] is None:
            continue

        candidates.append(worker)

    # Step 3: Check worker availability

    if not candidates:
        raise RuntimeError("No eligible workers available")

    # Step 4: Select least busy worker

    scores = []
    for worker in candidates:
        score = worker["processing"] + worker["deferred"]
        scores.append(score)

    min_score = min(scores)

    index = scores.index(min_score)

    selected_worker = candidates[index]

    return selected_worker

# #gossip_workers = [
#     {"id": "node1", "processing": 2, "deferred": 3},
#     {"id": "node2", "processing": 1, "deferred": 0},
#     {"id": "node3", "processing": 2, "deferred": 2}
# ]