# AI usage

Built with Claude Code (exported sessions in `sessions/`).

- **Design review.** I proposed the extractor → verifier → writer loop. Claude checked it against
  the prompt and pointed out that `deepseek-ocr:3b` cannot call tools, that a model-written SQL
  writer in a remote sandbox would send PHI off the machine, and that the checks are deterministic.
  I changed the design: an agent extractor on `qwen3.5` with page tools, a code verifier and a
  code writer. Claude drew `figures/architecture.png` from that design.
- **Scaffolding.** Claude drafted `requirements.txt`, `app/config.py`, `app/schemas.py` and
  `tests/test_schemas.py`. Verified with `python -m pytest tests`.
- **Page tools.** Claude drafted `app/tools.py` (`read_page`, `ocr_page`, `find_text`) and
  `tests/test_tools.py` with in-memory PDFs and a fake OCR model. A live run of `deepseek-ocr:3b` on
  a synthetic scanned order read every value correctly but leaked an `<|im_end|>` token, so
  `ocr_image` now strips template tokens (with a test).
