# Bundled ICC profile: ISO Coated v2 (ECI)

`ISOcoated_v2_eci.icc` is the “ISO Coated v2 (ECI)” profile published by
the European Color Initiative. It is built on the FOGRA39 characterization
data set, which represents commercial offset printing on gloss or matte
coated paper according to ISO 12647-2:2004/Amd 1, and is the default
destination profile for `ColorConverter.rgb_to_cmyk(method="icc")`. It is
also the assumed source profile for untagged CMYK input images.

## Source

- Publisher: European Color Initiative (ECI), www.eci.org
- Package: “ECI Offset 2009” (`eci_offset_2009.zip`), ECI downloads page,
  https://www.eci.org/doku.php?id=en:downloads
- Profile date: 2007-03-01
- The file is shipped unmodified. SHA-256:
  `128dc02f7246cc3807af0323695379f64151a8f27a587736acc59f8b6ce894b8`

## License note

ECI distributes its ICC profiles free of charge. The ECI profile license
permits the profiles to be used, embedded, exchanged, and shared without
restriction; they may not be altered or sold without written permission
of ECI. This repository ships the profile unmodified, alongside this
attribution. The copyright tag embedded in the profile credits the
profiling software vendor: “PrintOpen 5.2.0 - (c) Copyright 2000-2006
Heidelberger Druckmaschinen AG. All Rights Reserved.”

FOGRA39 characterization data is registered in the ICC Characterization
Data Registry.
