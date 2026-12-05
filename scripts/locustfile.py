import os
import random
import uuid

from locust import HttpUser, between, task


class Customer(HttpUser):
    wait_time = between(0.5, 2)

    def on_start(self):
        email = f"load_{uuid.uuid4().hex[:8]}@test.com"
        self.client.post(
            "/api/v1/auth/register",
            json={"name": "Load Tester", "email": email, "password": "Load@12345"},
        )
        r = self.client.post(
            "/api/v1/auth/login",
            json={"email": email, "password": "Load@12345"},
        )
        self.headers = {"Authorization": f"Bearer {r.json()['access_token']}"}
        self.show_id = os.getenv("LOCUST_SHOW_ID", "")
        if not self.show_id:
            events = self.client.get("/api/v1/events").json().get("items", [])
            if events:
                shows = self.client.get(f"/api/v1/events/{events[0]['id']}/shows").json()
                if shows:
                    self.show_id = shows[0]["id"]

    @task(5)
    def browse(self):
        self.client.get("/api/v1/events")

    @task(3)
    def seat_map(self):
        if self.show_id:
            self.client.get(f"/api/v1/shows/{self.show_id}/seats")

    @task(1)
    def book(self):
        if not self.show_id:
            return
        resp = self.client.get(f"/api/v1/shows/{self.show_id}/seats")
        if resp.status_code != 200:
            return
        seats = resp.json()
        free = [s["id"] for s in seats if s["status"] == "AVAILABLE"]
        if free:
            self.client.post(
                "/api/v1/bookings",
                headers={**self.headers, "Idempotency-Key": str(uuid.uuid4())},
                json={"show_id": self.show_id, "show_seat_ids": [random.choice(free)]},
                name="/api/v1/bookings",
            )
