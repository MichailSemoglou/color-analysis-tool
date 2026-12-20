"""Deprecated compatibility imports for analysis output writers.

This module remains available during the 4.x series and is scheduled for
removal in 5.0. Import output APIs from color_analysis_tool.io.
"""

from .io.exporters import (
    MAX_OUTPUT_COLORS,
    VALID_OUTPUT_FORMATS,
    save_analysis,
)
from .io.exporters import (
    _apca_json as _apca_json,
)
from .io.exporters import (
    _oklch_string as _oklch_string,
)
from .io.exporters import (
    _safe_output_stem as _safe_output_stem,
)
from .io.exporters import (
    _sanitize_display_name as _sanitize_display_name,
)
from .io.exporters import (
    _save_css as _save_css,
)
from .io.exporters import (
    _save_json as _save_json,
)
from .io.exporters import (
    _save_txt as _save_txt,
)
from .io.exporters import (
    _wcag_entry as _wcag_entry,
)
from .io.exporters import (
    _wcag_json as _wcag_json,
)

__all__ = ["MAX_OUTPUT_COLORS", "VALID_OUTPUT_FORMATS", "save_analysis"]
