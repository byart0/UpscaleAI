# Final Test Report

## Scope and Current Frontend Checks

This report distinguishes historical verification from checks run for the current UI/documentation changes.

| Check                           | Result         | Evidence                                                                        |
| ------------------------------- | -------------- | ------------------------------------------------------------------------------- |
| Frontend lint                   | **PASS**       | `npm run lint`                                                                  |
| Frontend formatting             | **PASS**       | `npm run format:check`                                                          |
| Frontend automated tests        | **PASS**       | `npm test` — 28/28 passed, including the new completion-message regression test |
| Frontend production build       | **PASS**       | `npm run build` — Vite 6.4.6 build completed                                    |
| Current backend automated suite | **NOT TESTED** | No backend implementation was changed in this update                            |

The current frontend result is 28/28. It is not added to the earlier 99-test total because the backend suite was not rerun in this update.

## Previous Automated Verification

| Check                                             | Result   | Evidence                                                                                                                                                                                   |
| ------------------------------------------------- | -------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| Backend Django tests                              | **PASS** | Previous run: 72/72                                                                                                                                                                        |
| Frontend tests                                    | **PASS** | Previous run: 27/27                                                                                                                                                                        |
| Previous combined automated tests                 | **PASS** | 99 passed at that earlier verification point                                                                                                                                               |
| GitHub Actions CI #9                              | **PASS** | Successful run for commit `5ad3ec3`                                                                                                                                                        |
| CI backend lint and formatting                    | **PASS** | Ruff check and Ruff format check                                                                                                                                                           |
| CI frontend lint, formatting, tests, and build    | **PASS** | Historical CI #9 result                                                                                                                                                                    |
| CI PostgreSQL and Redis readiness                 | **PASS** | Historical CI #9 result                                                                                                                                                                    |
| CI migrations and HTTP health check               | **PASS** | Historical CI #9 result                                                                                                                                                                    |
| CI PostgreSQL and Redis smoke tests               | **PASS** | Historical CI #9 result                                                                                                                                                                    |
| CI image build and non-root UID/GID `10001:10001` | **PASS** | Historical CI #9 result                                                                                                                                                                    |
| CI sensitive-file exclusion                       | **PASS** | Environment and media files absent from the built image                                                                                                                                    |
| CI temporary resource cleanup                     | **PASS** | Cleanup step ran for its disposable containers/network                                                                                                                                     |
| Repository/history secret scan                    | **PASS** | Scan completed within its documented scope; prior findings included ignored local credentials and a token-like value in an old report. Values are omitted; this is not a clean-scan claim. |

CI #9 predates the current UI-message change. CI does not run real ONNX inference.

## Local Runtime and Manual Image Verification

| Check                                        | Result           | Evidence                                                                                                                      |
| -------------------------------------------- | ---------------- | ----------------------------------------------------------------------------------------------------------------------------- |
| Current local image/source hash verification | **PASS**         | Backend source hashes matched the rebuilt local image                                                                         |
| Synthetic 512×512 PNG upload                 | **PASS**         | Previous manual end-to-end verification                                                                                       |
| Real ONNX inference on synthetic PNG         | **PASS**         | Previous manual end-to-end verification                                                                                       |
| PNG output dimensions                        | **PASS**         | Output verified as 1024×1024                                                                                                  |
| Protected PNG download                       | **PASS**         | Previous manual end-to-end verification                                                                                       |
| 512×443 JPG upload and processing            | **PASS**         | Previous manual verification                                                                                                  |
| Concurrent load testing                      | **BLOCKED**      | Local resource constraints and intermittent healthcheck timeouts                                                              |
| Long-term local healthcheck stability        | **NOT VERIFIED** | A five-minute observation once recorded 8/8 successful probes, but subsequent probes timed out; stability was not established |
| Public deployment                            | **NOT TESTED**   | Public deployment is out of scope                                                                                             |

The approved local backend Docker healthcheck timeout is 10 seconds. Intermittent probe timeouts continued to occur; this change is not evidence that the underlying cause was fixed.

## Previously Reported Image Errors

- **Black enhanced output — NOT TESTED in this update.** It was previously reported, but its root cause was not established. A later manual synthetic PNG inference and output download succeeded.
- **Invalid PNG error — NOT TESTED in this update.** It was previously reported, but its root cause was not established. Later manual PNG and JPG processing succeeded.

Successful later manual tests do not establish the cause of the earlier reports or prove that either issue cannot recur.

## Changes in This Update

- The frontend clears the upload-side “Upload complete. Your image is being processed.” message only when a job reaches `completed`. Queued/processing messages and existing failed, cancelled, and expired state handling are preserved.
- Added a regression test covering active and terminal status behavior.
- Replaced the root README with current project, architecture, setup, model, security, limits, and CI documentation.
- Added this report. Historical test and runtime results above are labeled as such and are not represented as newly run checks.

## Remaining Limitations

- Inference is CPU-based; GPU acceleration is not implemented.
- Concurrent user capacity has not been benchmarked.
- Local Docker Desktop healthcheck timeouts remain intermittent and their exact root cause is unresolved.
- CI validates the backend image and services but does not execute real model inference.
- The application has not been publicly deployed; public operation would require HTTPS/TLS and appropriate production infrastructure.
