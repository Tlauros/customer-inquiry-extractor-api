# Complete Code Walkthrough (`customer-inquiry-extractor-api`)

This guide explains **exactly how every file, class, decorator, and line of logic works** in this project, using plain English and step-by-step examples. It is designed both for anyone reading the repository for the first time and as a personal reference when revisiting the code later.

---

## 1. The Big Picture (A Simple Analogy)

Think of the entire API like a **smart customer reception desk**:

| File | Real-World Role | Core Responsibility |
| :--- | :--- | :--- |
| `app/core/config.py` | **Policy Binder** | Loads secrets and settings (`GEMINI_API_KEY`, model name, limits) in one locked place. |
| `app/schemas.py` | **Standard Forms & Rules** | Defines what incoming messages and outgoing JSON must look like, plus data-cleaning rules (like normalizing phone numbers). |
| `app/services/extractor.py` | **AI Specialist** | Talks to Gemini asynchronously, enforces Structured Outputs, validates the response, and counts tokens. |
| `app/main.py` | **Reception Manager (HTTP Layer)** | Exposes web endpoints (`/health`, `/api/v1/extract`), injects the specialist, checks missing fields, and translates errors into clean HTTP codes. |
| `tests/test_api.py` | **Safety Drill Inspector** | Replaces the real AI specialist with a fake one to test the whole API fast, offline, and for free. |

---

## 2. End-to-End Flow: What Happens to One Request?

Suppose a client sends this HTTP request:

```http
POST /api/v1/extract
Content-Type: application/json

{
  "raw_message": "  Hi, I'm Ali. Order #99 is broken! Call +1 (555) 234-5678  "
}
```

Here is the exact sequence of events inside the application:

```text
1. Client sends JSON body to POST /api/v1/extract
            │
            ▼
2. FastAPI parses the body into MessageRequest (app/schemas.py)
   - Strips spaces -> "Hi, I'm Ali. Order #99 is broken! Call +1 (555) 234-5678"
   - Checks length >= 5 (if not, immediately returns 422 and stops here)
            │
            ▼
3. FastAPI runs Depends(get_extractor_service) (app/main.py)
   - In production: receives the real InquiryExtractorService
   - In tests: receives FakeExtractorService via dependency_overrides
            │
            ▼
4. extract_inquiry() calls: await service.extract(request.raw_message)
            │
            ▼
5. InquiryExtractorService._get_client() (app/services/extractor.py)
   - Verifies GEMINI_API_KEY exists (otherwise raises RuntimeError -> 500)
   - Creates genai.Client ONLY on the first call, then reuses it
            │
            ▼
6. Calls Gemini asynchronously (client.aio.models.generate_content)
   - Passes system_instruction + raw_message + response_schema=CustomerInquiry
   - Sets response_mime_type="application/json" and temperature=0.1
   - Awaits response without blocking other incoming HTTP requests
            │
            ▼
7. Checks response.text is not empty (otherwise raises ValueError -> 500)
   Calls CustomerInquiry.model_validate_json(response.text)
   - Validates JSON structure, field types, Enum value, and min_length=5
   - Runs normalize_phone(): "+1 (555) 234-5678" -> "+15552345678"
   - If validation fails, raises ValidationError -> 502 Bad Gateway
            │
            ▼
8. Reads token counts safely from response.usage_metadata -> TokenUsage
   Returns tuple: (inquiry, usage)
            │
            ▼
9. extract_inquiry() checks missing_fields
   - Appends "customer_name" if empty/None
   - Appends "phone_number" if empty/None
            │
            ▼
10. Returns ExtractionResponse(data=inquiry, missing_fields=..., usage=usage)
    FastAPI validates outgoing shape against response_model and sends 200 OK JSON
```

---

## 3. File-by-File Detailed Explanation

### File 1: `app/core/config.py` — Centralized Settings

```python
import os
from dataclasses import dataclass
from dotenv import load_dotenv

load_dotenv()

@dataclass(frozen=True)
class Settings:
    app_title: str = "Customer Inquiry Extractor API"
    app_version: str = "1.0.0"
    gemini_api_key: str = os.getenv("GEMINI_API_KEY", "")
    gemini_model: str = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
    max_input_chars: int = 2000

settings = Settings()
```

