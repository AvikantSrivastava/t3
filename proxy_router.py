from classifier_router import classify_query
from heuristic_router import select_worker
from worker_client import send_request


# Connect the classifier and heuristic router
# to route requests to the appropriate worker.

def route_request(text, proxy_id, gossip_workers):

    # Step 1: Classify the incoming query

    label = classify_query(text)

    print("Query complexity:", label)

    # Step 2: Select the appropriate worker

    selected_worker = select_worker(
        label,
        proxy_id,
        gossip_workers
    )

    print("Selected worker:", selected_worker["id"])

    print("Model type:", selected_worker["model_type"])

    # Step 3: Send query to the selected worker

    answer = send_request(text, selected_worker)

    # Step 4: Return the generated response

    return answer