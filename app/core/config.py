### Config.py : Centralized Settings Management
import os
from dataclasses import dataclass
from dotenv import load_dotenv

load_dotenv()


@dataclass(frozen=True)
class Settings:
    app_title: str = "Customer Inquiry Extractor API"
    app_version: str = "1.0.0"
    gemini_api_key : str = os.getenv("GEMINI_API_KEY","")
    gemini_model: str = os.getenv("GEMINI_MODEL","gemini-3.5-flash-lite")
    max_input_chars: int = 2000

settings = Settings()