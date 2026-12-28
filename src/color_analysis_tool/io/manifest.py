"""JSON run manifests for batch processing."""

import json
import logging
from pathlib import Path
from typing import TYPE_CHECKING, cast

from .._version import __version__
from ..provenance import ANALYSIS_LIMITATIONS, analysis_assumptions
from .exporters import _write_texts_atomic

if TYPE_CHECKING:
    from ..analyzer import BatchResult

logger = logging.getLogger(__name__)


def write_batch_manifest(
    output_dir: Path,
    input_dir: Path,
    result: "BatchResult",
    options: dict[str, object],
) -> Path:
    """Write a deterministic batch manifest and return its path.

    Args:
        output_dir: Destination directory for batch-manifest.json.
        input_dir: Base directory used to relativize input paths.
        result: Structured outcomes, output checksums, and summary counts.
        options: Effective batch options with JSON-ready values.

    Returns:
        Path to the written manifest.

    Raises:
        OSError: If the manifest cannot be written.
    """
    inputs = [outcome.path.relative_to(input_dir).as_posix() for outcome in result.outcomes]
    data = {
        "schema_version": "1.0",
        "software_version": __version__,
        "input_directory": str(input_dir),
        "output_directory": str(output_dir),
        "options": options,
        "limitations": list(ANALYSIS_LIMITATIONS),
        "assumptions": list(
            analysis_assumptions(
                cast(str, options.get("alpha_policy", "visible")),
                cast(str | None, options.get("background")),
            )
        ),
        "summary": {
            "total": result.total,
            "succeeded": result.succeeded,
            "failed": len(result.failed),
            "skipped": result.skipped,
        },
        "inputs": inputs,
        "outcomes": [
            {
                "input": relative_path,
                "status": outcome.status,
                "reason": outcome.reason,
                "outputs": [
                    {
                        "output": output.path.relative_to(output_dir).as_posix(),
                        "sha256": output.sha256,
                    }
                    for output in outcome.outputs
                ],
            }
            for relative_path, outcome in zip(inputs, result.outcomes)
        ],
    }
    output_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = output_dir / "batch-manifest.json"
    _write_texts_atomic([(manifest_path, json.dumps(data, indent=2))])
    logger.info(f"Batch manifest saved to {manifest_path}")
    return manifest_path
