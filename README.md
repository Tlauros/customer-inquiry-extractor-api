# Customer Inquiry Extractor API

A backend API built with **FastAPI**, **Pydantic v2**, and the **Google GenAI SDK (`google-genai`)** that turns messy, unstructured customer messages into clean, validated **JSON** using **Gemini Structured Outputs**.

---

## The Problem (In Simple Words)

Customers rarely write neat forms. They send messages like:

> *"Hello its jafar james and my email is test@gmail.com, I have an issue with my order #12345. It hasn't arrived yet and I'm very frustrated Please help! call me +1-555-123-4567."*

If you ask a normal LLM to extract details from that text, it might reply with extra chatter (*"Sure! Here is the info..."*), change field names, or format the phone number differently every time. That breaks databases, CRMs, and automated alerts.

**What this API does:** It acts like a strict translator between a messy message and your backend system. You send raw text in, and you are guaranteed to get back a clean JSON object with exact field names, normalized values, missing-field flags, and token usage stats.

---

## Screenshots (Swagger UI Demo)

### 1. Customer Message Input (`POST /api/v1/extract`)
![Customer message input in Swagger UI](docs/Test_Message_from_customer.png)

### 2. Clean Structured JSON Result
![Structured JSON output returned by the API](docs/Result.png)

---

## How It Works (Step-by-Step)

```text
Raw Customer Message (JSON)
          │
          ▼
1. FastAPI + MessageRequest (app/main.py & app/schemas.py)
   Checks input length & trims extra whitespace
   (returns 422 if invalid)
          │
          ▼
2. InquiryExtractorService (app/services/extractor.py)
   Sends the message + system instructions + CustomerInquiry schema
   to Gemini using async/await and Structured Outputs
          │
          ▼
3. Pydantic v2 Validation (app/schemas.py)
   Parses model JSON, enforces field types & Enum values,
   and cleans the phone number via @field_validator
          │
          ▼
4. Clean API Response (ExtractionResponse)
   Returns structured data + missing_fields + token usage
```

### What Each File Does

| File | Responsibility |
| :--- | :--- |
| `app/main.py` | Defines the FastAPI app, endpoints (`GET /health`, `POST /api/v1/extract`), missing-field checks, and clean HTTP error handling (`422`, `429`, `500`, `502`). |
| `app/schemas.py` | Holds all Pydantic v2 models (`MessageRequest`, `CustomerInquiry`, `TokenUsage`, `ExtractionResponse`), the `UrgencyLevel` enum, and custom validators. |
| `app/core/config.py` | Loads environment variables (`GEMINI_API_KEY`, `GEMINI_MODEL`) from `.env` in one centralized place using a frozen `Settings` dataclass. |
| `app/services/extractor.py` | Connects to Gemini asynchronously (`client.aio`), enforces `response_schema=CustomerInquiry`, validates the JSON output, and extracts token counts. |
| `tests/test_api.py` | Runs 4 automated `pytest` checks using a fake extractor service (FastAPI `dependency_overrides`), so tests pass locally without internet or a real API key. |

---

## Key Concepts Demonstrated

* **Structured Outputs (`response_mime_type` + `response_schema`):** Instead of asking the model nicely in a prompt to output JSON, the API passes the `CustomerInquiry` Pydantic class directly to Gemini so the response strictly follows the defined schema.
* **Deep Pydantic v2 Validation:**
  * `Field(description=...)` guides the model on what belongs in each field.
  * `Optional[...]` allows missing details to safely become `null` instead of forcing the model to guess.
  * `Enum` (`UrgencyLevel`) restricts urgency strictly to `"low"`, `"medium"`, `"high"`, or `"critical"`.
  * `@field_validator` cleans and validates data in Python (for example, turning `+1-555-123-4567` into `+15551234567`, and stripping leading/trailing whitespace from incoming messages).
* **Token Usage Tracking:** Every response reports `input_tokens`, `output_tokens`, and `total_tokens` from Gemini's `usage_metadata`, making cost and context-window usage visible on every call.
* **Async Architecture (`async`/`await`):** Uses `client.aio.models.generate_content(...)` so the server does not block while waiting for the external API response.
* **Lazy API Client Initialization:** The Gemini client is created only when a real extraction request runs (not when importing the module), which keeps unit tests fast and isolated.

---

## Output Schema (`CustomerInquiry`)

| Field | Type | Description |
| :--- | :--- | :--- |
| `customer_name` | `string \| null` | Customer's name if mentioned in the message, otherwise `null`. |
| `customer_email` | `string \| null` | Customer's email address if mentioned, otherwise `null`. |
| `phone_number` | `string \| null` | Normalized phone number if mentioned (e.g., `+15551234567`), otherwise `null`. |
| `need` | `string \| null` | Short summary of the customer's issue or request. |
| `urgency_level` | `"low" \| "medium" \| "high" \| "critical" \| null` | Priority level inferred from tone, impact, and timing. |

---

## Simple Examples

### Example 1: Full Message (Real API Response)

