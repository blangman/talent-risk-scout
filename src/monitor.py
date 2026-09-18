import os

from exa_py import Exa

exa = Exa(api_key=os.environ["EXA_API_KEY"])


def create_monitor(name: str, role_context: str, webhook_url: str) -> dict:
    params = {
        "name": f"Client Risk Monitor: {name}",
        "search": {
            "query": f"New reports, controversy, or allegations involving {name}, a {role_context}",
            "numResults": 10,
            "contents": {"highlights": True},
        },
        "trigger": {"type": "interval", "period": "1d"},
        "webhook": {"url": webhook_url},
    }

    try:
        response = exa.monitors.create(params)
    except Exception as exc:
        return {"error": f"Failed to create monitor: {exc}"}

    # webhook_secret is returned ONLY in this create response -- it cannot be
    # retrieved again later, so the caller must show it to the user now.
    return {"id": response.id, "webhook_secret": response.webhook_secret}
