"""How publish compares a planned description with the tracker's: the same list
with Linear's alignment or escapes is the same; any other change is a change."""

from earsie.services.publish import _aligned, _same_items

LONG = "\n".join(f"{n}. item {n}" for n in range(1, 11))
ALIGNED = "\n".join(f"{n:>2}. item {n}" for n in range(1, 11))


def test_right_aligned_numbers_are_the_same_list():
    assert _same_items(ALIGNED) == _same_items(LONG)
    assert _aligned(ALIGNED) == _aligned(LONG)


def test_escaped_numbers_are_the_same_list():
    assert _same_items(LONG.replace(". item", "\\. item")) == _same_items(LONG)


def test_a_nested_item_is_not_the_same_as_an_unindented_one():
    assert _same_items("1. a\n   1. step") != _same_items("1. a\n1. step")


def test_a_parenthesis_delimiter_is_a_change():
    assert _same_items("1) step") != _same_items("1. step")


def test_lines_in_a_fenced_block_are_compared_as_they_are():
    fenced = "```gherkin\n 1. x\n```"
    assert _same_items(fenced) != _same_items("```gherkin\n1. x\n```")
    assert _aligned(fenced) != _aligned("```gherkin\n1. x\n```")
