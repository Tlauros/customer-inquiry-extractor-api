from fastapi.testclient import TestClient
from app.main import app
from app.schemas import CustomerInquiry, TokenUsage, UrgencyLevel
from app.services.extractor import get_extractor_service

client = TestClient(app)


class FakeExtractorService:
    def __init__(self, inquiry: CustomerInquiry) -> None:
        self._inquiry = inquiry

    async def extract(self, raw_message: str) -> tuple[CustomerInquiry, TokenUsage]:
        return (
            self._inquiry,
            TokenUsage(input_tokens=120, output_tokens=45, total_tokens=165),
        )


def test_health_check():
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"


def test_extract_normalizes_phone_number():
    fake_inquiry = CustomerInquiry(
        customer_name="Alex Carter",
        phone_number="+1 (555) 234-5678",
        need="System outage before tomorrow morning's presentation",
        urgency_level=UrgencyLevel.CRITICAL,
    )
    app.dependency_overrides[get_extractor_service] = lambda: FakeExtractorService(fake_inquiry)
    try:
        response = client.post(
            "/api/v1/extract",
            json={"raw_message": "Hi, I'm Alex Carter. Our system is down. Call +1 (555) 234-5678"},
        )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    body = response.json()
    assert body["data"]["phone_number"] == "+15552345678"
    assert body["data"]["urgency_level"] == "critical"
    assert body["missing_fields"] == []
    assert body["usage"]["total_tokens"] == 165


def test_extract_reports_missing_fields():
    fake_inquiry = CustomerInquiry(
        customer_name=None,
        phone_number=None,
        need="Inquiry about enterprise plan pricing",
        urgency_level=UrgencyLevel.LOW,
    )
    app.dependency_overrides[get_extractor_service] = lambda: FakeExtractorService(fake_inquiry)
    try:
        response = client.post(
            "/api/v1/extract",
            json={"raw_message": "Hi, could you send me the pricing list for the enterprise plan?"},
        )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    assert response.json()["missing_fields"] == ["customer_name", "phone_number"]


def test_extract_rejects_short_whitespace_message():
    response = client.post("/api/v1/extract", json={"raw_message": "   Hi   "})
    assert response.status_code == 422