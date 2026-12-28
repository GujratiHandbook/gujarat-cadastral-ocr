#!/usr/bin/env python3
"""Standalone Offline / Direct-Vision Boundary for ujalvav-savani.

Replaces the legacy Minchi multi-provider free-API router (`bynara`, `zenmux`,
`bluesminds`, `nvidia-nim`) which caused Gujarati handwriting hallucinations and
429 retry loops. Provides offline-safe stubs for optional legacy callers so
`--from-json --replay-archive --skip-visual-qa` never hits AttributeError.
"""
import os
import threading
from typing import Dict, List, Optional, Tuple

WS = os.environ.get(
    "INTEL_WORKSPACE",
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
)
_THREAD_LOCAL = threading.local()
_LAST_USED_MODEL = "antigravity-direct-vision"


class OfflineVisionDisabledError(RuntimeError):
    """Raised when legacy remote free-API OCR is invoked in standalone mode."""


def last_model() -> str:
    return getattr(_THREAD_LOCAL, "last_model", _LAST_USED_MODEL)


def set_last_model(model: str) -> None:
    _THREAD_LOCAL.last_model = model


def get_vision_health() -> Dict:
    return {"mode": "standalone-direct-vision", "remote_free_api": False, "providers": {}}


def _discover_connector_http(*_args, **_kwargs) -> Optional[Tuple[str, str]]:
    return None


def provider_for(role: str = "ocr", **_kwargs) -> Optional[str]:
    return None


def rank_providers(*_args, **_kwargs) -> List[str]:
    return []


def call(*_args, **_kwargs) -> str:
    _THREAD_LOCAL.last_model = "disabled-offline"
    raise OfflineVisionDisabledError(
        "Legacy free Vision API fallback is disabled in standalone mode. "
        "Supply verified Direct-Vision JSON in extracted_json/ instead."
    )


def call_json(*_args, **_kwargs) -> Dict:
    call()
    return {}


def call_dual_consensus(*_args, **_kwargs) -> Tuple[str, str, Dict]:
    call()
    return ("", "", {})


def reset_local_state() -> List[str]:
    return []
