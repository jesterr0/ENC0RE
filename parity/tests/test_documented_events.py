"""The contract page and the adapter test kit describe the same events.

Real events are checked against both after every test (conftest's
`_documented_events`); this checks the page against the kit."""

from __future__ import annotations

from enc0re_testkit import sample_event

from conftest import documented_examples, same_shape


def test_every_documented_example_matches_the_kit():
    examples = documented_examples()
    assert examples, "no ```json examples found"
    for kind, found in examples.items():
        for example in found:
            assert any(
                same_shape(example, sample_event(event_type=kind, manual=m)) for m in (False, True)
            ), kind
