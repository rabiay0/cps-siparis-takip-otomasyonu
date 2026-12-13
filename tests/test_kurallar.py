"""
İş kurallarının testleri. Tarayıcı veya portal erişimi gerektirmez:
    pytest -q
"""
from datetime import date

import config
from cps_scraper import (
    parse_dt, step_status, choose_actualize_target_date,
    classify_step_eksigi, aggregate_order,
)
from cps_bot import beklenen_pl_tarihi

BUGUN = date(2026, 3, 10)


# ── Tarih ayrıştırma ─────────────────────────────────────────────────────────

def test_parse_dt_noktali_ve_egik_cizgili():
    assert parse_dt("05.03.2026") == date(2026, 3, 5)
    assert parse_dt("5/3/2026") == date(2026, 3, 5)


def test_parse_dt_gecersiz():
    assert parse_dt("") is None
    assert parse_dt("tarih yok") is None
    assert parse_dt("31.02.2026") is None


# ── Adım durumu ──────────────────────────────────────────────────────────────

def test_step_status():
    assert step_status("01.03.2026", "", BUGUN) == "LATE"
    assert step_status("12.03.2026", "", BUGUN) == "SOON"
    assert step_status("30.03.2026", "", BUGUN) == ""
    assert step_status("01.03.2026", "02.03.2026", BUGUN) == "OK"


# ── GE (gerçekleşen) yazma kuralı ────────────────────────────────────────────

def test_ge_bos_pl_gecmis_ise_pl_yazilir():
    pl = date(2026, 3, 1)
    hedef, _ = choose_actualize_target_date(pl, None, BUGUN)
    assert hedef == pl


def test_ge_bos_pl_bugun_ise_yazilir():
    hedef, _ = choose_actualize_target_date(BUGUN, None, BUGUN)
    assert hedef == BUGUN


def test_pl_gelecekte_ise_yazilmaz():
    hedef, _ = choose_actualize_target_date(date(2026, 3, 20), None, BUGUN)
    assert hedef is None


def test_ge_doluysa_dokunulmaz():
    hedef, neden = choose_actualize_target_date(date(2026, 3, 1), date(2026, 3, 2), BUGUN)
    assert hedef is None and neden == "GE dolu"


def test_supheli_ge_strict_modda_dokunulmaz():
    pl, ge = date(2026, 3, 1), date(2025, 1, 1)   # 180 günden fazla fark
    hedef, neden = choose_actualize_target_date(pl, ge, BUGUN, mode="strict")
    assert hedef is None and "Şüpheli" in neden


def test_supheli_ge_aggressive_modda_pl_yazilir():
    pl, ge = date(2026, 3, 1), date(2025, 1, 1)
    hedef, _ = choose_actualize_target_date(pl, ge, BUGUN, mode="aggressive")
    assert hedef == pl


def test_pl_yoksa_yazilmaz():
    hedef, _ = choose_actualize_target_date(None, None, BUGUN)
    assert hedef is None


# ── PL (planlanan) hesaplama ─────────────────────────────────────────────────

def test_pl_yukleme_tarihinden_geri_sayilir():
    yukleme = date(2027, 1, 30)
    offset = config.STEP_OFFSETS_FROM_LOADING["kumas_iplik"]
    beklenen = date.fromordinal(yukleme.toordinal() - offset)
    assert beklenen_pl_tarihi(yukleme, "kumas_iplik") == beklenen


def test_tum_pl_tarihleri_yuklemeden_once():
    yukleme = date(2027, 1, 30)
    for key in config.STEP_OFFSETS_FROM_LOADING:
        assert beklenen_pl_tarihi(yukleme, key) < yukleme


# ── Sipariş sınıflandırma ────────────────────────────────────────────────────

def test_uc_veya_daha_fazla_bos_adim_yeni_siparistir():
    adimlar = config.AKSIYON_ADIMLARI[:4]
    defined = {s: True for s in adimlar}
    pl = {s: None for s in adimlar}
    ge = {s: None for s in adimlar}
    notu, yeni = classify_step_eksigi(defined, pl, ge)
    assert yeni and notu == config.YENI_SIPARIS_NOTU


def test_tek_bos_adim_buyer_yeni_step():
    adimlar = config.AKSIYON_ADIMLARI[:3]
    defined = {s: True for s in adimlar}
    pl = {adimlar[0]: None, adimlar[1]: BUGUN, adimlar[2]: BUGUN}
    ge = {s: None for s in adimlar}
    notu, yeni = classify_step_eksigi(defined, pl, ge)
    assert not yeni and notu == config.BUYER_YENI_STEP_NOTU


def test_aggregate_order_en_kritik_durumu_secer():
    step = config.AKSIYON_ADIMLARI[0]
    kayitlar = [
        {"Komponent": "MODEL-A - Siyah", "Step": step, "PL_raw": "01.03.2026", "GE_raw": "01.03.2026"},
        {"Komponent": "MODEL-A - Beyaz", "Step": step, "PL_raw": "01.03.2026", "GE_raw": ""},
    ]
    model, stat, *_ , komp = aggregate_order(kayitlar, BUGUN)
    assert model == "MODEL-A"
    assert stat[step] == "LATE"               # bir komponent gecikmişse adım gecikmiş sayılır
    assert komp[step]["bos"] == ["MODEL-A - Beyaz"]
