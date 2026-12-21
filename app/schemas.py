import re
from enum import Enum
from typing import Optional
from pydantic import BaseModel, Field, field_validator

import app

class UrgencyLevel(str, Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"

class MessageRequest(BaseModel):
    raw_message: str = Field(..., description="Raw, unstructured text of the customer's message", examples=["Hello, I have an issue with my order #12345. It hasn't arrived yet and I'm very frustrated Please help! call me +1-555-123-4567."])
    @field_validator("raw_message")
    @classmethod
    def strip_message(cls, value:str) -> str:
        cleaned = value.strip()
        if len(cleaned) < 5 :
            raise ValueError("Message is too short. Please provide a more detailed message.")
        return cleaned

class CustomerInquiry(BaseModel):
    customer_name: Optional[str] = Field(None, description="Name of the customer, if not available Set to Null")
    customer_email: Optional[str] = Field(None, description="Email address of the customer, if not available Set to Null")
    phone_number: Optional[str] = Field(None, description="Phone number of the customer, if not available Set to Null")
    need: Optional[str] = Field(None, min_length=5, description="Summary of the customer's need or request, if not available Set to Null")
    urgency_level: Optional[UrgencyLevel] = Field(None, description="Urgency level of the inquiry")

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

class TokenUsage(BaseModel):
    input_tokens: int = Field(0, description="Number of tokens used in the input message (Prompt + Structured Data, Schema)")
    output_tokens: int = Field(0, description="Number of tokens used in the output message (In JSON format)")
    total_tokens: int = Field(0, description="Total number of tokens used (input + output)")

class ExtractionResponse(BaseModel):
    data: CustomerInquiry
    missing_fields: list[str] = Field(
        default_factory=list,
        description="List of fields that were not extracted from the message",
    )
    usage: TokenUsage