import logging
from fastapi import Depends, FastAPI, HTTPException
from pydantic import ValidationError
from app.core.config import settings
from app.schemas import ExtractionResponse, MessageRequest
from app.services.extractor import InquiryExtractorService, get_extractor_service


logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


app = FastAPI(
    title=settings.app_title,
    version=settings.app_version,
    description=("Structured (JSON) information extraction service from messy customer messages using FastAPI, Pydantic, and Gemini Structured Outputs")
)
@app.get("/health", tags=["system"])
async def health_check():
    return {"status": "ok", "model": settings.gemini_model}

@app.post("/api/v1/extract", response_model=ExtractionResponse, tags=["extraction"])
async def extract_inquiry(
    request: MessageRequest,
    service: InquiryExtractorService = Depends(get_extractor_service),
):
    try:
        inquiry, usage = await service.extract(request.raw_message)

        missing_fields: list[str] = []
        if not inquiry.customer_name:
            missing_fields.append("customer_name")
        if not inquiry.phone_number:
            missing_fields.append("phone_number")

        return ExtractionResponse(
            data=inquiry,
            missing_fields=missing_fields,
            usage=usage,
        )
    except ValidationError as exc:
        logger.warning("Schema validation failed for model output: %s", exc)
        raise HTTPException(
            status_code=502,
            detail="Output from the model did not match the expected schema. Please check the model configuration and input message.",
        )
    except RuntimeError as exc:
        logger.error("Configuration error: %s", exc)
        raise HTTPException(status_code=500, detail=str(exc))
    except Exception as exc:
        logger.exception("Unexpected error during extraction")
        if getattr(exc, "code", None) == 429 or "429" in str(exc):
            raise HTTPException(
                status_code=429,
                detail="API rate limit exceeded. Please try again later.",
            )
        raise HTTPException(
            status_code=500,
            detail="An internal error occurred while processing the message.",
        )