# Security Policy

## Supported Versions

Security fixes are applied to the latest release line. Older releases do not
receive patches.

| Version | Supported |
| ------- | --------- |
| 4.2.x   | Yes       |
| < 4.2   | No        |

## Reporting a Vulnerability

Report vulnerabilities through
[GitHub private vulnerability reporting](https://github.com/MichailSemoglou/color-analysis-tool/security/advisories/new).
Do not open a public issue for a vulnerability.

Include the affected version, steps to reproduce, and the impact you observe.
Reports are reviewed by the maintainer. This is a volunteer-maintained
project, so there is no guaranteed response time; accepted issues are fixed
on the main branch and released with the next patch.

## Scope Notes

- The tool parses untrusted image files through Pillow. Keep Pillow current:
  the dependency floor is raised when a security fix lands, and CI runs
  `pip-audit` on every push and pull request.
- Pillow 13.0.0 is affected by CVE-2026-137940 (GHSA-rr9w-vmjp-9cg9), an
  integer overflow in `ImageMath` integer division and modulo on mode `I`
  images. No fixed Pillow release is published as of 28 December 2026; the
  upstream fix is on Pillow main, and NVD names 13.1.0 as the fixed version.
  The package does not use `ImageMath`, so no accepted input reaches the
  affected operators. `scripts/check.py audit` passes
  `--ignore-vuln CVE-2026-137940` as a temporary acceptance measure; once a
  fixed release is published, the ignore must be removed and the Pillow floor
  raised to that release.
- Decompression-bomb protection uses Pillow’s default `Image.MAX_IMAGE_PIXELS`
  of 89,478,485 pixels (~89 MP), and the package never modifies
  `Image.MAX_IMAGE_PIXELS`. Images above that default are rejected before
  decoding, including the warning band between the default and twice the
  default (~179 MP): single-image analysis logs the clear resource-limit error
  and returns `None`, and batch processing records a failed outcome with that
  reason and continues. Pass `--allow-large-images` or `allow_large_images=True`
  to opt in to warning-band images up to twice the default; images above twice
  the default still fail, and `--max-pixels` and `--max-memory-mb`
  (`max_pixels` and `max_memory_mb`) tighten the effective limit without
  relaxing Pillow’s hard threshold. When `Image.MAX_IMAGE_PIXELS` is `None`,
  Pillow’s ceiling is disabled and explicit budgets still apply. Error messages
  name the actual pixel count, effective limit, source, and next step, and do
  not reproduce Pillow’s raw “decompression bomb DOS attack” wording. For WebP
  files, canvas dimensions parsed from the leading RIFF header bytes are
  checked against the effective limit before `Image.open` creates the decoder
  and allocates the canvas; canvases above twice Pillow’s default limit still
  use Pillow’s hard-limit error path.
- Pillow emits `Image.DecompressionBombWarning` during the lazy header read in
  `Image.open` and rechecks its global pixel limit while decoding some formats
  such as TIFF, GIF seek paths, and MPO. The package suppresses that warning
  during the brief serialized header read and, only when `--allow-large-images`
  (`allow_large_images=True`) permits a warning-band image, also during the
  subsequent serialized decode. Python warning filters are process-wide: each
  suppression window is serialized with a module lock among the package’s own
  calls, so it can still hide `DecompressionBombWarning` from unrelated threads
  that open images concurrently. Decoding and conversion for all other images
  run outside the lock and warning window so long image work does not block
  concurrent analyses or suppress unrelated warnings.
- Unbounded analysis (`max_colors=0`) enriches at most 4096 colors, file
  exports write at most 1000 colors, and DataFrame exports are not subject to
  the file-export cap and can contain up to 4096 colors.
  `--time-budget-seconds` (`time_budget_seconds`) is a cooperative per-image
  wall-clock budget checked at phase boundaries (after open and convert, after
  visible-color counting, before and after clustering, and before, during, and
  after color enrichment); image decoding and a single counting or clustering
  pass cannot be interrupted mid-step, so oversized or pathological inputs
  remain bounded primarily by the pixel and memory limits.
- Batch processing follows filesystem symlinks. Only analyze directories
  from sources you trust.
- Filenames are sanitized before they are embedded in generated reports,
  stylesheets, and token files.
