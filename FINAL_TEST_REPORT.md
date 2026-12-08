# Final Test Report

## Previous Local Verification

The following frontend checks were run locally during the preceding UI/documentation update; they were not rerun as part of this CI-log review.

| Check                                       | Result         | Evidence                                                                        |
| ------------------------------------------- | -------------- | ------------------------------------------------------------------------------- |
| Frontend lint                               | **PASS**       | `npm run lint`                                                                  |
| Frontend formatting                         | **PASS**       | `npm run format:check`                                                          |
| Frontend automated tests                    | **PASS**       | `npm test` — 28/28 passed, including the new completion-message regression test |
| Frontend production build                   | **PASS**       | `npm run build` — Vite 6.4.6 build completed                                    |
| Backend automated suite in that local check | **NOT TESTED** | The backend suite was not run locally during that UI/documentation update       |

## Latest GitHub Actions CI Verification

The latest successful run was [run #10](https://github.com/byart0/UpscaleAI/actions/runs/48011086658), completed **2026-12-08 07:30:42 UTC**, for commit [`06c98f8b1f6fc50f2c2241ac9b57fca87b34c12b`](https://github.com/byart0/UpscaleAI/commit/06c98f8b1f6fc50f2c2241ac9b57fca87b34c12b).

| Check                                           | Result         | Verified result                                                      |
| ----------------------------------------------- | -------------- | -------------------------------------------------------------------- |
| Overall GitHub Actions run #10                  | **PASS**       | Workflow conclusion: success                                         |
| Backend Django tests on PostgreSQL              | **PASS**       | 72/72 (`Ran 72 tests`; `OK`)                                         |
| Frontend automated tests                        | **PASS**       | 28/28 (`All 28 frontend tests passed`)                               |
| Total automated tests in this CI run            | **PASS**       | 100/100 across backend and frontend                                  |
| Backend Ruff lint and formatting                | **PASS**       | Both workflow steps succeeded                                        |
| Frontend lint, formatting, and production build | **PASS**       | All workflow steps succeeded                                         |
| Backend Docker image build                      | **PASS**       | Build step succeeded                                                 |
| Non-root runtime UID/GID `10001:10001`          | **PASS**       | Verification step succeeded                                          |
| Sensitive-file exclusion                        | **PASS**       | Environment and media file checks succeeded                          |
| PostgreSQL and Redis readiness                  | **PASS**       | Both readiness steps succeeded                                       |
| Database migrations                             | **PASS**       | Migration step succeeded                                             |
| Backend HTTP health check                       | **PASS**       | Health verification step succeeded                                   |
| PostgreSQL and Redis smoke tests                | **PASS**       | Connection/cache verification step succeeded                         |
| CI resource cleanup                             | **PASS**       | Cleanup step succeeded and logged completion                         |
| Real ONNX inference in CI                       | **NOT TESTED** | The CI Docker job verifies startup and services, not model inference |

CI #10 establishes the latest test results; the local frontend results above remain separately labeled. The previous CI #9 result at commit `5ad3ec3` had 72 backend tests and 27 frontend tests (99 total) and is retained only as historical context.

The frontend logs contain a non-failing GitHub Actions warning that `actions/checkout@v4` and `actions/setup-node@v4` target the deprecated Node.js 20 action runtime and are being forced onto Node.js 24 by the runner. No CI step failed.

## Test Environment and Hardware Constraints

### Observed

- The local host has approximately **11.88 GiB (about 12 GB) RAM**. During diagnostic snapshots, available host memory ranged from approximately **1.65 to 2.0 GiB**, corresponding to roughly **83–86% utilization**; approximately **86%** utilization was observed.
- Sampled host CPU utilization reached **100%**. These were point-in-time measurements, not continuous averages.
- Docker Desktop was running its `docker-desktop` **WSL 2** environment. Docker reported **8 CPUs and 5.73 GiB memory**; WSL memory availability varied by snapshot. Docker Desktop/WSL2 shared the host with VS Code, Codex, and a browser. Individual process contributions were not measured.
- The ONNX session used **`CPUExecutionProvider`**. GPU acceleration is not implemented. CPU-only inference is the configured design, not an established cause of the reported image or healthcheck problems.
- Intermittent Docker Desktop healthcheck timeouts were observed. The backend Docker healthcheck timeout was increased from **5 to 10 seconds**. A subsequent passive five-minute observation recorded **8/8 consecutive successful probes**, but timeouts were observed shortly afterward; long-term healthcheck stability remains **NOT VERIFIED**.
- A single-image synthetic **512×512 PNG** inference/download test and a **512×443 JPG** processing test completed successfully. These are manual single-job results, not concurrency benchmarks.
- Concurrent load testing was **BLOCKED** and deferred because of local resource constraints and intermittent healthcheck timeouts. No concurrent-user capacity or throughput was measured.

### Interpretation and limitations

The measurements confirm constrained and variable local resources during diagnostics. Resource contention or WSL2 scheduling delay is a plausible contributor to probe delays, but the measurements do **not** prove that RAM or CPU pressure caused the healthcheck timeouts. The exact root cause remains undetermined. The missing GPU is not evidence explaining the timeouts or previously reported image errors.

Configured worker concurrency and global admission limits must not be interpreted as tested concurrent-user capacity.

## Earlier CI #9 and Security Verification

| Check                          | Result   | Evidence                                                                                                                                                                                   |
| ------------------------------ | -------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| GitHub Actions CI #9           | **PASS** | Historical run for commit `5ad3ec3`; 72 backend tests, 27 frontend tests, 99 total                                                                                                         |
| Repository/history secret scan | **PASS** | Scan completed within its documented scope; prior findings included ignored local credentials and a token-like value in an old report. Values are omitted; this is not a clean-scan claim. |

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
