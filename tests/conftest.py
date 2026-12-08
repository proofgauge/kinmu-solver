import copy
from pathlib import Path

import pytest
import yaml

from kinmu.model import build_config, load_config

ROOT = Path(__file__).resolve().parents[1]
DEMO = ROOT / "examples" / "demo_ward" / "ward.yaml"
CARE = ROOT / "examples" / "care_2shift" / "ward.yaml"


@pytest.fixture(scope="session")
def demo_raw():
    return yaml.safe_load(DEMO.read_text(encoding="utf-8"))


@pytest.fixture
def demo_cfg():
    return load_config(DEMO)


def cfg_from(raw, base=DEMO.parent, **over):
    r = copy.deepcopy(raw)
    r.update(over)
    return build_config(r, base)


def blank_roster(cfg, code="休"):
    return {s.id: [code] * cfg.ndays for s in cfg.staff}
