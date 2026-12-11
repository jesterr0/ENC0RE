"""Compatibility test kit for Enc0re adapters (release sources and completion consumers).

Standard library plus pytest; it imports nothing from the core. See README.md.
"""

from enc0re_testkit.checks import Adapter, AdapterChecks, ConsumerChecks, clean_pass, sample_event
from enc0re_testkit.contract import (
    SUPPORTED_CONTRACTS,
    ContractError,
    check_batch,
    check_log_batch,
    check_request,
    check_request_batch,
    check_withdrawal,
)
from enc0re_testkit.fake_core import FakeCore, Request
from enc0re_testkit.registration import check_registration, installed_registration

__all__ = [
    "SUPPORTED_CONTRACTS",
    "Adapter",
    "AdapterChecks",
    "ConsumerChecks",
    "ContractError",
    "FakeCore",
    "Request",
    "check_batch",
    "check_log_batch",
    "check_registration",
    "check_request",
    "check_request_batch",
    "check_withdrawal",
    "clean_pass",
    "installed_registration",
    "sample_event",
]
