"""Write snapshot.json: the API answers of the project's own SIMULATION fixture. Run from the repository root:

python -m cloudflare.export_snapshot
"""

import json
from pathlib import Path
from tempfile import TemporaryDirectory

from fastapi.testclient import TestClient

from observation.dashboard.api import PREFIX, create_app
from observation.dashboard.data import DashboardData
from observation.dashboard.seed import demo_profile, seed, with_directory
from platform_adapters.configuration import load_platform_config


def export():
    with TemporaryDirectory() as directory:
        profile = with_directory(load_platform_config("config/notifications.example.json"), Path(directory))
        seed(profile)
        app = create_app(DashboardData(demo_profile(profile), simulation=True), allowed_hosts=("testserver",))
        with TestClient(app) as client:
            def get(path):
                response = client.get(f"{PREFIX}/{path}")
                response.raise_for_status()
                return response.json()

            result = {name: get(name) for name in ("health", "status", "devices", "config")}
            result.update({name: get(f"{name}?limit=100")["items"] for name in ("detections", "recordings", "notifications")})
            ids = [row["recording_id"] for row in result["recordings"]]
            result["verify"] = {key: get(f"recordings/{key}/verify") for key in ids}
            result["preview"] = {key: get(f"recordings/{key}/preview") for key in ids}
    if not (result["status"]["simulation"] and result["config"]["simulation"] and result["health"]["simulation"]):
        raise RuntimeError("only simulation data may be published")
    result["status"]["storage"]["free_bytes"] = None  # the disk of the computer that ran this script
    return result


if __name__ == "__main__":
    Path(__file__).with_name("snapshot.json").write_text(json.dumps(export(), separators=(",", ":")) + "\n")
