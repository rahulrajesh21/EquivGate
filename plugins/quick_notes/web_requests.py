"""Hidden requests to the notes app's web server, new for every check: the hidden actions, mixed with reads."""

from __future__ import annotations

import random
from pathlib import Path
from typing import Any
from urllib.parse import quote, quote_plus

from plugins.quick_notes.holdout import WORDS, generate_holdout


def generate_requests(seed: int, baseline_db: Path) -> list[dict[str, Any]]:
    rng = random.Random(seed)
    out: list[dict[str, Any]] = []
    for case in generate_holdout(seed, baseline_db, {}, random_cases=30):
        body = {k: v for k, v in case.items() if k != "_case"}
        for made_up in ("event_id", "note_id"):  # sometimes the server has to make one up
            if (made_up == "event_id" or body["action"] == "CREATE_NOTE") and rng.random() < 0.3:
                del body[made_up]
        out.append({"method": "POST", "path": "/api/action", "body": body})
        if rng.random() < 0.4:
            question = " ".join(rng.choice(WORDS) for _ in range(rng.randint(1, 2)))
            out.append({"method": "GET", "path": "/api/search?q=" + rng.choice([quote, quote_plus])(question)})
        if rng.random() < 0.1:
            out.append({"method": rng.choice(["GET", "PUT", "DELETE"]), "path": f"/{rng.getrandbits(32):08x}"})
    return out
