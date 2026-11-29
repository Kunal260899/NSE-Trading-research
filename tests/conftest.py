from datetime import datetime, timezone

import pytest


@pytest.fixture
def base_time():
    return datetime(2026, 11, 16, 3, 45, tzinfo=timezone.utc)
