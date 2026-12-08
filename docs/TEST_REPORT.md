# Test report — 2026-09-21

Environment: Linux Work container, Python 3.12. No KESADMIN connection, no Cua Driver executable, no OPENROUTER_API_KEY in this environment. User-reported Windows setup is not independently verified here.

## Executed

- 19 noninteractive tests PASS: strict unknown/extra argument rejection; read-only protection; conservative approval; closed learning schema/path; STOP during blocked model call and subsequent restart; Step Mode exactly one execution; stale approval after pause; local API auth/origin/host; image authorization; Responses API body/usage with HTTP fixture; auth errors exclude response bodies; automatic learning persistence; machine isolation; restricted sync with controlled HTTP transport; conflict retention; persistent MCP JSON-RPC transport with subprocess fixture; token-independent UI fingerprint.
- Backend startup smoke PASS: imports, static resource registration, HTTP health, authenticated status and SQLite startup/shutdown. Initially found and fixed SQLite thread handoff and SOCKS dependency.
- Python compilation PASS.
- Browser/UI smoke and Windows CI results will be appended after execution.

Fixture tests do not constitute real Qwen or Cua Driver acceptance. No fabricated live learning record was pushed.

## 2026-12-07 — local vision support

Environment: Linux cloud container, Python 3.12, no GPU, no local VLM weights, no Windows desktop.

- 49 tests PASS, 1 skipped (the optional Playwright UI test is skipped by default). New coverage: OpenAI-compatible request shape with a data-URL screenshot and scale metadata; JSON fences/prose extraction; status/action aliases; one-shot repair with merged usage; JSON-mode fallback after HTTP 400; bearer auth from `CUA_LAB_LOCAL_API_KEY`; model discovery/auto-select/selection limits; health errors; provider factory precedence; endpoint URL normalisation including pasted `/chat/completions`; PNG Sub-filter decoding and nearest-neighbour resampling; palette-PNG fallback to the untouched image; JPEG dimension parsing; two-digit vision probe using the real decision contract (pass, misread and wrong-shape cases); coordinate rescaling for window targets only and observed-window target completion; local task-deadline sizing, exclusion of human review time and a distinct driver-timeout message; element-budget prompt capping; `/api/models`, `/api/models/select`, `/api/warmup`, `/api/vision-test` and provider status.
- Python compilation PASS.

## 2026-12-08 — packaged Windows build (CI)

Branch `freebuff/7172227bf6829219bcc78c32`, commit `10d48c8`. GitHub Actions "Build Windows CUA LAB" run 48093407275 on `windows-latest`: the single "Tests, package and startup smoke test" step PASS — pinned Python 3.12 build environment, noninteractive pytest, PyInstaller onedir packaging, and the packaged `CUA-LAB.exe --smoke-test` (health, authenticated status, SQLite) exited 0.

The downloaded artifact was also inspected here: `CUA-LAB.exe` is PE32+ GUI x86-64, the bundle is 37 MiB with `_internal` beside the executable, and the model-selector / vision-test UI strings are present in the packaged static assets, so the archive was built from this commit. The released asset (`v0.1.0-local`) is the same file: 19,717,196 bytes, `sha256:97ea45ee9d6e1387ca7c1bfc670449cbc76acac5e86933583435e09e08db893b`.

Not covered by this run: interactive launch, WebView2, Cua Driver and a live local or OpenRouter model — still desktop acceptance items.

## Not run / blocked

- Live Qwen3.7 Flash OpenRouter response: key unavailable here.
- Live local vision model (Ollama/LM Studio/llama.cpp/vLLM): no GPU, weights or server in this environment. Provider tests use controlled HTTP transports, not a real VLM.
- `scripts/verify-local-model.py`: written for a real server and not executed here; it is the reproducible check to run on the GPU host.
- Local-model screenshot accuracy, coordinate grounding and latency: require a Windows desktop plus a running local VLM.
- Actual Windows desktop read-only, Calculator 19 × 23, Chrome navigation, STOP during native input, native Step Mode: Windows access unavailable.
- Packaged Windows Calculator and WebView2 launch: require interactive Windows even after CI packaging succeeds.
- Real runtime GitHub learning sync: no verified desktop learning and no runtime GitHub token here. Controlled transport tests only.
- UIA/screenshot/Windows action latency: not measurable here. Runtime instrumentation records these when run locally.

## Acceptance on KESADMIN

Start the packaged application. Run Health check, then read-only task; Calculator in Step Mode; Calculator in Autopilot; browser task; STOP during multi-step execution and start a new task. Verify Calculator visibly shows 437, timeline and screenshot updates, per-request usage, SQLite history and an automatically detected learning. Inspect learning before manual sync. Record actual latency and failures here. Never label acceptance PASS from a backend or mocked test.
