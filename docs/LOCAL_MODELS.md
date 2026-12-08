# Local vision models

CUA LAB drives a real Windows desktop with a vision-language model that runs on
your own machine. Task text, UI Automation trees and screenshots go to the local
model server and nowhere else. The same runtime, approvals, STOP and verification
apply; only the model endpoint changes.

The model must be **vision-capable** for screenshots and reliable for **JSON**.
Small text-only models can still drive UI Automation, but they cannot see a
canvas, a rendered chart or a custom-drawn control. Models that emit their own
action DSL (for example raw UI-TARS `click(point=...)` text) are not parsed;
point CUA LAB at a promptable VL model, or at a local proxy that returns JSON.

## Supported servers

Any server that implements `POST /v1/chat/completions` with OpenAI image content
parts works:

| Server | Default endpoint | Notes |
| --- | --- | --- |
| Ollama | `http://127.0.0.1:11434/v1` | `ollama serve`; `image_url` and JSON mode supported |
| LM Studio | `http://127.0.0.1:1234/v1` | Start the local server in the Developer tab |
| llama.cpp `llama-server` | `http://127.0.0.1:8080/v1` | Launch with `--mmproj` for the vision projector |
| vLLM | `http://127.0.0.1:8000/v1` | Serve a VL checkpoint with `--limit-mm-per-prompt image=1` |
| LocalAI | usually `http://127.0.0.1:8080/v1` | Check the model's own port |

`CUA_LAB_BASE_URL` may be a bare `host:port`; `/v1` is appended when missing.
Credentials in the URL are rejected on purpose. Servers that require a key use
`CUA_LAB_LOCAL_API_KEY` (sent as `Authorization: Bearer`).

## Quick start (Ollama)

```powershell
ollama pull qwen2.5vl:7b
ollama serve
$env:CUA_LAB_PROVIDER='local'
$env:CUA_LAB_BASE_URL='http://127.0.0.1:11434/v1'
$env:CUA_LAB_MODEL='qwen2.5vl:7b'
.\START-CUA-LAB.ps1
```

Then in the app:

1. **Health check** — confirms the endpoint, model and whether vision is detected.
2. Pick the model in the header (populated from `/v1/models`).
3. **Load model** — pays the cold-start cost before step one.
4. **Test vision** — reads two generated digits and must reply with a valid
   decision object. This is the best check that the chosen model can see and
   follow the contract, and it does not need a Windows desktop.
5. Enable **Vision** so the screenshot is attached.
6. Start with a short, checkable task: `Open Calculator and calculate 19 × 23. Verify the result from Calculator.`

Use **Step / Learn** for the first run with any new model: you see each proposed
action, the expected result and the verification before anything executes.

## Choosing a model

Guidance, not a benchmark — verify on your hardware:

| Model | Rough footprint | Notes |
| --- | --- | --- |
| `qwen2.5vl:3b` / `7b` | 3–6 GB | Strong text-in-image and grounding; good default |
| `qwen3-vl` (Ollama tags) | 8B+ class | Newer Qwen VL family where available |
| `llama3.2-vision:11b` | ~8 GB | Good OCR; slower |
| `gemma3:4b` / `12b` | 3–9 GB | Compact multimodal; terse JSON |
| `minicpm-v` | ~6 GB | Small, decent screenshots |
| `moondream` | <2 GB | Fast, weak on dense UIs |

Bigger is usually better for reading small UI text and following the JSON
contract. If a model returns prose instead of JSON every step, it is too small or
the prompt is being ignored — try a larger VL model.

## Configuration

| Variable | Default | Meaning |
| --- | --- | --- |
| `CUA_LAB_PROVIDER` | `auto` | `auto`, `local` or `openrouter` |
| `CUA_LAB_BASE_URL` | `http://127.0.0.1:11434/v1` | OpenAI-compatible endpoint |
| `CUA_LAB_MODEL` | auto-detect | Exact model id from `/v1/models` |
| `CUA_LAB_LOCAL_API_KEY` | unset | Bearer token for protected servers |
| `CUA_LAB_TIMEOUT` | `180` | Seconds per model request |
| `CUA_LAB_MAX_TOKENS` | `1200` | Output cap per request |
| `CUA_LAB_IMAGE_MAX_WIDTH` | `0` (native) | Downsample PNG screenshots to this width |
| `CUA_LAB_TASK_DEADLINE` | auto | Overall task bound; 900 s remote, up to 2 h for local |
| `CUA_LAB_PROBE_TOKENS` | `400` | Output cap for the vision self-test |
| `CUA_LAB_ELEMENT_CHARS` | `6500` | Character budget for the UI element list in a plan prompt |

`auto` uses `CUA_LAB_BASE_URL` when set, otherwise OpenRouter when
`OPENROUTER_API_KEY` exists, otherwise the default local endpoint so the health
check can explain what to start. Set `CUA_LAB_PROVIDER=local` to be explicit.

