"""Backward-compatible imports for analysis output writers."""

from .io.exporters import (
    MAX_OUTPUT_COLORS,
    VALID_OUTPUT_FORMATS,
    _apca_json,
    _oklch_string,
    _safe_output_stem,
    _sanitize_display_name,
    _save_css,
    _save_json,
    _save_txt,
    _wcag_entry,
    _wcag_json,
    save_analysis,
)

__all__ = [
    "MAX_OUTPUT_COLORS",
    "VALID_OUTPUT_FORMATS",
    "_apca_json",
    "_oklch_string",
    "_safe_output_stem",
    "_sanitize_display_name",
    "_save_css",
    "_save_json",
    "_save_txt",
    "_wcag_entry",
    "_wcag_json",
    "save_analysis",
]
