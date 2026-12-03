import requests


def send_request(text, selected_worker):

    url = selected_worker["url"] + "/v1/chat/completions"

    payload = {
        "messages": [
            {
                "role": "user",
                "content": text
            }
        ],
        "stream": False
    }

    response = requests.post(
        url,
        json=payload,
        timeout=120
    )

    response.raise_for_status()

    result = response.json()

    answer = result["choices"][0]["message"]["content"]

    return answer