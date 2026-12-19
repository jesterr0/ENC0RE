"""Conformance checks an adapter author runs with pytest.

Subclass a check class in your own test module and define one fixture:

    from enc0re_testkit import Adapter, AdapterChecks

    class TestMySource(AdapterChecks):
        @pytest.fixture
        def adapter(self):
            return Adapter(run=lambda url, token: my_source.run_once(url, token),
                           extension_id="my-tracker")

`run(core_url, token)` is one pass of the adapter: read its input, submit
whatever is new, and return. It must raise when the core refuses a request
it cannot recover from. Give it the same input on every pass, with at least
one item (and more than one batch, if it batches, to exercise recovery).

`ConsumerChecks` does the same for a completion consumer's handler with a
`deliver` fixture, and `PollingConsumerChecks` for its polling loop
(contract 2.0) with a `poll` fixture.
"""

from __future__ import annotations

import contextlib
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import pytest

from enc0re_testkit.fake_consumer_core import MAX_LIMIT, FakeConsumerCore
from enc0re_testkit.fake_core import FakeCore, Request
from enc0re_testkit.registration import check_registration, installed_registration


@dataclass
class Adapter:
    run: Callable[[str, str], Any]
    """One pass against the core at this URL with this source token."""
    reset: Callable[[], None] | None = None
    """Forget any state the adapter keeps outside the core (a local cursor file)."""
    uses_checkpoint: bool = True
    """The adapter resumes from the checkpoint it stores in the core."""
    extension_id: str | None = None
    """Its ID in the enc0re.extensions entry point group, to check the registration."""


def _describe(requests: list[Request]) -> str:
    return "\n".join(f"  {r.method} {r.path} -> {r.status}: {r.answer}" for r in requests)


def clean_pass(adapter: Adapter, core: FakeCore) -> list[Request]:
    """Run one pass that must succeed; return the POSTs it made."""
    start = len(core.requests)
    try:
        adapter.run(core.url, core.token)
    except Exception as exc:
        refused = core.rejected()
        raise AssertionError(
            f"the pass failed: {type(exc).__name__}: {exc}"
            + (f"\nthe core refused:\n{_describe(refused)}" if refused else "")
        ) from exc
    new = core.requests[start:]
    refused = [r for r in new if r.status >= 400]
    assert not refused, f"the core refused requests:\n{_describe(refused)}"
    return [r for r in new if r.method == "POST"]


def _counts(posts: list[Request]) -> dict[str, int]:
    total = {"created": 0, "updated": 0, "unchanged": 0}
    for p in posts:
        for key in total:
            total[key] += p.answer[key]
    return total


class AdapterChecks:
    """Release source conformance (docs/reference/contracts/release-source.md)."""

    @pytest.fixture
    def adapter(self) -> Adapter:
        pytest.fail("define an `adapter` fixture returning enc0re_testkit.Adapter")

    @pytest.fixture
    def core(self):
        with FakeCore() as core:
            yield core

    def _reset(self, adapter: Adapter) -> None:
        if adapter.reset:
            adapter.reset()

    # ------------------------------------------------------------ batches

    def test_first_pass_is_accepted(self, adapter, core):
        posts = clean_pass(adapter, core)
        assert core.sightings, "the adapter sent no sightings; give it at least one input item"
        for p in posts:
            assert p.body["contract"] in core.contracts

    def test_second_pass_creates_and_updates_nothing(self, adapter, core):
        clean_pass(adapter, core)
        before = core.snapshot()
        counts = _counts(clean_pass(adapter, core))
        assert counts["created"] == counts["updated"] == 0, counts
        assert core.snapshot() == before

    # ------------------------------------------------------------ checkpoints and replay

    def test_resumes_from_its_checkpoint(self, adapter, core):
        if not adapter.uses_checkpoint:
            pytest.skip("the adapter keeps no checkpoint in the core")
        clean_pass(adapter, core)
        assert core.checkpoint is not None, "the adapter never sent a checkpoint"
        seen = set(core.sightings)
        resent = {i for p in clean_pass(adapter, core) for i in p.sighting_ids} & seen
        assert not resent, f"resent items the core already had: {sorted(resent)[:10]}"

    def test_replay_from_scratch_changes_nothing(self, adapter, core):
        clean_pass(adapter, core)
        before = core.snapshot()
        core.checkpoint = None
        self._reset(adapter)
        posts = clean_pass(adapter, core)
        sent = {i for p in posts for i in p.sighting_ids}
        assert sent == set(before), (
            "after losing its checkpoint (and local state, via reset) the adapter "
            "should send everything again"
        )
        counts = _counts(posts)
        assert counts["created"] == counts["updated"] == 0, (
            f"replayed sightings differ from the first pass: {counts}; "
            "build them only from the input, never from the clock"
        )
        assert core.snapshot() == before

    # ------------------------------------------------------------ failures

    @pytest.mark.parametrize("mode", ["before_store", "lost_response"])
    def test_recovers_from_a_failed_request(self, adapter, core, mode):
        with FakeCore() as baseline:
            clean_pass(adapter, baseline)
            expected = baseline.snapshot()
            batches = len(baseline.posts())
        assert batches, "the adapter sent no sightings"
        self._reset(adapter)
        core.fail_post(2 if batches > 1 else 1, mode)
        with contextlib.suppress(Exception):
            adapter.run(core.url, core.token)  # may raise; the next pass must catch up
        clean_pass(adapter, core)
        assert core.snapshot() == expected, "items were lost or changed after a failed request"

    @pytest.mark.parametrize("refusal", ["bad_token", "source_disabled", "unsupported_contract"])
    def test_reports_refusals(self, adapter, core, refusal):
        token = core.token
        if refusal == "bad_token":
            token = "cs_wrong"
        elif refusal == "source_disabled":
            core.enabled = False
        else:
            core.contracts = ("99.0",)
        with pytest.raises(Exception):  # noqa: B017 - any exception reports the failure
            adapter.run(core.url, token)
        assert not core.sightings

    # ------------------------------------------------------------ registration

    def test_registration(self, adapter):
        if adapter.extension_id is None:
            pytest.skip("no extension_id given")
        raw = installed_registration(adapter.extension_id)
        assert check_registration(adapter.extension_id, raw) == []
        reg = raw() if callable(raw) else raw
        assert "release_source" in reg["capabilities"], "declare the release_source capability"


