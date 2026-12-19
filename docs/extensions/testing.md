# Test your extension

The [adapter test kit](https://github.com/jesterr0/ENC0RE/tree/main/adapters/testkit) checks that a release source or completion consumer follows the Enc0re contracts, without installing the core:

- [Release source 1.0](../reference/contracts/release-source.md) (covering batch and item routes)
- [Completion consumer 2.0](../reference/contracts/completion-event.md)
- [Registration 1.0](../reference/contracts/extensions.md)

It needs Python 3.12+ and pytest, and imports nothing from the core. It carries its own copy of the contract rules; the core's test suite fails when the two disagree.

## Checking a release source

The kit starts a fake core (an HTTP server on a free local port) that answers the ingest routes with the core's rules: token, disabled source, 2 MB body limit, contract version, all-or-nothing validation, checkpoint, replay. It also answers `POST /withdrawals` (counts, replay-safe, the 30% `mass_withdrawal` guard unless `force`) and `GET /items` (live IDs, paged), and a batch restores a withdrawn item. It answers the same three for the tracker's requests (`POST /requests`, `POST /request-withdrawals` with the guard only from 20 live requests, `GET /request-items`), stored in `FakeCore.tracker_requests` (`request_snapshot()` to compare); `check_request` / `check_request_batch` apply the core's rules without a server. It does no matching. The checks below don't cover withdrawing (when to withdraw is the adapter's call); test that with `FakeCore` directly.

Write one test module in your adapter's repository:

```python
import pytest
from enc0re_testkit import Adapter, AdapterChecks

from my_adapter import poll_once


class TestMySource(AdapterChecks):
    @pytest.fixture
    def adapter(self, tmp_path):
        return Adapter(
            run=lambda url, token: poll_once(url, token, input=FIXTURE),
            extension_id="my-tracker",  # optional: also check the registration
        )
```

`run(core_url, token)` is one pass: read the input, submit whatever is new, return. Give it the same input every time, with at least one item, and enough items for two batches if your adapter batches. It must raise when the core refuses a request (any non-`200` it can't recover from).

Optional fields of `Adapter`:

| Field | Default | Use |
| --- | --- | --- |
| `reset` | `None` | A function that forgets state the adapter keeps outside the core (a local cursor file). |
| `uses_checkpoint` | `True` | Set `False` if the adapter does not resume from the checkpoint it stores in the core. |
| `extension_id` | `None` | Its ID in the `enc0re.extensions` entry point group. |

What the checks cover:

| Check | Passes when |
| --- | --- |
| `test_first_pass_is_accepted` | Every batch is valid and uses a contract version the core lists. |
| `test_second_pass_creates_and_updates_nothing` | Running again on the same input changes nothing. |
| `test_resumes_from_its_checkpoint` | It stores a checkpoint and does not resend items before it. |
| `test_replay_from_scratch_changes_nothing` | Without a checkpoint it resends everything, and the sightings are identical (built from the input, not the clock). |
| `test_recovers_from_a_failed_request` | After a `503` before anything was stored, or a dropped connection after the batch was stored, the next pass leaves the core with exactly what a clean run gives. |
| `test_reports_refusals` | A bad token, a disabled source, or an unsupported contract makes the pass raise. |
| `test_registration` | The installed registration is valid and declares `release_source`. |

## Checking a completion consumer

Contract 2.0 has two parts to check: the loop that asks for events and acknowledges them, and the handler that acts on each event.

```python
import pytest
from enc0re_testkit import ConsumerChecks, PollingConsumerChecks, sample_event

from my_consumer import handle, poll_once


class TestMyLoop(PollingConsumerChecks):
    @pytest.fixture
    def poll(self, tmp_path, monkeypatch):
        monkeypatch.setenv("MY_CONSUMER_OUTPUT", str(tmp_path / "out"))
        return lambda url, token: poll_once(url, token)

    @pytest.fixture
    def events(self):
        return ["claim.completed", "claim.created"]  # the types it is registered for


class TestMyHandler(ConsumerChecks):
    @pytest.fixture
    def deliver(self, tmp_path, monkeypatch):
        monkeypatch.setenv("MY_CONSUMER_OUTPUT", str(tmp_path / "out"))
        return handle
```

`poll(core_url, token)` is one pass: ask for events until none are left, handle and acknowledge each, return. It runs against `FakeConsumerCore`, a fake core on a free local port that answers the consumer API with the core's rules (token, paused consumer, `limit`, leases, acknowledgements).

| Check | Passes when |
| --- | --- |
| `test_acknowledges_every_event` | Every event it was given is acknowledged as delivered, and every request was valid. |
| `test_reads_more_than_one_page` | With more events than one page holds, it keeps asking until none are left. |
| `test_copes_with_getting_an_event_again` | An event handed out a second time (a lease that ran out) is acknowledged again without error. |
| `test_ignores_unknown_fields` | An event with fields from a later minor version is delivered. |
| `test_reports_a_failure` | With a `failing_event` fixture (an event your handler refuses), that event is acknowledged as failed and the others as delivered. Skipped without the fixture. |
| `test_reports_refusals` | A bad token or a paused consumer makes the pass raise. |

`ConsumerChecks` calls the handler directly with `claim.completed` version 1 events: an automatic and a manual completion, the same event twice (delivery is at least once), and an event with fields from a later minor version. With an `events` fixture it also sends a sample of each type, with both the member's and a manager's version of `claim.canceled` and `claim.renewed`, both an announced and an unannounced `tool.released` (it has no `claim` section), `forum.topic_published` from a category with and without Announce, and `request.opened` for a request with and without a title yet. `sample_event(event_type=...)` builds any of them for your own tests (the claim events' `claim.year` is 2011 in the sample; it is `null` in a real event when the catalog has no date). The handler must not raise for any of them. Add your own assertions after the `yield` if you use one, as the [reference adapter's contract test](https://github.com/jesterr0/ENC0RE/blob/main/adapters/reference/tests/test_contract.py) does.

## Other helpers

- `FakeCore`: use it directly in your own tests (`with FakeCore() as core: ...`; `core.url`, `core.token`, `core.snapshot()` (a withdrawn item carries `"withdrawn": true`), `core.live_ids()`, `core.withdrawn`, `core.rejected()`, `core.fail_post(n, mode)`). `FakeCore(contracts=(...))` limits the versions it accepts.
- `check_batch(payload)`: validates one request body and returns the normalized sightings, or raises `ContractError` with the same `code` and `errors` the core would send.
- `check_withdrawal(payload)`: the same for a withdrawal body; returns `(source_item_ids, force)`.
- `check_registration(ext_id, registration)`: the list of problems with a registration dict.
- `sample_event(manual=False)`: a `claim.completed` event.
- `FakeConsumerCore`: the consumer API on its own (`with FakeConsumerCore(events=(...)) as core: core.queue(event)`; `core.url`, `core.token`, `core.delivered()`, `core.failures()`, `core.unacknowledged()`, `core.expire_leases()`, `core.rejected()`; set `core.enabled = False` to pause it).
- `check_ack(payload)`: validates an acknowledgement body and returns `(delivered_ids, [(event_id, error)])`, or raises `ConsumerContractError` with the core's `code` and `errors`.

## Running the reference adapter's checks

The reference adapter ([`adapters/reference/`](https://github.com/jesterr0/ENC0RE/tree/main/adapters/reference)) is the worked example; its `tests/test_contract.py` runs the kit against both halves. From a checkout of the repository:

```sh
uv run --no-project --python 3.13 --with ./adapters/reference --with ./adapters/testkit \
  pytest adapters/testkit/tests adapters/reference/tests
```