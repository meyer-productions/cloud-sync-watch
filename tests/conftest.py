import pathlib
import sys

import pytest

BASE = pathlib.Path(__file__).resolve().parent.parent
sys.path[:0] = [str(BASE / "src/package/lib"), str(BASE / "tests"), str(BASE / "tools")]

import csw  # noqa: E402
import fake_microsoft  # noqa: E402
import wizard  # noqa: E402


class Clock:
    """Testuhr: sleep() stellt sie vor, statt zu warten."""
    now = 1800000000.0

    def time(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


@pytest.fixture
def clock(monkeypatch):
    c = Clock()
    monkeypatch.setattr(csw.time, "time", c.time)
    monkeypatch.setattr(wizard, "sleep", c.sleep)
    return c


@pytest.fixture
def ms(tmp_path, monkeypatch, clock):
    m = fake_microsoft.Microsoft()
    (tmp_path / "var").mkdir()
    (tmp_path / "volume1/Daten/Anna").mkdir(parents=True)
    (tmp_path / "volume1/Daten/Projekte").mkdir()
    monkeypatch.setattr(csw, "VAR", str(tmp_path / "var"))
    monkeypatch.setattr(csw, "ROOT", str(tmp_path))
    monkeypatch.setattr(csw, "http", m.http)
    monkeypatch.setattr(csw, "service_alive", lambda: True)
    monkeypatch.setattr(csw, "desktop", lambda *a: m.log.append("desktop %s %s" % a))
    m.root = tmp_path
    return m