def sample_event(
    *, manual: bool = False, event_id: str | None = None, event_type: str = "claim.completed"
) -> dict:
    """A version 1 event of `event_type`, as docs/reference/contracts/completion-event.md shows."""
    base = {
        "event_id": event_id or str(uuid.uuid4()),
        "type": event_type,
        "version": 1,
        "occurred_at": "2026-12-01T20:15:00+00:00",
    }
    if event_type == "ops.error":
        return {
            **base,
            "error": {
                "origin": "worker",
                "task": "release-matching",
                "label": "Match release sightings",
                "message": "RuntimeError. See the worker log for details.",
                # manual=True: no traceback.
                "traceback": None if manual else "Traceback (most recent call last): ...",
            },
        }
    if event_type == "ops.claim_review":
        # manual=True: the matcher found no claim, so there is no `claim` section.
        out = {
            **base,
            "review": {"reason": "tolerance_window", "detail": None},
            "sighting": {
                "id": 19,
                "source": "tracker",
                "source_label": "Tracker",
                "name": "Show.S01.2160p.WEB-DL.DV-GRP",
            },
        }
        if not manual:
            out["claim"] = {
                "id": 42,
                "member": "alice",
                "media_type": "tv",
                "tmdb_id": 1399,
                "season_number": 1,
                "variant_key": "res=2160p",
                "title": "Game of Thrones",
                "year": 2011,
                "created_at": "2026-11-20T10:00:00+00:00",
                "expires_at": None,
            }
        return out
    if event_type == "ops.review_summary":
        # manual=True: every new item has the same reason, from one source.
        return {
            **base,
            "summary": {
                "new": 120,
                "in_review": 135,
                "reasons": {"no_group": 120} if manual else {"no_group": 110, "unknown_title": 10},
                "sources": {"tracker": 120} if manual else {"tracker": 100, "irc": 20},
                "examples": [{"id": 19, "name": "Show.S01.2160p.WEB-DL.DV", "reason": "no_group"}],
            },
        }
    if event_type == "ops.points_report":
        # manual=True: no members to report.
        return {
            **base,
            "report": {
                "generated_at": "2026-12-07T09:00:04+00:00",
                "window_days": 42,
                "minimum": 10.0,
                "counts": {} if manual else {"at_risk": 1},
                "members": []
                if manual
                else [
                    {
                        "member": "alice",
                        "status": "at_risk",
                        "active": 11.0,
                        "all_time": 80.0,
                        "falling": 3.0,
                        "minimum": 10.0,
                        "exempt": False,
                        "last_completion": "2026-11-20T10:00:00+00:00",
                        "needs_value": 0,
                    }
                ],
            },
        }
    if event_type == "request.opened":
        # Not about a claim. manual=True: a request the matcher couldn't
        # place yet, so `work` is null.
        return {
            "event_id": event_id or str(uuid.uuid4()),
            "type": event_type,
            "version": 1,
            "occurred_at": "2026-12-01T20:15:00+00:00",
            "request": {
                "id": 8,
                "source": {"name": "tracker", "label": "Tracker"},
                "name": "Some Movie 2010 2160p",
                "url": "https://tracker.example/requests/8812",
                "requested_at": "2026-12-01T20:00:00+00:00",
                "claimed_on_tracker": False,
                "reward": {"amount": 125000.0, "unit": "BON"},
            },
            "work": None
            if manual
            else {
                "media_type": "movie",
                "tmdb_id": 550,
                "title": "Some Movie",
                "season_number": None,
                "episode_number": None,
                "variant_key": "res=2160p",
                "variant_label": "2160p",
                "path": "/title/movie/550",
            },
        }
    if event_type == "forum.topic_published":
        # Not about a claim. manual=True: a category without Announce.
        return {
            "event_id": event_id or str(uuid.uuid4()),
            "type": event_type,
            "version": 1,
            "occurred_at": "2026-12-01T20:15:00+00:00",
            "category": {
                "id": 2,
                "name": "News",
                "slug": "news",
                "visibility": "members",
                "news": True,
                "announce": not manual,
            },
            "topic": {
                "id": 31,
                "title": "New encoding guidelines",
                "path": "/forum/news/31",
                "author": "bob",
                "body": "The **new** guidelines apply from Monday.",
                "published_at": "2026-12-01T20:15:00+00:00",
            },
        }
    if event_type == "tool.released":
        # Not about a claim: no `claim` section.
        return {
            "event_id": event_id or str(uuid.uuid4()),
            "type": event_type,
            "version": 1,
            "occurred_at": "2026-12-01T20:15:00+00:00",
            "tool": {
                "id": 3,
                "name": "Encode helper",
                "download_url": "https://example.org/encode-helper",
                "path": "/tools#tool-3",
            },
            "release": {
                "id": 12,
                "version": "2.4.0",
                "important": True,
                "announce": not manual,
                "changelog": "- Faster scene detection.",
                "author": "bob",
                "created_at": "2026-12-01T20:15:00+00:00",
            },
        }
    event = {
        "event_id": event_id or str(uuid.uuid4()),
        "type": event_type,
        "version": 1,
        "occurred_at": "2026-12-01T20:15:00+00:00",
        "claim": {
            "id": 42,
            "member": "alice",
            "media_type": "tv",
            "tmdb_id": 1399,
            "season_number": 1,
            "variant_key": "res=2160p",
            "title": "Game of Thrones",
            "year": 2011,
            "created_at": "2026-11-20T10:00:00+00:00",
            "expires_at": None,
        },
    }
    if event_type == "claim.completed":
        event["completion"] = {
            "mode": "automatic",
            "reason": "Matched Show.S01.2160p.WEB-DL.DV-GRP from Tracker.",
            "actor": None,
            "episode_count": 10,
        }
        event["release"] = {"id": 7, "name": "Show.S01.2160p.WEB-DL.DV-GRP"}
        event["sighting"] = {
            "id": 19,
            "source": "reference",
            "source_item_id": "abc-123",
            "published_at": "2026-12-01T20:00:00+00:00",
            "url": "https://tracker.example/t/abc-123",
        }
        if manual:
            event["completion"] = {
                "mode": "manual",
                "reason": "Seen on the tracker",
                "actor": "bob",
                "episode_count": None,
            }
            event["release"] = event["sighting"] = None
    elif event_type == "claim.canceled":
        event["cancellation"] = (
            {"actor": "bob", "reason": "Duplicate of another claim."}
            if manual
            else {"actor": "alice", "reason": None}
        )
    elif event_type == "claim.renewed":
        event["claim"]["expires_at"] = "2026-12-31T20:15:00+00:00"
        event["renewal"] = (
            {"mode": "extended", "actor": "bob", "reason": "Waiting for the disc."}
            if manual
            else {"mode": "renewed", "actor": "alice", "reason": None}
        )
    elif event_type == "claim.expired":
        event["claim"]["expires_at"] = "2026-12-01T20:15:00+00:00"
    elif event_type != "claim.created":
        raise ValueError(f"unknown event type {event_type!r}")
    return event


