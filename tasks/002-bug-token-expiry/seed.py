"""Bug-seeding script. Run after copying the fixture into the run's workdir.

The bug: security.decode_token uses jwt.decode with `options={"verify_exp": False}`,
silently accepting expired tokens.
"""

from pathlib import Path


def seed(workdir: Path) -> None:
    sec = workdir / "app" / "security.py"
    text = sec.read_text()
    buggy = (
        "def decode_token(token: str) -> int:\n"
        "    \"\"\"Returns user_id. Raises jwt errors on invalid/expired.\"\"\"\n"
        "    payload = jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALG], "
        "options={\"verify_exp\": False})\n"
        "    return int(payload[\"sub\"])\n"
    )
    original = (
        "def decode_token(token: str) -> int:\n"
        "    \"\"\"Returns user_id. Raises jwt errors on invalid/expired.\"\"\"\n"
        "    payload = jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALG])\n"
        "    return int(payload[\"sub\"])\n"
    )
    if original not in text:
        raise RuntimeError("seed: original decode_token not found; cannot inject bug")
    sec.write_text(text.replace(original, buggy))
