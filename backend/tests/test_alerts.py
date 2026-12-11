from datetime import datetime, timezone

import pytest

from trdr.alerts import Alerter, RecordingSink
from trdr.clock import FixedClock


UTC = timezone.utc
NOW = datetime(2026, 1, 5, 15, 0, tzinfo=UTC)


def test_alert_is_sent_once_until_the_dedupe_key_changes():
    sink = RecordingSink()
    alerter = Alerter(sink, FixedClock(NOW))
    assert alerter.send("drift", "critical", "state differs") is True
    assert alerter.send("drift", "critical", "state differs") is False
    assert len(sink.alerts) == 1
    assert sink.alerts[0].created_at == NOW

    assert alerter.send("drift", "critical", "state differs", dedupe_key="next") is True
    assert len(sink.alerts) == 2


def test_alert_inputs_are_validated():
    alerter = Alerter(RecordingSink(), FixedClock(NOW))
    with pytest.raises(ValueError, match="severity"):
        alerter.send("drift", "fatal", "message")
    with pytest.raises(ValueError, match="kind and message"):
        alerter.send("", "warning", "message")
