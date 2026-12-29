"""Load test: create, read, stream and decide. Run the API with AGENT_MODE=scripted (no model calls).

    DEV_LOGIN=1 ... then:
    locust -f ops/loadtest.py --headless -u 20 -r 5 -t 60s --host http://localhost:8000

Without dev login set LOADTEST_TOKEN to a reviewer token. Exit code is 1 if over 1% of requests fail.
"""

import os
import uuid

from locust import HttpUser, between, events, task


class Reviewer(HttpUser):
    wait_time = between(0.1, 0.5)

    def on_start(self):
        token = os.getenv("LOADTEST_TOKEN")
        if not token:
            login = self.client.post("/auth/dev-login", json={"name": "load", "role": "reviewer"})
            login.raise_for_status()
            token = login.json()["token"]
        self.client.headers["Authorization"] = f"Bearer {token}"

    @task
    def case_journey(self):
        ref = f"load-{uuid.uuid4().hex[:12]}"
        record = {
            "id": ref, "buyer_agent": "shopping-copilot-v2", "merchant": "Load Test Store",
            "transaction": {"item": "Test item", "amount_usd": 250.0, "purchased_at": "2026-08-01T00:00:00Z"},
            "agent_action_log": ["User instructed: 'buy the item'", "Agent completed checkout"],
            "dispute_reason": "The item arrived damaged",
        }
        created = self.client.post("/v1/cases", json={"external_id": ref, "source": "loadtest", "record": record})
        if not created.ok:
            return
        path = f"/v1/cases/{created.json()['id']}"
        self.stream(path)
        case = self.client.get(path, name="/v1/cases/{id}")
        self.client.get("/v1/cases?limit=20", name="/v1/cases")
        if case.ok and case.json()["state"] == "awaiting_review":
            self.client.post(f"{path}/decision", name="/v1/cases/{id}/decision",
                             json={"action": "approve", "version": case.json()["version"]})

    def stream(self, path):
        """Follow events until the case waits for a person (or has had a few), then hang up."""
        seen = 0
        with self.client.get(f"{path}/events", name="/v1/cases/{id}/events", stream=True, timeout=15,
                             catch_response=True) as response:
            try:
                for line in response.iter_lines():
                    if line.startswith(b"data:"):
                        seen += 1
                        if seen >= 12 or b"awaiting_review" in line or b'"closed"' in line:
                            break
            except OSError as error:  # a quiet stream times out: fine if events arrived first
                if not seen:
                    response.failure(f"no events: {error}")
                    return
            if response.ok and seen:
                response.success()
            else:
                response.failure(f"status {response.status_code}, {seen} events")


@events.quitting.add_listener
def judge(environment, **_):
    stats = environment.stats.total
    environment.process_exit_code = 1 if not stats.num_requests or stats.fail_ratio > 0.01 else 0
