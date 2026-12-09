# Test your extension

The [adapter test kit](https://github.com/jesterr0/ENC0RE/tree/main/adapters/testkit) checks that a release source or completion consumer follows the Enc0re contracts, without installing the core:

- [Release source 1.0](../reference/contracts/release-source.md) (covering batch and item routes)
- [Completion consumer 1.0](../reference/contracts/completion-event.md)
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

```python
from enc0re_testkit import ConsumerChecks


class TestMyConsumer(ConsumerChecks):
    @pytest.fixture
    def deliver(self, tmp_path, monkeypatch):
        monkeypatch.setenv("MY_CONSUMER_OUTPUT", str(tmp_path / "out"))
        return my_consumer.deliver
```

It sends `claim.completed` version 1 events: an automatic and a manual completion, the same event twice (delivery is at least once), and an event with fields from a later minor version. If your registration names `events`, add an `events` fixture returning the same list; the checks then send a sample of each type, with both the member's and a manager's version of `claim.canceled` and `claim.renewed`, both an announced and an unannounced `tool.released` (it has no `claim` section), `forum.topic_published` from a category with and without Announce, and `request.opened` for a request with and without a title yet. `sample_event(event_type=...)` builds any of them for your own tests (the claim events' `claim.year` is 2011 in the sample; it is `null` in a real event when the catalog has no date). `deliver` must not raise for any of them. Add your own assertions after the `yield` if you use one, as the [reference adapter's contract test](https://github.com/jesterr0/ENC0RE/blob/main/adapters/reference/tests/test_contract.py) does.

## Other helpers

- `FakeCore`: use it directly in your own tests (`with FakeCore() as core: ...`; `core.url`, `core.token`, `core.snapshot()` (a withdrawn item carries `"withdrawn": true`), `core.live_ids()`, `core.withdrawn`, `core.rejected()`, `core.fail_post(n, mode)`). `FakeCore(contracts=(...))` limits the versions it accepts.
- `check_batch(payload)`: validates one request body and returns the normalized sightings, or raises `ContractError` with the same `code` and `errors` the core would send.
- `check_withdrawal(payload)`: the same for a withdrawal body; returns `(source_item_ids, force)`.
- `check_registration(ext_id, registration)`: the list of problems with a registration dict.
- `sample_event(manual=False)`: a `claim.completed` event.

## Running the reference adapter's checks

The reference adapter ([`adapters/reference/`](https://github.com/jesterr0/ENC0RE/tree/main/adapters/reference)) is the worked example; its `tests/test_contract.py` runs the kit against both halves. From a checkout of the repository:

```sh
uv run --no-project --python 3.13 --with ./adapters/reference --with ./adapters/testkit \
  pytest adapters/testkit/tests adapters/reference/tests
```