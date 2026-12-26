"""LangBridge — translate common teaching code between 23 targets (20 languages + B + x86-64 assembly + machine code)."""

from .converter import LANGUAGES, convert, detect_language, normalize_language
from .ir import ConversionError, ConversionResult

__version__ = "0.2.0"
__all__ = ["LANGUAGES", "convert", "detect_language", "normalize_language",
           "ConversionError", "ConversionResult", "__version__"]
