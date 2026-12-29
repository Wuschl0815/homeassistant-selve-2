from unittest.mock import patch

import pytest


@pytest.fixture(autouse=True)
def no_retry_delay():
    with patch("custom_components.selve_home_server_2.RETRY_DELAY", 0):
        yield
