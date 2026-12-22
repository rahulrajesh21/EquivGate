"""Hidden cases of the notes app, new for every check: known traps on the notes of notebook NB-4, then random actions."""

from __future__ import annotations

import random
from pathlib import Path
from typing import Any

WORDS = ["coffee", "train", "budget", "Garden", "call", "Anna", "paint", "café", "review", "Zürich", "tomorrow", "list",
         "keys", "#home", "#Work", "#to-do", "#read_later", "🌱", "naïve", "draft"]


def generate_holdout(seed: int, baseline_db: Path, required_boundary_cases: dict[str, list[Any]],
                     random_cases: int = 40) -> list[dict[str, Any]]:
    rng = random.Random(seed)
    used: set[str] = set()

    def new_id(prefix: str) -> str:
        while (made := f"{prefix}-{rng.getrandbits(40):010x}") in used:
            pass
        used.add(made)
        return made

    def ev(action: str, note_id: str, tag: str | None = None, **fields: Any) -> dict[str, Any]:
        return {"event_id": new_id("NX"), "action": action, "note_id": note_id, **fields, **({"_case": tag} if tag else {})}

    def text(words: int) -> str:
        return " ".join(rng.choice([w for w in WORDS if not w.startswith("#")]) for _ in range(words))

    def create(tag: str, title: str, body: str) -> dict[str, Any]:
        return ev("CREATE_NOTE", new_id("NT"), tag, notebook_id="NB-4", title=title, body=body)

    edge = [
        create("reading_time_half_up_10_words", "Ten", text(10)),     # 0.05 min is shown as 0.1, not 0.0
        create("reading_time_half_up_50_words", "Fifty", text(50)),   # 0.25 min is shown as 0.3, not 0.2
        create("reading_time_whole_number", "Two hundred", text(200)),  # "1.0", not "1"
        create("emoji_counts_as_two_in_title_ok", "🌱" * 40, "forty emojis"),
        create("emoji_counts_as_two_in_title_over", "🌱" * 41, "forty-one emojis"),
        create("emoji_body_over", "Long", "🌱" * 2501),
        create("preview_counts_an_emoji_once", "Preview", "🌱" * 59 + "ab cd"),
        create("preview_exactly_60", "Preview", "z" * 60),
        create("preview_cut_at_a_space", "Preview", "z" * 59 + " tail"),
        create("other_white_space", "Spaces", "a\u00a0b\u2003c\u3000#tagged\u2028end"),
        create("tags_sorted_by_code", "Tags", "#zeta #Alpha #a-b #a_b #a1"),
        create("tag_ends_at_a_letter_outside_a_to_z", "Tags", "#café #über"),
        ev("PIN_NOTE", "NT-403", "third_pin_allowed"),
        ev("PIN_NOTE", "NT-404", "fourth_pin_refused"),
        ev("ARCHIVE_NOTE", "NT-401", "archive_takes_the_pin_off"),
        ev("PIN_NOTE", "NT-404", "a_pin_is_free_again"),
        ev("RESTORE_NOTE", "NT-401", "restored_without_its_pin"),
        ev("DELETE_NOTE", "NT-402", "delete_needs_the_archive"),
        ev("DELETE_NOTE", "NT-405", "delete_from_the_archive"),
        ev("EDIT_NOTE", "NT-406", "archived_note_cannot_change", body="no"),
        ev("EDIT_NOTE", "NT-402", "revision_as_text", body="four five six", base_revision="1"),
        ev("EDIT_NOTE", "NT-402", "old_revision", title="Late", base_revision=1),
        ev("EDIT_NOTE", "NT-402", "only_the_title", title="  Renamed  "),
        ev("CREATE_NOTE", new_id("NT"), "no_title_or_body_given", notebook_id="NB-4"),
    ]

    notes = ["NT-101", "NT-102", "NT-103", "NT-201", "NT-202", "NT-203", "NT-204", "NT-301", "NT-302"]
    rest: list[dict[str, Any]] = []
    for _ in range(random_cases):
        action = rng.choice(["CREATE_NOTE", "CREATE_NOTE", "EDIT_NOTE", "EDIT_NOTE", "EDIT_NOTE", "PIN_NOTE", "UNPIN_NOTE",
                             "ARCHIVE_NOTE", "RESTORE_NOTE", "DELETE_NOTE"])
        body = rng.choice([" ", "\n", "  "]).join(rng.choice(WORDS) for _ in range(rng.randint(0, 45)))
        title = " ".join(rng.choice(WORDS) for _ in range(rng.randint(0, 5)))
        if action == "CREATE_NOTE":
            note_id = new_id("NT")
            rest.append(ev(action, note_id, notebook_id=rng.choice(["NB-1", "NB-2", "NB-3"]), title=title, body=body))
            notes.append(note_id)
        elif action == "EDIT_NOTE":
            rest.append(ev(action, rng.choice(notes), title=title, body=body))
        else:
            rest.append(ev(action, rng.choice(notes)))
    return edge + rest
