# Security Policy

## Supported Versions

Security fixes are applied to the latest release line. Older releases do not
receive patches.

| Version | Supported |
| ------- | --------- |
| 3.4.x   | Yes       |
| < 3.4   | No        |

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
- Decompression-bomb protection uses Pillow's default `Image.MAX_IMAGE_PIXELS`
  of 89,478,485 pixels (~89 MP): larger images trigger a warning, and images
  above twice that limit (~179 MP) raise `DecompressionBombError` and are
  skipped. The package does not change Pillow's global limit on import.
- Batch processing follows filesystem symlinks. Only analyze directories
  from sources you trust.
- Filenames are sanitized before they are embedded in generated reports,
  stylesheets, and token files.
