# References

Complete bibliographic record for every source cited in the codebase,
docstrings, and documentation of this project.

## Color science

- Li, C., Li, Z., Wang, Z., Xu, Y., Luo, M. R., Cui, G., Melgosa, M.,
  Brill, M. H., & Pointer, M. (2017). Comprehensive color solutions:
  CAM16, CAT16, and CAM16-UCS. _Color Research & Application, 42_(6),
  703–718. https://doi.org/10.1002/col.22131

- Mahy, M., Van Eycken, L., & Oosterlinck, A. (1994). Evaluation of
  uniform color spaces developed after the adoption of CIELAB and
  CIELUV. _Color Research & Application, 19_(2), 105–121.
  https://doi.org/10.1111/j.1520-6378.1994.tb00070.x

- Ottosson, B. (2020, December 23). _A perceptual color space for image
  processing_ [Blog post; matrices revised 2021-01-25].
  https://bottosson.github.io/posts/oklab/

- Sharma, G., Wu, W., & Dalal, E. N. (2005). The CIEDE2000
  color-difference formula: Implementation notes, supplementary test
  data, and mathematical observations. _Color Research & Application,
  30_(1), 21–30. https://doi.org/10.1002/col.20070

## Clustering

- Arthur, D., & Vassilvitskii, S. (2007). k-means++: The advantages of
  careful seeding. In _Proceedings of the Eighteenth Annual ACM-SIAM
  Symposium on Discrete Algorithms (SODA ’07)_ (pp. 1027–1035). Society
  for Industrial and Applied Mathematics.

- Efraimidis, P. S., & Spirakis, P. G. (2006). Weighted random sampling
  with a reservoir. _Information Processing Letters, 97_(5), 181–185.
  https://doi.org/10.1016/j.ipl.2005.11.003

## Standards and technical reports

- International Color Consortium. (2022). “Specification ICC.1:2022 (Profile
  version 4.4.0.0).” https://www.color.org/specification/ICC.1-2022-05.pdf

- CIE. (2001). _Improvement to industrial colour-difference evaluation_
  (CIE Technical Report No. 142-2001). CIE Central Bureau.
  https://cie.co.at/publications/improvement-industrial-colour-difference-evaluation

- International Electrotechnical Commission. (1999). _Multimedia systems
  and equipment – Colour measurement and management – Part 2-1: Colour
  management – Default RGB colour space – sRGB_ (IEC 61966-2-1:1999).

- International Organization for Standardization & CIE. (2019).
  _Colorimetry – Part 4: CIE 1976 L\*a\*b\* colour space_ (ISO/CIE
  11664-4:2019). https://www.iso.org/standard/74166.html

- W3C. (2023). _Web Content Accessibility Guidelines (WCAG) 2.2_ (W3C
  Recommendation). https://www.w3.org/TR/WCAG22/

- W3C. (n.d.). _CSS Color Module Level 4_ (W3C Working Draft). Retrieved
  September 1, 2026, from https://www.w3.org/TR/css-color-4/

## Software, algorithms, and data sets

- European Color Initiative. (2007). _ISO Coated v2 (ECI)_ [ICC profile,
  based on the FOGRA39 characterization data set]. ECI Offset 2009
  package. https://www.eci.org/doku.php?id=en:downloads

- International Color Consortium. (n.d.). _ICC characterization data
  registry_. Retrieved September 1, 2026, from
  https://www.color.org/registry2.xalter

- Somers, A. (2021). _APCA-W3: Accessible Perceptual Contrast Algorithm_
  (Algorithm version 0.0.98G-4g) [Computer software, beta]. Myndex
  Research. https://github.com/Myndex/apca-w3

## Notes

- The APCA entry documents the experimental contrast metric this project
  reports for research comparison; it is not a WCAG 2.2 conformance
  criterion and must not be cited as one.
- The ISO Coated v2 (ECI) profile is bundled in this repository;
  `src/color_analysis_tool/profiles/README.md` carries its provenance,
  license note, and checksum.
