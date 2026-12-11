"""Tests run as dev, against a throwaway data dir, with no secrets or network.

Paths are fixed when crewai_bot.config is imported, so the environment is set
here, before any test imports the package.
"""

import os
import tempfile

os.environ["CREWAI_BOT_DATA"] = tempfile.mkdtemp(prefix="crewai-bot-test-")
os.environ.pop("CREWAI_BOT_ENV", None)
os.environ.pop("SSM_PARAMETER_PREFIX", None)
