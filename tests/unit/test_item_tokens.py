"""Tests for the item property tokens."""

from __future__ import annotations

from pathlib import Path

from ranker.data.item_tokens import earliest_values, property_tokens


def test_earliest_values_skip_category_and_unknown_items(tmp_path: Path) -> None:
    """Each property keeps its earliest value; the category, availability and items outside
    the catalog are skipped."""
    csv_path = tmp_path / "props.csv"
    csv_path.write_text(
        "timestamp,itemid,property,value\n"
        "200,1,888,late\n"
        "100,1,888,early words\n"
        "100,1,categoryid,7\n"
        "100,1,available,1\n"
        "100,2,888,other\n",
        encoding="utf-8",
    )
    assert earliest_values([csv_path], {"i_1"}) == {"i_1": {"888": "early words"}}


def test_tokens_drop_rare_and_common_parts_and_keep_the_rarest() -> None:
    """Parts on too few or too many items are dropped; an item keeps its rarest tokens."""
    values = {f"i_{n}": {"1": "common", "2": "shared" if n < 3 else f"own{n}"} for n in range(6)}
    values["i_0"]["3"] = "pair"
    values["i_1"]["3"] = "pair"
    tokens = property_tokens(values, min_items=2, max_share=0.8, cap=1)
    assert tokens["i_0"] == ["3:pair"]
    assert tokens["i_2"] == ["2:shared"]
    assert tokens["i_5"] == []
