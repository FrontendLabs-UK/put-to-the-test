"""Freehand+ for Experiment 001: Freehand with exactly one frozen suffix appended to its system prompt.

Loaded by Harbor as `x001_freehand_plus:FreehandPlusAgent`, only in Freehand+ attempts. Each attempt
is its own Harbor process, so repointing the adapter's PROMPT path here cannot affect a Freehand run.
Import fails unless the written prompt is byte-for-byte Freehand's prompt + "\n\n" + FROZEN_SUFFIX.
"""
import hashlib
import tempfile
from pathlib import Path

import freehand.integrations.harbor as fh

FROZEN_SUFFIX = (
    "Before acting, identify the objective, constraints and a short plan. Prefer actions that reduce "
    "uncertainty or make measurable progress. Inspect results before repeating commands. When context "
    "grows, preserve essential facts, decisions and unresolved issues. Before finishing, verify the "
    "requested outcome against the original requirements. If verification fails, investigate and correct."
)
FROZEN_SUFFIX_SHA256 = hashlib.sha256(FROZEN_SUFFIX.encode()).hexdigest()

_base = Path(fh.PROMPT).read_text(encoding="utf-8")
_plus = _base + "\n\n" + FROZEN_SUFFIX
_dir = Path(tempfile.mkdtemp(prefix="x001-fhplus-"))
_path = _dir / "prompt.md"
_path.write_text(_plus, encoding="utf-8")
assert _path.read_text(encoding="utf-8") == Path(fh.PROMPT).read_text(encoding="utf-8") + "\n\n" + FROZEN_SUFFIX
fh.PROMPT = _path


class FreehandPlusAgent(fh.FreehandAgent):
    @staticmethod
    def name() -> str:
        return "freehand-plus"
