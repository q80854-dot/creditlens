"""Test settings: same security configuration, separate database (creditlens_test)."""
import os

os.environ["CREDITLENS_DB_NAME"] = "creditlens_test"
from .settings import *  # noqa: E402,F401,F403