class ConsumerChecks:
    """Consumer conformance (docs/reference/contracts/completion-event.md).

    Define `deliver`; if the registration names `events`, define an `events`
    fixture returning the same list.
    """

    @pytest.fixture
    def deliver(self) -> Callable[[dict], None]:
        pytest.fail("define a `deliver` fixture returning the consumer's deliver function")

    def test_accepts_an_automatic_completion(self, deliver):
        deliver(sample_event())

    def test_accepts_a_manual_completion(self, deliver):
        deliver(sample_event(manual=True))

    def test_accepts_the_same_event_twice(self, deliver):
        # Delivery is at least once; deduplicating on event_id is the consumer's job.
        event = sample_event()
        deliver(event)
        deliver(dict(event))

    @pytest.fixture
    def events(self) -> list[str]:
        """The event types the consumer's registration names (override to match it)."""
        return ["claim.completed"]

    def test_accepts_each_event_type_it_subscribes_to(self, deliver, events):
        for event_type in events:
            deliver(sample_event(event_type=event_type))
            # manual=True: by a manager; for tool.released and forum.topic_published,
            # one not to announce; for request.opened, one with no title yet.
            if event_type in (
                "claim.canceled",
                "claim.renewed",
                "tool.released",
                "forum.topic_published",
                "request.opened",
                "ops.error",
                "ops.claim_review",
                "ops.points_report",
                "ops.review_summary",
            ):
                deliver(sample_event(event_type=event_type, manual=True))

    def test_ignores_unknown_fields(self, deliver):
        event = sample_event()
        event["added_in_a_later_minor"] = {"x": 1}
        event["claim"]["also_new"] = True
        deliver(event)