#### Line-by-line breakdown
* **`load_dotenv()`**: Reads `KEY=VALUE` lines from your local `.env` file and places them into `os.environ` (the process environment). By default, it does **not** overwrite an environment variable that is already set in Windows or your terminal.
* **`@dataclass(frozen=True)`**:
  * `@dataclass` automatically writes boilerplate methods (`__init__`, `__repr__`, `__eq__`) based on the typed class fields.
  * `frozen=True` makes the object **read-only (immutable)**. If any code later tries `settings.gemini_model = "something-else"`, Python raises a `FrozenInstanceError`. This prevents accidental configuration bugs while the server is running.
* **`os.getenv("GEMINI_API_KEY", "")`**:
  * Looks up `GEMINI_API_KEY`. If it is missing, returns `""` (empty string) instead of crashing immediately at import time.
  * This design lets unit tests import `app.main` safely even without a `.env` file or API key.
* **`os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")`**:
  * Uses the `GEMINI_MODEL` value from `.env` if present; otherwise falls back to the hardcoded default string.
* **`max_input_chars: int = 2000`**:
  * Intended maximum message length stored centrally (see Section 6: it is currently not yet wired into `schemas.py`).
* **`settings = Settings()`**:
  * Creates **one shared instance** at module import time. Every other file simply imports `settings` instead of re-reading `.env`.
  * **Important subtlety:** Because field defaults run when the module is first imported, editing `.env` does **not** take effect during `uvicorn --reload`. You must fully stop (`Ctrl + C`) and restart `uvicorn`.

---

### File 2: `app/schemas.py` — Data Contracts & Validation

This file is powered by **Pydantic v2**. It serves two roles at once:
1. Guards incoming and outgoing HTTP data.
2. Defines the exact JSON schema sent to Gemini so the model knows what structure to generate.

#### A. `UrgencyLevel(str, Enum)`
```python
class UrgencyLevel(str, Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"
```
* **Why `Enum`?** Without it (`urgency_level: str`), an LLM might reply `"ASAP"`, `"Very Urgent"`, or `"High"` on different runs—breaking database filters and alerts. An `Enum` restricts the field to exactly 4 allowed values.
* **Why inherit from both `str` and `Enum`?** In Python and JSON serialization, it behaves like a plain string (`"high"`), rather than a raw enum wrapper.

#### B. `MessageRequest(BaseModel)` — Input Gatekeeper
```python
class MessageRequest(BaseModel):
    raw_message: str = Field(
        ...,
        description="Raw, unstructured text of the customer's message",
        examples=["Hello, I have an issue with my order #12345. ..."],
    )

    @field_validator("raw_message")
    @classmethod
    def strip_message(cls, value: str) -> str:
        cleaned = value.strip()
        if len(cleaned) < 5:
            raise ValueError("Message is too short. Please provide a more detailed message.")
        return cleaned
```
* **`BaseModel`**: Pydantic's core class for turning raw JSON into validated, typed Python objects.
* **`Field(...)`**: The ellipsis `...` means **required**—if a client omits `raw_message`, Pydantic rejects the request.
* **`examples=[...]`**: Populates the sample JSON shown in Swagger UI (`/docs`). This works safely here because `MessageRequest` is **never** passed to Gemini's `response_schema`.
* **`@field_validator("raw_message")` + `@classmethod`**:
  * Runs automatically whenever a `MessageRequest` is created (after confirming `raw_message` is a `str`).
  * `value.strip()` removes leading/trailing spaces, tabs, and newlines.
  * If fewer than 5 characters remain (e.g., `"   Hi   "` → `"Hi"` → length `2`), raising `ValueError` causes FastAPI to return **HTTP `422 Unprocessable Entity`** immediately—saving API tokens and avoiding useless calls to Gemini.
  * Whatever `strip_message` returns becomes the stored value of `request.raw_message`.

