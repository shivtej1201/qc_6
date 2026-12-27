"""E2E D-12: `docker compose up --build` must be able to build the image.

The image was based on the Playwright 1.49 image for Ubuntu 22.04 (jammy). Its Python is 3.10, while requirements.txt
pins packages that need 3.11+ (fastapi 0.164 among them, and pyproject.toml says requires-python >= 3.11), so
`pip install -r requirements.txt` failed and no container could start. It also pinned Playwright 1.63 against 1.49's
browsers. These checks read the files themselves; the image build itself was run end to end (docs/e2e-testing)."""
import os
import re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# Python of the Ubuntu release each Playwright Python image is built on
UBUNTU_PYTHON = {"focal": (3, 8), "jammy": (3, 10), "noble": (3, 12)}


def _read(name: str) -> str:
    with open(os.path.join(ROOT, name), encoding="utf-8") as f:
        return f.read()


def _base_image():
    m = re.search(r"^FROM\s+mcr\.microsoft\.com/playwright/python:v([\d.]+)-(\w+)\s*$", _read("Dockerfile"), re.M)
    assert m, "the Dockerfile no longer starts from a versioned Playwright Python image; update this test"
    return m.group(1), m.group(2)


def test_the_image_is_the_playwright_version_requirements_pin():
    version, _ = _base_image()
    pin = re.search(r"^playwright==([\d.]+)", _read("requirements.txt"), re.M).group(1)
    assert version == pin, f"image has Playwright {version}'s browsers, requirements.txt installs Playwright {pin}"


def test_the_image_python_is_one_qc_supports():
    _, distro = _base_image()
    need = tuple(int(x) for x in re.search(r'requires-python\s*=\s*">=([\d.]+)"', _read("pyproject.toml")).group(1).split("."))
    assert distro in UBUNTU_PYTHON, f"unknown Ubuntu release {distro!r}: add its Python to UBUNTU_PYTHON"
    assert UBUNTU_PYTHON[distro] >= need, f"{distro} has Python {UBUNTU_PYTHON[distro]}, QC needs {need}+"