`CUA_LAB_IMAGE_MAX_WIDTH` is for 4K displays or small context windows. CUA LAB
subsamples the PNG and rescales the model's `x`/`y` back to window-client pixels
(emitted as `coordinates_scaled`). Native size is safer for click accuracy.

## Verify the model first

**Test vision** (and `POST /api/vision-test`) renders two large random digits on a
white PNG and asks the model to return the agent's real decision object with the
digits in `evidence`. The reply is validated with the same `coerce_decision` used
during tasks, so a pass indicates both that the vision encoder is working and
that the model can hold the contract. Two digits keep a lucky guess near 1%.

The result distinguishes the failure modes: a valid object with the wrong digits
points at the vision side; JSON that does not match the contract points at the
prompt/format side; no JSON at all means the model cannot follow the agent.

### One-command check

```powershell
python scripts/verify-local-model.py
python scripts/verify-local-model.py --base-url http://127.0.0.1:1234 --model qwen2.5vl:7b
```

The script checks `/v1/models`, runs the vision + decision probe, plans one
action from a synthetic observation with a generated screenshot, validates that
action, and asks for a verification reply. Exit code 0 means every check passed.
It never touches a desktop, a task or private data, so it is safe to run before
the first real task. The Windows driver is not exercised by either check.

## Runtime bounds

One task is bounded by `CUA_LAB_TASK_DEADLINE`. Time spent waiting for your
approval in Step / Learn, or waiting after Pause, is not charged to that bound,
so a careful review can take as long as it needs. Every model request still has
its own `CUA_LAB_TIMEOUT`, and `max_steps` caps the number of actions.

## What the provider does for weaker models

- **Compact prompt.** Task, window identity, current element tokens, other
  windows, the last three steps and a tool list generated from the live driver
  schema. No multi-kilobyte JSON schema is sent unless the server needs it.
- **Tolerant parsing.** Fenced JSON, leading prose and trailing commentary are
  handled; `status` aliases (`done`, `finished`, `next`) and `{name, parameters}`
  actions are normalised. Unknown top-level keys are dropped.
- **One repair.** A malformed reply is sent back once with the exact key list
  and a demand for JSON only. Repeated failure becomes `blocked`, not a wild
  guess.
- **Target completion.** If a model omits `pid`/`window_id`, the target is filled
  from the window that was just observed — never from a different window.
- **JSON mode negotiation.** `response_format: json_object` is attempted; a 400
  disables it and retries with prompt-only JSON.
- **Honest verification.** Completion needs an exact visible value, and the
  screenshot/UI text is checked again before the status becomes `completed`.

Errors never echo the prompt, the response body or the key. A 401, 404 or 400 is
reported as an endpoint/auth/model problem.

## Privacy

- The runtime sends only the redacted observation, the task text and, when
  **Vision** is enabled, one screenshot per request.
- Password-like interfaces withhold capture entirely.
- GitHub memory sync stays off; it uses `CUA_LAB_GITHUB_TOKEN` independently.
- Pointing `CUA_LAB_BASE_URL` at a LAN or hosted server gives up the local
  guarantee. Keep it on `127.0.0.1` for a fully private loop.

## Troubleshooting

| Symptom | Fix |
| --- | --- |
| `unreachable at http://127.0.0.1:11434/v1` | Start the server (`ollama serve`), or fix `CUA_LAB_BASE_URL` |
| `No /chat/completions at ...` | The URL is missing `/v1` or points at a web UI |
| `requires an API key` | Set `CUA_LAB_LOCAL_API_KEY` |
| Model missing from the selector | Pull/load it, then **Health check** again |
| HTTP 400 on every request | The model may not accept images; disable Vision or use a VL model |
| First step takes minutes | Use **Load model** before starting; raise `CUA_LAB_TIMEOUT` |
| `did not return a usable action` | Larger VL model, Step / Learn, or a simpler task |
| `verify-local-model.py` fails at plan | The model can see but cannot hold the tool contract; try another instruct-tuned VL model |
| **Test vision** misreads the digit | The model or projector is not loading images; check `--mmproj`, or pick another VL model |
| **Test vision** returns no JSON | The model cannot follow the format; try a larger model or an instruct-tuned checkpoint |
| Clicks land slightly off | Keep `CUA_LAB_IMAGE_MAX_WIDTH=0`; prefer element tokens |
| `a driver or model request timed out` | Unlock the desktop, run `cua-driver doctor`, raise `CUA_LAB_TIMEOUT` |
| Context-length errors on a small model | Lower `CUA_LAB_IMAGE_MAX_WIDTH` and `CUA_LAB_ELEMENT_CHARS`, close unrelated windows |
| Context-length errors | Lower `CUA_LAB_IMAGE_MAX_WIDTH`, close unrelated windows |

A local model is not a substitute for the approval gate. Unknown GUI effects
still require one-shot approval, read-only still blocks mutations, and STOP still
kills the owned driver process.