#### C. `CustomerInquiry(BaseModel)` — The Structured Output Schema
```python
class CustomerInquiry(BaseModel):
    customer_name: Optional[str] = Field(None, description="Name of the customer, if not available Set to Null")
    customer_email: Optional[str] = Field(None, description="Email address of the customer, if not available Set to Null")
    phone_number: Optional[str] = Field(None, description="Phone number of the customer, if not available Set to Null")
    need: Optional[str] = Field(None, min_length=5, description="Summary of the customer's need or request, if not available Set to Null")
    urgency_level: Optional[UrgencyLevel] = Field(None, description="Urgency level of the inquiry")
```
* **`Optional[str] = Field(None, ...)`**: Means "either a string or `None` (`null` in JSON), defaulting to `None`." Allowing `null` lets the model honestly leave missing facts empty instead of guessing or fabricating them.
* **`description="..."`**: Not just documentation for humans—when sent via `response_schema=CustomerInquiry`, these descriptions act as inline instructions telling Gemini what belongs in each field.
* **`min_length=5` on `need`**: If `need` is non-null, Pydantic requires at least 5 characters. (Watch out: if Gemini ever returns a valid 3–4 character summary, Pydantic will reject the whole response with `ValidationError` → `502`.)
* **No `examples` on `urgency_level`**: The `google-genai` SDK's internal `Schema` model forbids the `examples` property (`extra_forbidden`). Leaving it out prevents a `ValidationError` before Gemini is even called.

#### D. `normalize_phone` — Custom Cleaning Validator
```python
@field_validator("phone_number")
@classmethod
def normalize_phone(cls, value: Optional[str]) -> Optional[str]:
    if value is None:
        return None
    digits_map = str.maketrans("01234567890123456789", "01234567890123456789")
    translated = value.translate(digits_map).strip()
    has_plus = translated.startswith("+")
    digits_only = re.sub(r"\D", "", translated)
    if len(digits_only) < 7:
        return None
    return f"+{digits_only}" if has_plus else digits_only
```
Step-by-step behavior:
1. **`if value is None: return None`**: Leaves missing phone numbers untouched.
2. **`digits_map` + `.translate(...)`**: Designed to translate non-ASCII digits into standard English `0-9` digits (currently a no-op; see Section 6).
3. **`has_plus = translated.startswith("+")`**: Remembers whether the number began with an international `+` sign before symbols are stripped.
4. **`re.sub(r"\D", "", translated)`**: Uses regex `\D` ("any character that is **not** a digit `0-9`") and deletes spaces, hyphens, parentheses, dots, and `+`.
5. **`if len(digits_only) < 7: return None`**: Discards short fragments (like order numbers or extensions) that cannot be real phone numbers.
6. **`return f"+{digits_only}" if has_plus else digits_only`**: Reattaches `+` only if the original string started with it.

Concrete examples of what `normalize_phone` produces:

| Raw Value | `has_plus` | `digits_only` | Final Output |
| :--- | :---: | :--- | :--- |
| `"+1 (555) 234-5678"` | `True` | `"15552345678"` | `"+15552345678"` |
| `"+1-555-123-4567"` | `True` | `"15551234567"` | `"+15551234567"` |
| `"0533 123 4567"` | `False` | `"05331234567"` | `"05331234567"` |
| `"ext 42"` | `False` | `"42"` (length 2 < 7) | `None` |
| `None` | — | — | `None` |

#### E. `TokenUsage` and `ExtractionResponse`
* **`TokenUsage`**: Records `input_tokens`, `output_tokens`, and `total_tokens` (all defaulting to `0`). A token is the basic unit a language model processes—a character, a word, or part of a word (like `-tion`)[cite: 2]—and API billing/limits are measured in tokens.
* **`ExtractionResponse`**: The top-level response contract containing `data` (`CustomerInquiry`), `missing_fields` (`list[str]`), and `usage` (`TokenUsage`).
  * **Why `default_factory=list` instead of `= []`?** In Python, sharing a single mutable list object across multiple model instances can cause bugs. `default_factory=list` guarantees a brand-new empty list `[]` is created for every response.

---

### File 3: `app/services/extractor.py` — Gemini Integration Layer

Keeping all AI SDK code inside `services/extractor.py` enforces **separation of concerns**: `main.py` only speaks HTTP, while `extractor.py` only speaks Gemini. If you switch to another LLM provider later, you mostly rewrite just this file.

#### A. `SYSTEM_INSTRUCTION`
Sets strict rules before the user's message is read:
* Extract only facts explicitly stated in the text.
* Never guess missing names or contact numbers—return `null` instead.
* Infer `urgency_level` from tone, deadlines/time constraints, and severity.