**Request (`POST /api/v1/extract`):**
```json
{
  "raw_message": "Hello its jafar james and my email is test@gmail.com, I have an issue with my order #12345. It hasn't arrived yet and I'm very frustrated Please help! call me +1-555-123-4567."
}
```

**Response (`200 OK`):**
```json
{
  "data": {
    "customer_name": "jafar james",
    "customer_email": "test@gmail.com",
    "phone_number": "+15551234567",
    "need": "Order #12345 has not arrived yet",
    "urgency_level": "high"
  },
  "missing_fields": [],
  "usage": {
    "input_tokens": 138,
    "output_tokens": 81,
    "total_tokens": 219
  }
}
```
Notice how the messy phone number `+1-555-123-4567` is cleaned to `+15551234567`, the frustrated tone and missing order map to `"high"` urgency, and exact token consumption (`219` tokens) is returned.

### Example 2: Message With Missing Contact Details (Illustrative)

**Request (`POST /api/v1/extract`):**
```json
{
  "raw_message": "Hi, could you send me the pricing list for the enterprise plan?"
}
```

**Response (`200 OK`):**
```json
{
  "data": {
    "customer_name": null,
    "customer_email": null,
    "phone_number": null,
    "need": "Inquiry about enterprise plan pricing",
    "urgency_level": "low"
  },
  "missing_fields": ["customer_name", "phone_number"],
  "usage": {
    "input_tokens": 120,
    "output_tokens": 45,
    "total_tokens": 165
  }
}
```
Because `missing_fields` flags what is missing, a bot or CRM can automatically reply and ask the customer for their name and phone number.

---

## Error Handling

| HTTP Status | Meaning |
| :--- | :--- |
| `422 Unprocessable Entity` | Input failed validation (e.g., message too short or whitespace-only). |
| `429 Too Many Requests` | Gemini API rate limit reached (common on free tier bursts). |
| `502 Bad Gateway` | Model output (or schema conversion) failed Pydantic validation. |
| `500 Internal Server Error` | Missing/invalid server configuration (e.g., `GEMINI_API_KEY`) or unexpected failure. |

---

## Project Structure

```text
customer-inquiry-extractor-api/
├── app/
│   ├── core/
│   │   ├── __init__.py
│   │   └── config.py              # Environment settings
│   ├── services/
│   │   ├── __init__.py
│   │   └── extractor.py           # Gemini Structured Outputs client
│   ├── __init__.py
│   ├── main.py                    # FastAPI routes & error handling
│   └── schemas.py                 # Pydantic v2 models & validators
├── docs/
│   ├── Test_Message_from_customer.png
│   └── Result.png
├── tests/
│   ├── __init__.py
│   └── test_api.py                # Mocked API tests (pytest)
├── .env.example                   # Safe template for env variables
├── .gitignore                     # Excludes .env, venv/, caches
├── requirements.txt
└── README.md
```

---

## Quick Start

### 1. Clone and create a virtual environment
```bash
git clone [https://github.com/](https://github.com/)Tlauros/customer-inquiry-extractor-api.git
cd customer-inquiry-extractor-api
python -m venv venv
```

Activate the virtual environment:
* **Windows (Command Prompt):**
  ```cmd
  venv\Scripts\activate.bat
  ```
* **macOS / Linux:**
  ```bash
  source venv/bin/activate
  ```

### 2. Install dependencies
```bash
pip install -r requirements.txt
```

### 3. Configure environment variables
Copy `.env.example` to `.env` and fill in your key from Google AI Studio:
```env
GEMINI_API_KEY=your_gemini_api_key_here
GEMINI_MODEL=gemini-3.5-flash-lite
```
> **Security note:** Never commit your `.env` file to GitHub. Keep `.env` listed in `.gitignore`.

### 4. Run the server
```bash
uvicorn app.main:app --reload
```
Open interactive documentation in your browser:
* **Swagger UI:** `http://127.0.0.1:8000/docs`
* **Health Check:** `http://127.0.0.1:8000/health`

### 5. Run automated tests
No API key or internet connection is required:
```bash
python -m pytest -v
```
Tests verify:
1. `GET /health` returns `200 OK`.
2. Phone number normalization works and token usage is included.
3. Missing contact fields are reported in `missing_fields`.
4. Short whitespace-only messages are rejected with `422`.

---

## Implementation Notes & Lessons Learned

* **Keep `examples=[...]` off `response_schema` fields:** Passing `examples` on a field inside a Pydantic model sent directly to Gemini's `response_schema` triggered a schema `extra_forbidden` validation error in `google-genai`. Examples are kept only on `MessageRequest` (for Swagger UI).
* **Use pure ASCII API keys in `.env`:** Non-ASCII placeholder text in `GEMINI_API_KEY` causes an `x-goog-api-key` header encoding error (`UnicodeEncodeError`).

---

## Roadmap
- [ ] Track `customer_email` inside `missing_fields` (if not already enabled)
- [ ] Add `Dockerfile` for one-command deployment
- [ ] Add GitHub Actions CI to run `pytest` on every push
- [ ] Support batch extraction (`POST /api/v1/extract/batch`)
- [ ] Add an evaluation script across diverse messy customer messages
