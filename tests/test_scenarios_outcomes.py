"""The hand-run scenarios (``tests/scenarios/``) give the outcome their README states.

Each program is localised as in the README's example: the scenarios folder is the
repository, the program the entry point, no functions named. Outcome classes:

* localised: ``DONE`` with ranked suspects, the first one at the given line;
* clean: ``DONE`` without suspects ("No runtime defect observed");
* (``REVIEW_REQUIRED`` would be inconclusive: no scenario should give it.)

07 (``RecursionError``) used to be inconclusive: the error stopped the recording
before it was written. FocusTracer now closes the recorded frames with it, so 07
is localised at the recursive call.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from kio2.contract import Kio2Input
from kio2.localizer import localize

SCENARIOS = Path(__file__).parent / "scenarios"

LOCALISED = {  # program -> (function, line) of the first suspect
    "02_kullanici_profil_guncelleme.py": ("update_user_role", 4),
    "05_veritabani_baglanti_havuzu.py": ("acquire_connection", 8),
    "06_musteri_indirim_kuponu.py": ("apply_coupon", 4),
    "07_faktoriyel_hesaplama.py": ("recursive_factorial", 6),
    "10_dizi_elemanlari_farki.py": ("calculate_adjacent_differences", 6),
    "11_urun_fiyat_guncelleme.py": ("apply_global_discount", 7),
    "15_onbellek_temizleme.py": ("clear_expired_cache", 6),
}
CLEAN = [
    "01_siparis_toplami_hesaplama.py", "01_fixed_siparis_toplami_hesaplama.py",
    "03_sicaklik_degerleri_ortalamasi.py", "04_banka_hesabi_para_cekme.py",
    "08_sensor_verisi_loglayici.py", "09_kullanici_kayit_sifre_kontrol.py",
    "12_dosya_icerigi_ayristirici.py", "13_abonelik_yenileme.py", "14_iki_listenin_kesisimi.py",
]


def test_every_scenario_is_classified():
    assert sorted([*LOCALISED, *CLEAN]) == sorted(p.name for p in SCENARIOS.glob("[0-9]*.py"))


def _localize(program: str, tmp_path, monkeypatch):
    monkeypatch.setenv("KIO2_TRACE_DIR", str(tmp_path))
    return localize(Kio2Input(target_script=program, working_directory=str(SCENARIOS)))


@pytest.mark.parametrize("program", sorted(LOCALISED))
def test_scenario_with_runtime_error_is_localised(program, tmp_path, monkeypatch):
    result = _localize(program, tmp_path, monkeypatch)
    assert result.status == "DONE", result.message
    top = result.suspect_lines[0]
    assert (top.function, top.line) == LOCALISED[program]
    assert top.dependency == "criterion"
    assert result.criterion.startswith(f"exception@{program}:")


@pytest.mark.parametrize("program", CLEAN)
def test_scenario_with_wrong_result_is_clean(program, tmp_path, monkeypatch):
    result = _localize(program, tmp_path, monkeypatch)
    assert result.status == "DONE", result.message
    assert not result.suspect_lines
    assert "No runtime defect observed" in result.message
