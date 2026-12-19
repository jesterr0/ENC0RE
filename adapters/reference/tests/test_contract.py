"""The reference adapter against the compatibility test kit (adapters/testkit).

This is the worked example for adapter authors: subclass the kit's check
classes and give them your adapter.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from enc0re_reference_adapter import consumer
from enc0re_reference_adapter.consumer import ConsumerCore, poll_once
from enc0re_reference_adapter.source import Core, run
from enc0re_testkit import Adapter, AdapterChecks, ConsumerChecks, PollingConsumerChecks, sample_event

FEED = json.loads((Path(__file__).parents[1] / "examples" / "feed.json").read_text("utf-8"))


class TestReleaseSource(AdapterChecks):
    @pytest.fixture
    def adapter(self) -> Adapter:
        # Batches of two, so the three-item feed takes two requests.
        return Adapter(
            run=lambda url, token: run(Core(url, token), FEED, batch_size=2),
            extension_id="reference",
        )


class TestConsumer(ConsumerChecks):
    @pytest.fixture
    def deliver(self, tmp_path, monkeypatch):
        events = tmp_path / "events.jsonl"
        monkeypatch.setenv("ENC0RE_REFERENCE_EVENTS_FILE", str(events))
        yield consumer.deliver
        # The reference consumer also deduplicates: each event id once.
        ids = [json.loads(line)["event_id"] for line in events.read_text("utf-8").splitlines()]
        assert len(ids) == len(set(ids))


class TestPollingConsumer(PollingConsumerChecks):
    @pytest.fixture
    def poll(self, tmp_path, monkeypatch):
        monkeypatch.setenv("ENC0RE_REFERENCE_EVENTS_FILE", str(tmp_path / "events.jsonl"))
        return lambda url, token: poll_once(ConsumerCore(url, token))

    @pytest.fixture
    def failing_event(self, tmp_path):
        # The handler raises on an event it can't write; the consumer reports it as failed.
        event = sample_event()
        (tmp_path / "events.jsonl").mkdir()  # nothing can be written to a directory
        return event

    def test_reports_a_failure(self, poll, consumer_core, failing_event):
        consumer_core.queue(failing_event)
        poll(consumer_core.url, consumer_core.token)
        assert list(consumer_core.failures()) == [failing_event["event_id"]]
        assert consumer_core.delivered() == []
