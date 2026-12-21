from google import genai
from google.genai import types
from app.core.config import settings
from app.schemas import CustomerInquiry, TokenUsage

SYSTEM_INSTRUCTION = """
    "You are an accurate information extraction system for messy customer messages."
    "Extract only information that appears directly in the text, and never guess a name or contact number."
    "If a name or contact number is missing, set its value to null."
    "Determine the urgency level based on tone, time constraints, and problem severity."
"""


class InquiryExtractorService:
    def __init__(self):
        self._client: genai.Client | None = None
    def _get_client(self) -> genai.Client:
        if not settings.gemini_api_key:
            raise RuntimeError("Environment Variable GEMINI_API_KEY is not set. Please set it to your Google Gemini API key." \
            "You can obtain an API key from https://developers.google.com/console")
        if self._client is None:
            self._client = genai.Client(api_key=settings.gemini_api_key)
        return self._client
    async def extract(self, raw_message: str) -> tuple[CustomerInquiry, TokenUsage]:
        client = self._get_client()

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
        if not response.text:
            raise ValueError("No response received from the model. Please check your API key and model configuration.")
        inquiry = CustomerInquiry.model_validate_json(response.text)

        metadata = getattr(response, "usage_metadata", None)
        usage = TokenUsage(
            input_tokens=getattr(metadata, "prompt_token_count", 0) or 0,
            output_tokens=getattr(metadata, "candidates_token_count", 0) or 0,
            total_tokens=getattr(metadata, "total_token_count", 0) or 0,
        )
        return inquiry, usage

extractor_service = InquiryExtractorService()

def get_extractor_service() -> InquiryExtractorService:
    return extractor_service