#### B. Lazy Client Initialization (`_get_client`)
```python
class InquiryExtractorService:
    def __init__(self):
        self._client: genai.Client | None = None

    def _get_client(self) -> genai.Client:
        if not settings.gemini_api_key:
            raise RuntimeError(...)
        if self._client is None:
            self._client = genai.Client(api_key=settings.gemini_api_key)
        return self._client
```
* **What "lazy" means:** Instead of connecting to Google when the file is imported, `self._client` starts as `None`. The client is created only when the first real `extract()` call happens.
* **Two big benefits:**
  1. Running `pytest` works seamlessly even with no API key configured.
  2. Creating `genai.Client` once and caching it on `self._client` avoids rebuilding the HTTP client on every single request.
* If `GEMINI_API_KEY` is missing or empty, it raises a clear `RuntimeError` rather than letting a confusing authentication failure occur deeper in the SDK.

#### C. `async def extract(...)`
```python
response = await client.aio.models.generate_content(
    model=settings.gemini_model,
    contents=raw_message,
    config=types.GenerateContentConfig(
        system_instruction=SYSTEM_INSTRUCTION,
        response_mime_type="application/json",
        response_schema=CustomerInquiry,
        temperature=0.1,
    ),
)
```
* **`async` / `await` + `client.aio`**:
  * Calling Gemini over the internet takes hundreds of milliseconds to seconds.
  * Think of a waiter at a restaurant: with **sync** code, the waiter stands frozen by the kitchen window until Dish #1 is cooked before greeting Table #2. With **`async`/`await`**, the waiter submits the order and immediately serves Table #2 while Gemini works.
  * `client.aio` is the `google-genai` SDK's asynchronous interface.
