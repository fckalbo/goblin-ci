from __future__ import annotations

import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]

# Env-style assignments after a -c one-liner (secrets land in argv, not environ).
BAD_AFTER_C = re.compile(
    r"""-c\s+['"][\s\S]*?['"]\s+(?:\S+=\S+\s+)*(?:TOKEN|SECRET|KEY|PASSWORD)=""",
    re.IGNORECASE,
)

# Long-lived secret flags on sim-invoked CLI tools (paths OK; literal secrets are not).
BAD_SECRET_ARG = re.compile(
    r"""--secret\s+(?!-)""",
)


def _iter_script_paths() -> list[Path]:
    paths = [REPO / "scripts" / "appliance-sim.sh"]
    paths.extend(sorted((REPO / "scripts").glob("*.sh")))
    return paths


def _bash_only(script: str) -> str:
    """Drop quoted heredoc bodies (run_checks Python, env templates, etc.)."""
    out: list[str] = []
    for part in script.split("<<"):
        if part.startswith("'PY'") or part.startswith("'EOF'"):
            continue
        if part.startswith("PY") or part.startswith("EOF"):
            continue
        out.append(part)
    return "\n".join(out)


def test_sim_scripts_do_not_put_secrets_on_argv() -> None:
    violations: list[str] = []
    for path in _iter_script_paths():
        text = _bash_only(path.read_text(encoding="utf-8"))
        rel = path.relative_to(REPO)
        if BAD_AFTER_C.search(text):
            violations.append(f"{rel}: secret-like assignment after python -c")
        if '"--secret"' in text and "--secret-file" not in text and "g0_turn_verify" in text:
            violations.append(f"{rel}: g0_turn_verify passes --secret on argv (use --secret-file)")
    assert not violations, ";\n".join(violations)