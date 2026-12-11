"""Print a platform capability report without opening any device."""

import argparse
import json

from observation.config import ConfigError
from platform_adapters.configuration import load_platform_config
from platform_adapters.registry import PlatformFactory


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", default="config/simulation.example.json")
    args = parser.parse_args()
    try:
        profile = load_platform_config(args.config)
    except ConfigError as error:
        parser.exit(1, f"{error}\n")
    print(json.dumps(PlatformFactory().capabilities(profile), indent=2))


if __name__ == "__main__":
    main()
