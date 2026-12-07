# AI usage

Built with Claude Code (exported sessions in `sessions/`).

- **Design review.** I proposed the extractor → verifier → writer loop. Claude checked it against
  the prompt and pointed out that `deepseek-ocr:3b` cannot call tools, that a model-written SQL
  writer in a remote sandbox would send PHI off the machine, and that the checks are deterministic.
  I changed the design: an agent extractor on `qwen3.5` with page tools, a code verifier and a
  code writer. Claude drew `figures/architecture.png` from that design.
- **Scaffolding.** Claude drafted `requirements.txt`, `app/config.py`, `app/schemas.py` and
  `tests/test_schemas.py`. Verified with `python -m pytest tests`.
