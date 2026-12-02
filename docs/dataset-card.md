# Dataset card: PG-19

## Identity and provenance

PG-19 is a long-document language-modeling corpus assembled from Project Gutenberg books published before 1919. The upstream repository includes `metadata.csv` and a full-dataset archive; the TFDS catalog describes book text, title, ID, link, and publication date. Upstream references: [PG-19 repository](https://github.com/google-deepmind/pg19) and [TFDS catalog](https://www.tensorflow.org/datasets/catalog/pg19).

## Partitions

| Split      |  Books | Intended use                          |
| ---------- | -----: | ------------------------------------- |
| Train      | 28,602 | Protocol and construction development |
| Validation |     50 | Configuration selection               |
| Test       |    100 | Frozen final evaluation               |

Never repartition the books or use test questions for tuning. Counts are upstream split counts, not local download counts.

## Processing and license

PG-19 reports removal of boilerplate license text and substitution of specified offensive words. The dataset release identifies Apache-2.0; individual source works may carry distinct terms, and public-domain status depends on jurisdiction. This repository currently stores only split metadata and no PG-19 text. Check each source record before redistribution.

## Known limitations

The collection is historical, contains substantial linguistic and cultural bias, and does not represent modern genres or populations. PG-19 is a language modeling corpus, not a literary question-answer dataset. The Rust acquisition manager creates selected-split manifests with object generations, byte lengths, MD5 checksums, and parsed title, publication-year, and Gutenberg-URL fields. The repository does not distribute PG-19 text. Acquired source files remain local; the upstream metadata catalog is checked by SHA-256 during offline verification. Metadata is not yet available as a separate analytical table.