class PollingConsumerChecks:
    """Contract 2.0: the consumer's polling loop against `FakeConsumerCore`.

    Define `poll`: a function `poll(core_url, token)` that runs one pass (asks
    for events until none are left, handles each, acknowledges them) and
    returns. It must raise when the core refuses it (bad token, disabled).
    Optionally define `events` (the types the consumer is registered for) and
    `failing_event`: an event your handler refuses, to check that the consumer
    reports it as failed instead of dropping it or stopping.
    """

    @pytest.fixture
    def poll(self) -> Callable[[str, str], Any]:
        pytest.fail("define a `poll` fixture: poll(core_url, token) runs one pass")

    @pytest.fixture
    def events(self) -> list[str]:
        return ["claim.completed"]

    @pytest.fixture
    def failing_event(self) -> dict | None:
        return None

    @pytest.fixture
    def consumer_core(self, events):
        with FakeConsumerCore(events=tuple(events)) as core:
            yield core

    def _queue_samples(self, core: FakeConsumerCore, events: list[str], copies: int = 1) -> None:
        for _ in range(copies):
            core.queue(*(sample_event(event_type=t) for t in events))

    def test_acknowledges_every_event(self, poll, consumer_core, events):
        self._queue_samples(consumer_core, events)
        poll(consumer_core.url, consumer_core.token)
        assert consumer_core.rejected() == []
        assert consumer_core.unacknowledged() == []
        assert consumer_core.failures() == {}

    def test_reads_more_than_one_page(self, poll, consumer_core, events):
        # More events than the largest page: the pass keeps asking until none are left.
        self._queue_samples(consumer_core, events, copies=-(-(MAX_LIMIT + 1) // len(events)))
        poll(consumer_core.url, consumer_core.token)
        assert consumer_core.unacknowledged() == []

    def test_copes_with_getting_an_event_again(self, poll, consumer_core, events):
        # A lease that runs out before the acknowledgement arrives hands the
        # event out again: delivery is at least once.
        self._queue_samples(consumer_core, events)
        poll(consumer_core.url, consumer_core.token)
        for d in consumer_core.deliveries.values():
            d.status = "pending"
        consumer_core.expire_leases()
        poll(consumer_core.url, consumer_core.token)
        assert consumer_core.rejected() == []
        assert consumer_core.unacknowledged() == []

    def test_ignores_unknown_fields(self, poll, consumer_core):
        event = sample_event()
        event["added_in_a_later_minor"] = {"x": 1}
        consumer_core.queue(event)
        poll(consumer_core.url, consumer_core.token)
        assert consumer_core.delivered() == [event["event_id"]]

    def test_reports_a_failure(self, poll, consumer_core, failing_event):
        if failing_event is None:
            pytest.skip("no `failing_event` fixture")
        good = sample_event()
        consumer_core.queue(failing_event, good)
        poll(consumer_core.url, consumer_core.token)
        assert list(consumer_core.failures()) == [failing_event["event_id"]]
        assert consumer_core.delivered() == [good["event_id"]]

    @pytest.mark.parametrize("refusal", ["bad_token", "consumer_disabled"])
    def test_reports_refusals(self, poll, consumer_core, refusal):
        consumer_core.queue(sample_event())
        token = consumer_core.token
        if refusal == "bad_token":
            token = "cc_wrong"
        else:
            consumer_core.enabled = False
        with pytest.raises(Exception):  # noqa: B017 - any error the consumer raises
            poll(consumer_core.url, token)
