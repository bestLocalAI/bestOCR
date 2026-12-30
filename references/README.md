# External reference repos

Read-only clones of upstream OCR-engine source, kept for reading and adapter
alignment — **not vendored**. `references/repos/` is gitignored (clone-on-demand,
matching the macdoc `reference/*` convention); only this README is tracked.

## Repos

| Path | Upstream | Why it's here |
|------|----------|---------------|
| `repos/surya` | github.com/datalab-to/surya | The engine behind bestOCR's `ext.surya` adapter (protocol-v1). Reference for the layout/detection/recognition model API and output schema. ⚠️ 0.17.x and 0.22.x (surya-2) are different architectures — see #29 before assuming which one a clone matches. |
| `repos/marker` | github.com/datalab-to/marker | datalab's PDF→Markdown converter built *on* surya. No longer only a design comparison point: since #16 it is an **admitted engine**, `doc.marker`, driven through the `marker_single` CLI. Reference for its JSON renderer schema and CLI options. |
| `repos/chandra` | github.com/datalab-to/chandra | Chandra OCR 2 — datalab's OCR **VLM** (image/PDF → HTML/Markdown/JSON, layout-preserving). A candidate model for the article's VLM comparison and a reference for structured-output OCR. |

All three are the same org (datalab-to). **Licensing differs**: surya and
marker are Apache-2.0 (code); chandra's *code* is Apache-2.0 but its *model
weights* are OpenRAIL-M (not Apache) — relevant if chandra is admitted as a
benchmark model. Swift-port siblings of the pipeline engines live in the
`ocr-swift` dependency chain (`marker-swift`, `surya-swift`).

## Re-clone

```bash
mkdir -p references/repos && cd references/repos
git clone --depth 1 https://github.com/datalab-to/surya.git
git clone --depth 1 https://github.com/datalab-to/marker.git
git clone --depth 1 https://github.com/datalab-to/chandra.git
```

Shallow (`--depth 1`) is intentional — these are for reading current source, not
history. Add `--depth N` or `git fetch --unshallow` if you need history/tags.

## Which copy to read for version-specific behaviour

These clones track **upstream HEAD**, which is not necessarily the version
installed on the machine. When the question is "what does the tool actually do
here" — adapter alignment, a failure mode, a CLI flag's default — read the
**installed** copy instead:

```bash
head -1 "$(command -v marker_single)"        # → the venv that owns the CLI
ls -d <venv>/lib/*/site-packages/<pkg>-*.dist-info   # → its real version
```

Keep the local install unpinned (`uv tool install marker-pdf`). Reserve version
pins for frozen measurement instruments such as measureOCR. The adapter runs
the first `marker_single` on PATH and records the version it can discover
from that executable in `condition.tool_version`.

The default leaves `--mode` unset. In marker-pdf 2.2.1, `config/parser.py`
accepts `accurate`, `balanced` and `fast` among other choices, and
`converters/pdf.py` resolves the default to `fast` on CPU/MPS. Set
`BESTOCR_MARKER_MODE` to choose explicitly. The adapter records its CLI
setting in `condition.marker_mode` and keeps `device-default` distinct from
any explicit setting. Recheck the installed parser and renderer on upgrade.
