"""Start an isolated offline fixture for the browser suite."""

from pathlib import Path
from tempfile import TemporaryDirectory

import sys
import uvicorn

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from observation.dashboard.api import create_app
from observation.dashboard.data import DashboardData
from observation.dashboard.seed import demo_profile, seed, with_directory
from platform_adapters.configuration import load_platform_config


with TemporaryDirectory() as directory:
    profile = with_directory(load_platform_config("config/notifications.example.json"), Path(directory))
    seed(profile)
    data = DashboardData(demo_profile(profile), simulation=True)
    uvicorn.run(create_app(data, ui_directory="dashboard/out"), host="127.0.0.1", port=8767, access_log=False)
