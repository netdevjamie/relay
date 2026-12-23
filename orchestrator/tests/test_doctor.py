"""Tests for orchestrator/doctor.py (scaffold)."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from doctor import HEADER, run_doctor


class TestRunDoctorScaffold:
    def test_returns_zero_prints_the_header_and_says_it_is_a_scaffold(self, capsys):
        assert run_doctor() == 0
        out = capsys.readouterr().out
        assert HEADER in out
        assert "scaffold" in out.lower()
