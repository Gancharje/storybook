# Independent PR-04 — photo intake

Normalization is locally tested: 25 tests with actual Pillow; combined with PR-06 transport 53 tests passed. This follow-up adds the Asset/UploadBatch models, migration, transaction-scoped storage, immutable upload receipt, exact replay, per-file errors, project byte quota, cursor pagination and pre-analysis tombstone/removal API. New PostgreSQL tests are authored but not yet executed here: Django/PostgreSQL are absent locally. The independent CI branch has been enabled; no acceptance claim until CI is verified.

MVP decisions in this draft: batches of 1–8 files (client can repeat to 200), 2 GiB default project quota configurable via settings, count retained bytes against quota; no metadata extraction. Physical cleanup and sealed snapshot correction remain pending. Web upload UI, asset resolver registration, integration and full tests are still required. No AI calls or VPS changes. No credentials committed.