* **`GenerateContentConfig` settings**:
  * `response_mime_type="application/json"`: Forces pure JSON output (no conversational intro like *"Sure! Here is the JSON:"* and no ```` ```json ```` fences).
  * `response_schema=CustomerInquiry`: Passes your Pydantic class directly so Gemini is structurally constrained to follow those exact keys, types, and enum values.
  * `temperature=0.1`: Controls randomness. Higher values (e.g., `1.0`) encourage creative variety; low values (`0.0–0.2`) keep extraction focused, consistent, and factual.

#### D. Double Validation & Safe Token Extraction
```python
if not response.text:
    raise ValueError("No response received from the model. ...")

inquiry = CustomerInquiry.model_validate_json(response.text)

metadata = getattr(response, "usage_metadata", None)
usage = TokenUsage(
    input_tokens=getattr(metadata, "prompt_token_count", 0) or 0,
    output_tokens=getattr(metadata, "candidates_token_count", 0) or 0,
    total_tokens=getattr(metadata, "total_token_count", 0) or 0,
)
return inquiry, usage
```
* **`if not response.text`**: Guards against empty responses (for example, if a safety filter blocked output).
* **`CustomerInquiry.model_validate_json(response.text)`** (Defense in Depth): Even though Gemini was given `response_schema`, your backend never blindly trusts external output. Parsing via Pydantic verifies every field type, `Enum` constraint, and `min_length=5`, **and triggers `normalize_phone()`**.
* **Why `getattr(metadata, "prompt_token_count", 0) or 0` uses `0` twice:**
  * If `metadata` is `None` or lacks the attribute, `getattr(..., 0)` returns `0`.
  * If the attribute **exists** but its value is `None`, `getattr(..., 0)` returns `None`—and `or 0` converts that `None` into `0` so `TokenUsage` (which expects `int`) never crashes.

#### E. Provider Function for Dependency Injection
```python
extractor_service = InquiryExtractorService()

def get_extractor_service() -> InquiryExtractorService:
    return extractor_service
```
Exposing a small function (`get_extractor_service`) rather than calling the global `extractor_service` directly inside `main.py` allows FastAPI's `Depends()` system—and `pytest`—to cleanly swap the real service for a fake one without modifying production code.

---

### File 4: `app/main.py` — HTTP Endpoints & Error Handling

#### A. Logging & App Setup
* **`logging.basicConfig(level=logging.INFO)`** and **`logger = logging.getLogger(__name__)`**: Creates a named logger (`app.main`) that records severity levels (`INFO`, `WARNING`, `ERROR`). Unlike `print()`, logs let you inspect full server-side tracebacks safely without exposing internal details to end users.
* **`app = FastAPI(...)`**: Creates the web application and populates title, version, and description in Swagger UI (`/docs`).

#### B. `GET /health`
Returns `{"status": "ok", "model": settings.gemini_model}`. A lightweight check to confirm the server is alive and see which model is configured—without calling Gemini or spending tokens.

#### C. `POST /api/v1/extract`
```python
@app.post("/api/v1/extract", response_model=ExtractionResponse, tags=["extraction"])
async def extract_inquiry(
    request: MessageRequest,
    service: InquiryExtractorService = Depends(get_extractor_service),
):
```
* **`response_model=ExtractionResponse`**: Guarantees the outgoing JSON matches `ExtractionResponse` and automatically documents it in `/docs`.
* **`request: MessageRequest`**: FastAPI parses the incoming JSON body, runs Pydantic validators, and automatically returns `422` if invalid—your function body never even executes on bad input.
* **`service = Depends(get_extractor_service)`**: **Dependency Injection**. Before running `extract_inquiry`, FastAPI invokes `get_extractor_service()` and passes the returned object into `service`.

#### D. `missing_fields` Check
```python
missing_fields: list[str] = []
if not inquiry.customer_name:
    missing_fields.append("customer_name")
if not inquiry.phone_number:
    missing_fields.append("phone_number")
```
Using `if not ...` catches both `None` and empty strings `""`. Downstream tools (like a CRM or chatbot) can read `missing_fields` and automatically ask the customer for the missing details.

#### E. Error-Handling Strategy (`try / except`)
Exceptions are ordered from **most specific to most general** (Python stops at the first matching `except` block):

| Exception Caught | HTTP Status | What It Means & What the Client Sees |
| :--- | :---: | :--- |
| FastAPI body validation (before `try`) | `422` | Client sent invalid JSON or a message shorter than 5 non-space chars. |
| `ValidationError` | `502 Bad Gateway` | Either Gemini's JSON failed `CustomerInquiry` validation, or SDK schema conversion failed. Logged as `WARNING`. |
| `RuntimeError` | `500 Internal Server Error` | Configuration problem (e.g., `GEMINI_API_KEY` missing). Returns `str(exc)` and logs as `ERROR`. |
| `Exception` with code/text `429` | `429 Too Many Requests` | Gemini rate limit exceeded. Tells the caller to retry later. |
| Any other `Exception` | `500 Internal Server Error` | Unexpected crash. `logger.exception(...)` prints the full traceback **only** in server logs; the client receives a safe generic message so secrets never leak. |

---

### File 5: `tests/test_api.py` — Offline Automated Testing

#### How Mocking Works Without Internet or API Keys
* **`TestClient(app)`**: Runs HTTP requests directly against the FastAPI app in memory—no `uvicorn` server, no open port, no external network.
* **`FakeExtractorService`**: Implements the exact same method signature (`async def extract(self, raw_message: str) -> tuple[CustomerInquiry, TokenUsage]`) as the real service, but returns a fixed `CustomerInquiry` and hardcoded `TokenUsage(120, 45, 165)`.
* **`app.dependency_overrides[get_extractor_service] = lambda: FakeExtractorService(fake_inquiry)`**:
  * Tells FastAPI: *"Whenever a route asks for `Depends(get_extractor_service)`, call this `lambda` instead."*
  * `lambda: ...` creates a tiny zero-argument function that FastAPI can invoke on each request.
* **`try / finally: app.dependency_overrides.clear()`**:
  * Guarantees the override is wiped out **even if an assertion fails**. Without `finally`, a fake service could leak into subsequent tests.

#### What Each of the 4 Tests Verifies
1. **`test_health_check`**: `GET /health` returns HTTP `200` with `{"status": "ok", ...}`.
2. **`test_extract_normalizes_phone_number`**: Confirms phone format `"+1 (555) 234-5678"` becomes `"+15552345678"`, `urgency_level` serializes to `"critical"`, `missing_fields` is `[]`, and `usage.total_tokens` is `165`.
3. **`test_extract_reports_missing_fields`**: Confirms that when `customer_name` and `phone_number` are `None`, `missing_fields` equals `["customer_name", "phone_number"]`.
4. **`test_extract_rejects_short_whitespace_message`**: Confirms `"   Hi   "` strips to `"Hi"` (length `2 < 5`) and returns HTTP `422` without needing any service override (because FastAPI stops it before calling `extract_inquiry`).

---

## 4. Concrete Error-Path Examples

* **Short input (`"   Hi   "`)**:
  `MessageRequest.strip_message()` strips spaces → `"Hi"` (len 2 < 5) → raises `ValueError` → FastAPI returns **`422 Unprocessable Entity`**. Gemini is never called.
* **Missing `GEMINI_API_KEY`**:
  `extract()` calls `_get_client()` → `settings.gemini_api_key` is `""` → raises `RuntimeError` → caught in `main.py` → returns **`500 Internal Server Error`** with the setup message.
* **Model returns invalid JSON or breaks schema**:
  `CustomerInquiry.model_validate_json()` raises `ValidationError` → caught in `main.py` → logs warning → returns **`502 Bad Gateway`**.
* **Too many requests in a short window**:
  `google-genai` raises an error containing `429` → caught by the `except Exception` block → returns **`429 Too Many Requests`**.

---

## 5. Quick Glossary of Key Concepts

* **Dependency Injection (`Depends`)**: Passing helper objects (like the AI service) *into* an endpoint instead of hardcoding them inside, making code modular and easy to test.
* **Lazy Initialization**: Delaying the creation of an expensive or credential-dependent object (`genai.Client`) until it is actually needed.
* **Structured Outputs (`response_schema`)**: Constraining an LLM at generation time to emit valid JSON matching a strict schema, rather than hoping a text prompt alone keeps the format clean.
* **Defense in Depth**: Re-validating Gemini's output in Python with `model_validate_json()` even after enabling Structured Outputs.
* **Singleton Pattern**: Creating one shared instance of `Settings` and `InquiryExtractorService` and reusing it across requests.
* **Token**: The smallest text unit a model reads or writes (a character, word, or subword)[cite: 2]; tracked via `usage_metadata` to measure cost and context size.

---

## 6. Minor Quirks in the Current Code (Optional Cleanups)

These do not break the working demo, but are worth knowing about when refactoring:

1. **`digits_map` in `app/schemas.py` is currently a no-op**: `str.maketrans("01234567890123456789", "01234567890123456789")` maps ASCII digits to themselves. Either remove those two lines or restore non-ASCII digits (e.g., Persian/Arabic `"۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩"`) if needed.
2. **Unused import in `app/schemas.py`**: Line 6 (`import app`) is unused and can be deleted.
3. **`customer_email` is not checked in `missing_fields`**: `app/main.py` only flags missing `customer_name` and `phone_number`. If you want missing emails reported too, add `if not inquiry.customer_email: missing_fields.append("customer_email")` and update `test_extract_reports_missing_fields` (and `test_extract_normalizes_phone_number`, since it currently omits `customer_email`).
4. **`max_input_chars` in `app/core/config.py` is unused**: To enforce it, import `settings` in `app/schemas.py` and add `max_length=settings.max_input_chars` to `MessageRequest.raw_message`.
5. **Default fallback model & setup link**: `config.py` still defaults to `"gemini-3.5-flash-lite"` if `GEMINI_MODEL` is unset in `.env`, and the `RuntimeError` message in `extractor.py` points to `[developers.google.com/console](https://developers.google.com/console)` rather than Google AI Studio (`aistudio.google.com`)[cite: 3].
6. **Extra literal quotes in `SYSTEM_INSTRUCTION`**: Because the text sits inside triple quotes (`"""`), the double quotes (`"`) wrapping each line are sent verbatim to Gemini; removing them makes the prompt cleaner.
7. **Subtle test limitation in `test_extract_normalizes_phone_number`**: `normalize_phone` runs immediately when `fake_inquiry = CustomerInquiry(...)` is constructed in the test, *before* the request even hits `main.py`. So the test confirms `normalize_phone` works on `CustomerInquiry`, though it wouldn't catch a bug if `extractor.py` stopped calling `model_validate_json`.
