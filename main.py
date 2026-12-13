"""
main.py — İş akışı orkestrasyonu, Excel raporlama ve bildirimler.
Selenium detaylarını CPSBot'a, okuma ve iş kurallarını cps_scraper'a bırakır.
"""
import shutil
import time
import traceback
from datetime import datetime

import pandas as pd
from openpyxl import load_workbook
from openpyxl.styles import PatternFill
from selenium.common.exceptions import (
    InvalidSessionIdException, StaleElementReferenceException, WebDriverException,
)
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC

from config import (
    logger,
    SOON_DAYS, NEAR_DAYS,
    MAX_ORDERS, LIST_WAIT,
    UNDEFINED_STEP_TOKEN, MISSING_PLAN_TEXT,
    GREEN_DONE_TOKEN, RED_SOON_TOKEN, BLUE_NEAR_TOKEN,
    YENI_SIPARIS_NOTU, OUTLET_STEP_TANIMSIZ_NOTU, BUYER_STEP_ATAMA_NOTU,
    TAKIP_KOLONLARI, AKSIYON_ADIMLARI,
    ENABLE_AUTO_PO_FLOW, ENABLE_AUTO_PLAN_INSERT, ENABLE_SOON_TO_ACTUAL_WRITE,
    AUTO_FALLBACK_TO_FIRST_NEW_ORDER, TEST_OTOMASYON_SIPARIS_NO,
    BASE_DIR, DEBUG_PRINT_TERMINAL_RAPOR,
    ENABLE_BUYER_GRUP_FILTRESI,
)
from cps_scraper import (
    parse_dt, read_tracking_records_for_order,
    aggregate_order, classify_step_eksigi,
    detect_model_from_row, detect_merch_alt_grup_from_row,
    build_tanimsiz_step_row, TRACKING_ACILAMADI_NOTU,
)
from cps_bot import CPSBot

LIST_ROW_CSS   = "sp-cps-orders mat-row"
ORDER_NO_CSS   = "mat-cell:nth-child(2) span"
BOS_SONUC      = {"success": [], "failed": [], "suspicious": [], "skipped": []}


# =============================================================================
# Bildirimler
# =============================================================================

def show_completion_popup(message: str):
    """Windows'ta mesaj kutusu, diğer sistemlerde tkinter veya terminal bildirimi."""
    try:
        import ctypes
        ctypes.windll.user32.MessageBoxW(0, message, "✅ CPS Otomasyon Tamamlandı", 0x40 | 0x40000)
        return
    except Exception:
        pass
    try:
        import tkinter as tk
        from tkinter import messagebox
        root = tk.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        messagebox.showinfo("✅ CPS Otomasyon Tamamlandı", message)
        root.destroy()
        return
    except Exception:
        pass
    print(f"\a🔔 Bitiş: {message}")


# =============================================================================
# Terminal raporu
# =============================================================================

def terminal_rapor(siparis_no, model_name, step_stat, step_pl, today, komp_ge_durum=None):
    lates = [(s, step_pl[s]) for s in AKSIYON_ADIMLARI if step_stat.get(s) == "LATE"]
    soons = [(s, step_pl[s]) for s in AKSIYON_ADIMLARI if step_stat.get(s) == "SOON"]

    komp_eksik_uyari = []
    for _step, _durum in (komp_ge_durum or {}).items():
        if _durum.get("bos"):
            komp_eksik_uyari.append(f"'{_step}': {', '.join(_durum['bos'])} → GE eksik")

    print(f"\n{'='*70}")
    print(f"📦 Sipariş: {siparis_no}  |  Model: {model_name or '(bilinmiyor)'}")
    print(f"{'='*70}")
    if not lates and not soons and not komp_eksik_uyari:
        print("  ✅ Aksiyon gerekmiyor")
    else:
        for step, pl in lates:
            diff = (today - pl).days if pl else "?"
            print(f"  🔴 GECİKMİŞ: '{step}' → PL: {pl.strftime('%d.%m.%Y') if pl else '?'} ({diff}g geçti)")
        for step, pl in soons:
            diff = (pl - today).days if pl else "?"
            print(f"  🟡 YAKLAŞIYOR: '{step}' → PL: {pl.strftime('%d.%m.%Y') if pl else '?'} ({diff}g kaldı)")
        for uyari in komp_eksik_uyari:
            print(f"  ⚠️ KOMPONENTLERİN GE'Sİ EKSİK: {uyari}")
    print(f"{'='*70}")
    return {"late_count": len(lates), "soon_count": len(soons)}


# =============================================================================
# Excel
# =============================================================================

def excel_highlight(filepath: str):
    wb = load_workbook(filepath)
    ws = wb["MATRIS"]

    def fill(hex_):
        return PatternFill(start_color=hex_, end_color=hex_, fill_type="solid")

    fills = {
        "yesil": fill("C6EFCE"), "sari": fill("FFFF00"), "kirmizi": fill("FFB3B3"),
        "mavi": fill("CFE8FF"), "mor": fill("E6D9FF"), "acik_sari": fill("FFFDEB"),
        "turuncu": fill("FFD580"),
    }

    header  = [str(c.value or "").strip() for c in ws[1]]
    sno_col = header.index("Siparis_No") + 1 if "Siparis_No" in header else None
    not_col = header.index("Durum_Notu") + 1 if "Durum_Notu" in header else None

    for row in ws.iter_rows(min_row=2):
        for cell in row:
            val = str(cell.value or "").strip()
            if val.startswith(GREEN_DONE_TOKEN):
                cell.fill  = fills["yesil"]
                cell.value = val.replace(f"{GREEN_DONE_TOKEN}|", "", 1)
            elif val == MISSING_PLAN_TEXT:
                cell.fill = fills["sari"]
            elif val == RED_SOON_TOKEN:
                cell.fill, cell.value = fills["kirmizi"], ""
            elif val == BLUE_NEAR_TOKEN:
                cell.fill, cell.value = fills["mavi"], ""
            elif val == UNDEFINED_STEP_TOKEN:
                cell.value = "X"

        not_val = str(row[not_col - 1].value or "").strip() if not_col else ""
        if not_val == YENI_SIPARIS_NOTU and sno_col:
            row[sno_col - 1].fill = fills["mor"]
        if not_val in {OUTLET_STEP_TANIMSIZ_NOTU, BUYER_STEP_ATAMA_NOTU}:
            for c in row:
                c.fill = fills["acik_sari"]
        if not_val == TRACKING_ACILAMADI_NOTU:
            for c in row:
                c.fill = fills["turuncu"]

    # ISLEM_LOG: başarısız satırları kırmızı işaretle (manuel takip için)
    if "ISLEM_LOG" in wb.sheetnames:
        ws_log = wb["ISLEM_LOG"]
        log_header = [str(c.value or "").strip() for c in ws_log[1]]
        if "Sonuc" in log_header:
            idx = log_header.index("Sonuc")
            for log_row in ws_log.iter_rows(min_row=2):
                if "BAŞARISIZ" in str(log_row[idx].value or ""):
                    for cell in log_row:
                        cell.fill = fills["kirmizi"]

    wb.save(filepath)


def merge_actualize_result(acc: dict, new_data: dict) -> dict:
    acc = acc if isinstance(acc, dict) else {k: [] for k in BOS_SONUC}
    if not isinstance(new_data, dict):
        return acc
    for key in BOS_SONUC:
        acc.setdefault(key, [])
        if isinstance(new_data.get(key), list):
            acc[key].extend(new_data[key])
    return acc


# =============================================================================
# Sipariş otomasyon akışı
# =============================================================================

def run_order_automation(bot: CPSBot, siparis_no: str, model_name: str,
                         is_yeni_siparis: bool, records: list, today) -> tuple:
    """
    Tek sipariş için PL yazma + actualize (+ deneysel PO/tedarikçi) akışı.
    Dönüş: (herhangi_aksiyon_yapıldı, actualize_result, adim_sonuclari)
    """
    if TEST_OTOMASYON_SIPARIS_NO and siparis_no != TEST_OTOMASYON_SIPARIS_NO:
        return False, {k: [] for k in BOS_SONUC}, {}

    logger.info("Otomasyon başlıyor: %s", siparis_no)
    adim = {
        "po_indirme": False,
        "tedarikci_atama": False,
        "actualize_result": {k: [] for k in BOS_SONUC},
        "pl_results": [],
    }

    try:
        if ENABLE_AUTO_PO_FLOW and is_yeni_siparis:
            adim["po_indirme"]      = bot.try_download_po()
            adim["tedarikci_atama"] = bot.try_assign_supplier()

        if ENABLE_AUTO_PLAN_INSERT:
            records, adim["pl_results"] = bot.fill_missing_plan_dates(records, today)

        if ENABLE_SOON_TO_ACTUAL_WRITE:
            adim["actualize_result"] = bot.actualize_all_steps(
                records=records, today=today, siparis_no=siparis_no, model_name=model_name,
            )
    except Exception as e:
        logger.error("run_order_automation hata: %s — %s", siparis_no, e, exc_info=True)
        bot.debug_screenshot(f"order_automation_{siparis_no}")

    any_action = any([
        adim["po_indirme"], adim["tedarikci_atama"],
        any(p.get("ok") for p in adim["pl_results"]),
        bool(adim["actualize_result"]["success"]),
    ])
    return any_action, adim["actualize_result"], adim


def _find_list_row(bot: CPSBot, siparis_no: str):
    """Listede satırı sipariş numarasına göre yeniden bulur (stale element'e karşı)."""
    for r in bot.driver.find_elements(By.CSS_SELECTOR, LIST_ROW_CSS):
        try:
            el = r.find_element(By.CSS_SELECTOR, ORDER_NO_CSS)
            if (el.text or el.get_attribute("innerText") or "").strip() == siparis_no:
                return r
        except Exception:
            continue
    return None


def _open_order(bot: CPSBot, siparis_no: str) -> bool:
    """Siparişin takip ekranını açar; açılmazsa listeye dönüp bir kez daha dener."""
    for deneme in range(2):
        if deneme:
            bot.listeye_don()
            time.sleep(1.5)
            if not bot.switch_to_cps_list_context():
                return False
        row = _find_list_row(bot, siparis_no)
        if row is None:
            return False
        bot.robust_click(row.find_element(By.CSS_SELECTOR, ORDER_NO_CSS))
        try:
            WebDriverWait(bot.driver, 5).until(
                lambda d: d.find_elements(By.CSS_SELECTOR, ".mat-tab-body-active")
            )
        except Exception:
            pass
        if bot.switch_to_tracking_context():
            return True
        logger.warning("Tracking açılmadı (%d. deneme): %s", deneme + 1, siparis_no)
    return False


def _build_matrix_row(siparis_no, model_name, merch, durum_notu, is_yeni,
                      step_defined, step_pl, step_ge, auto_steps, merged, today) -> dict:
    row_dict = {
        "Siparis_No": siparis_no, "Model": model_name,
        "Merch_Alt_Grup": merch, "Durum_Notu": durum_notu,
    }
    for step in TAKIP_KOLONLARI:
        if not step_defined.get(step):
            row_dict[step] = UNDEFINED_STEP_TOKEN
            continue
        pl_d, ge_d = step_pl.get(step), step_ge.get(step)
        if is_yeni and step in AKSIYON_ADIMLARI and pl_d is None and ge_d is None:
            row_dict[step] = MISSING_PLAN_TEXT
        elif pl_d is not None and ge_d is not None:
            row_dict[step] = f"{GREEN_DONE_TOKEN}|{ge_d.strftime('%d.%m.%Y')}"
        elif step in auto_steps:
            row_dict[step] = f"{GREEN_DONE_TOKEN}|{today.strftime('%d.%m.%Y')}"
        elif pl_d is not None:
            diff = (pl_d - today).days
            if diff <= SOON_DAYS:            # gecikmiş veya 3 gün içinde
                row_dict[step] = RED_SOON_TOKEN
            elif diff in NEAR_DAYS:
                row_dict[step] = BLUE_NEAR_TOKEN
            else:
                row_dict[step] = ""
        elif ge_d is not None:
            row_dict[step] = ge_d.strftime("%d.%m.%Y")
        else:
            row_dict[step] = ""

    if merged["success"]:
        adimlar = ", ".join(sorted({a.get("step", "") for a in merged["success"]}))
        row_dict["Son_Islem"]    = f"✅ {today.strftime('%d.%m.%Y')}: {adimlar}"
        row_dict["Islem_Tarihi"] = datetime.now().strftime("%d.%m.%Y %H:%M")
    else:
        row_dict["Son_Islem"] = row_dict["Islem_Tarihi"] = ""
    return row_dict


# =============================================================================
# Ana akış
# =============================================================================

def veri_topla():
    all_raw_records = []
    matrix_rows     = []
    aksiyon_ozeti   = []
    gerceklestiye   = []
    islem_log       = []
    today           = datetime.now().date()
    run_message     = "İşlem tamamlandı."
    bot             = CPSBot(headless=False)

    try:
        logger.info("=== CPS Otomasyon başlıyor ===")
        bot.login()
        bot.cps_listesine_git_menu()
        if not bot.switch_to_cps_list_context():
            raise RuntimeError("Liste context'e girilemedi (ilk açılış).")
        WebDriverWait(bot.driver, LIST_WAIT).until(
            EC.presence_of_element_located((By.CSS_SELECTOR, LIST_ROW_CSS))
        )
        if ENABLE_BUYER_GRUP_FILTRESI:
            bot.uygula_siparis_filtresi()

        hedef = MAX_ORDERS if MAX_ORDERS is not None else float("inf")
        print(f"\nBugün: {today.strftime('%d.%m.%Y')} | SOON eşiği: {SOON_DAYS} gün | Hedef: {hedef}\n")

        deneme = okunan = fallback = oto_tetik = 0
        hedef_goruldu  = False
        sayfa_no       = 1
        stop           = False
        crash_recovery = False          # True ise sonraki_sayfa atlanır (bot yeniden başladı)
        islenen_siparisler: set = set()  # Çökme sonrası tekrar işlemeyi önler

        while deneme < hedef and not stop:
            if not bot.is_alive():
                run_message = "Tarayıcı oturumu koptu."
                logger.error(run_message)
                break

            if not bot.switch_to_cps_list_context():
                try:
                    bot.cps_listesine_git_menu()
                    bot.switch_to_cps_list_context()
                except Exception as e:
                    logger.error("Liste açılamadı: %s", e)
                    break

            rows = bot.driver.find_elements(By.CSS_SELECTOR, LIST_ROW_CSS)
            if not rows:
                print("⚠️ Listede satır yok.")
                break

            # Sipariş numaralarını önceden oku — detay açılınca satırlar stale olur
            sayfa_nos = []
            for r in rows:
                try:
                    el = r.find_element(By.CSS_SELECTOR, ORDER_NO_CSS)
                    no = (el.text or el.get_attribute("innerText") or "").strip()
                    if no:
                        sayfa_nos.append(no)
                except Exception as e:
                    logger.debug("sipariş no okuma: %s", e)
            print(f"\nSayfa {sayfa_no}: {len(sayfa_nos)} sipariş")

            for sira, siparis_no in enumerate(sayfa_nos):
                if deneme >= hedef:
                    break
                if siparis_no in islenen_siparisler:
                    continue

                deneme    += 1
                merch      = ""
                model_name = ""
                row_added  = False

                try:
                    print(f"\n>>> {deneme}. sipariş: {siparis_no} (sayfa {sayfa_no}, satır {sira+1})")

                    if not bot.switch_to_cps_list_context():
                        matrix_rows.append(build_tanimsiz_step_row(siparis_no, "", ""))
                        fallback += 1
                        row_added = True
                        continue

                    row = _find_list_row(bot, siparis_no)
                    if row is None:
                        logger.warning("Satır bulunamadı: %s", siparis_no)
                        matrix_rows.append(build_tanimsiz_step_row(siparis_no, "", ""))
                        fallback += 1
                        row_added = True
                        continue

                    model_name = detect_model_from_row(row)
                    merch      = detect_merch_alt_grup_from_row(row)
                    print(f"🔎 {siparis_no} | Model: {model_name or '-'} | Merch: {merch or '-'}")
                    if TEST_OTOMASYON_SIPARIS_NO and siparis_no == TEST_OTOMASYON_SIPARIS_NO:
                        hedef_goruldu = True

                    if not _open_order(bot, siparis_no):
                        matrix_rows.append(build_tanimsiz_step_row(
                            siparis_no, model_name, merch, neden="tracking_acilmadi"))
                        fallback += 1
                        row_added = True
                        bot.listeye_don()
                        continue

                    records, meta = read_tracking_records_for_order(bot.driver, siparis_no)
                    all_raw_records.extend(records)
                    if not meta.get("tracking_opened"):
                        matrix_rows.append(build_tanimsiz_step_row(siparis_no, model_name, merch))
                        fallback += 1
                        row_added = True
                        bot.listeye_don()
                        continue

                    model_name, step_stat, step_pl, step_ge, step_defined, komp_ge_durum = \
                        aggregate_order(records, today)

                    if DEBUG_PRINT_TERMINAL_RAPOR:
                        ozet = terminal_rapor(siparis_no, model_name, step_stat, step_pl, today, komp_ge_durum)
                    else:
                        ozet = {
                            "late_count": sum(1 for s in AKSIYON_ADIMLARI if step_stat.get(s) == "LATE"),
                            "soon_count": sum(1 for s in AKSIYON_ADIMLARI if step_stat.get(s) == "SOON"),
                        }
                    if ozet["late_count"] or ozet["soon_count"]:
                        aksiyon_ozeti.append({"siparis_no": siparis_no, "model": model_name,
                                              "late": ozet["late_count"], "soon": ozet["soon_count"]})

                    durum_notu, is_yeni = classify_step_eksigi(step_defined, step_pl, step_ge)

                    did, auto_res, adim_ref = run_order_automation(
                        bot, siparis_no, model_name, is_yeni, records, today)
                    merged = merge_actualize_result({k: [] for k in BOS_SONUC}, auto_res)
                    if did:
                        oto_tetik += 1
                    elif (AUTO_FALLBACK_TO_FIRST_NEW_ORDER and is_yeni and oto_tetik == 0
                          and not TEST_OTOMASYON_SIPARIS_NO):
                        did2, ar2, adim_ref = run_order_automation(bot, siparis_no, model_name, True, records, today)
                        merged = merge_actualize_result(merged, ar2)
                        oto_tetik += int(did2)

                    gerceklestiye.extend(merged["success"])

                    # ISLEM_LOG
                    log_ts = datetime.now().strftime("%d.%m.%Y %H:%M")
                    base = {"Tarih": log_ts, "Siparis_No": siparis_no, "Model": model_name}
                    for pl in adim_ref.get("pl_results", []):
                        islem_log.append({**base,
                            "Komponent": pl.get("komponent", ""), "Step": pl.get("step", ""),
                            "Islem": "PL Yazıldı" if pl.get("ok") else "PL Yazma Denemesi",
                            "Sonuc": f"Tarih: {pl.get('date', '')}" if pl.get("ok")
                                     else f"BAŞARISIZ: {pl.get('reason', '')}"})
                    for ok in merged["success"]:
                        islem_log.append({**base,
                            "Komponent": ok.get("komponent", ""), "Step": ok.get("step", ""),
                            "Islem": "Actualize (GE yazıldı)", "Sonuc": f"Tarih: {ok.get('date', '')}"})
                    for fail in merged["failed"]:
                        islem_log.append({**base,
                            "Komponent": fail.get("komponent", ""), "Step": fail.get("step", ""),
                            "Islem": "GE Yazma Denemesi",
                            "Sonuc": f"YAZMA BAŞARISIZ: {fail.get('reason', '')}"})

                    # Başarılı actualize'ları bellekte GE'ye işle
                    for ok in merged["success"]:
                        p = parse_dt(ok.get("date"))
                        if ok.get("step") and p:
                            step_ge[ok["step"]] = p
                    auto_steps = {a.get("step") for a in merged["success"] if a.get("step")}

                    matrix_rows.append(_build_matrix_row(
                        siparis_no, model_name, merch, durum_notu, is_yeni,
                        step_defined, step_pl, step_ge, auto_steps, merged, today))
                    row_added = True
                    okunan   += 1

                    if merged["failed"]:
                        print(f"    ❌ Başarısız: {[(f.get('komponent',''), f.get('step','')) for f in merged['failed']]}")

                    if not bot.listeye_don():
                        raise RuntimeError("Listeye dönülemedi.")
                    islenen_siparisler.add(siparis_no)

                except (InvalidSessionIdException, WebDriverException) as e:
                    logger.error("Session/WebDriver koptu, yeniden başlatılıyor: %s", e)
                    if not row_added:
                        matrix_rows.append(build_tanimsiz_step_row(siparis_no, model_name, merch))
                        fallback += 1
                    try:
                        bot.quit()
                    except Exception:
                        pass
                    try:
                        time.sleep(3.0)
                        bot = CPSBot(headless=False)
                        bot.login()
                        bot.cps_listesine_git_menu()
                        if not bot.switch_to_cps_list_context():
                            raise RuntimeError("Yeniden başlatma sonrası liste açılamadı.")
                        if ENABLE_BUYER_GRUP_FILTRESI:
                            bot.uygula_siparis_filtresi()
                        logger.info("Bot yeniden başlatıldı, sayfa 1'den devam ediliyor.")
                        sayfa_no = 1
                        crash_recovery = True
                        break
                    except Exception as restart_err:
                        logger.error("Bot yeniden başlatma başarısız: %s", restart_err)
                        run_message = "Tarayıcı oturumu koptu ve yeniden başlatılamadı."
                        stop = True
                        break
                except StaleElementReferenceException as e:
                    logger.warning("Stale element: %s", e)
                    if not row_added:
                        matrix_rows.append(build_tanimsiz_step_row(siparis_no, model_name, merch))
                        fallback += 1
                    bot.listeye_don()
                except Exception as e:
                    logger.error("Sipariş işleme hatası: %s — %s", siparis_no, e, exc_info=True)
                    if not row_added:
                        matrix_rows.append(build_tanimsiz_step_row(siparis_no, model_name, merch))
                        fallback += 1
                    bot.listeye_don()

            if stop or deneme >= hedef:
                break
            if crash_recovery:
                crash_recovery = False
                continue
            sayfa_no += 1
            if not bot.sonraki_sayfa():
                print("ℹ️ Liste sonu.")
                break

        # ── Özet ──────────────────────────────────────────────────────────────
        print(f"\n{'#'*70}\n  ÖZET — {today.strftime('%d.%m.%Y')}")
        print(f"  Denenen: {deneme} | Okunan: {okunan} | Fallback: {fallback} | Otomasyon: {oto_tetik}")
        if TEST_OTOMASYON_SIPARIS_NO and not hedef_goruldu:
            print(f"  ⚠️ Test siparişi {TEST_OTOMASYON_SIPARIS_NO} bulunamadı.")
        if aksiyon_ozeti:
            print(f"  Aksiyon gerektiren: {len(aksiyon_ozeti)}")
            for a in aksiyon_ozeti:
                print(f"  📌 {a['siparis_no']} ({a['model']}) Geç:{a['late']} Yaklaşan:{a['soon']}")
        else:
            print("  ✅ Tüm siparişler güncel.")
        for g in gerceklestiye:
            print(f"  🛠️ {g['siparis_no']} [{g.get('komponent','')}] {g['step']} → {g['date']}")
        print(f"{'#'*70}\n")

        # ── Excel ──────────────────────────────────────────────────────────────
        kolonlar = (["Siparis_No", "Model", "Merch_Alt_Grup"] + TAKIP_KOLONLARI
                    + ["Durum_Notu", "Son_Islem", "Islem_Tarihi"])
        df_matrix = pd.DataFrame(matrix_rows).reindex(columns=kolonlar, fill_value="")
        df_raw    = pd.DataFrame(all_raw_records)
        log_cols  = ["Tarih", "Siparis_No", "Model", "Komponent", "Step", "Islem", "Sonuc"]
        df_log    = pd.DataFrame(islem_log).reindex(columns=log_cols, fill_value="")

        out = str(BASE_DIR / "cps_matris.xlsx")
        tmp = str(BASE_DIR / "cps_matris_tmp.xlsx")
        with pd.ExcelWriter(tmp, engine="openpyxl") as writer:
            df_matrix.to_excel(writer, sheet_name="MATRIS",    index=False)
            df_raw.to_excel(   writer, sheet_name="RAW",       index=False)
            df_log.to_excel(   writer, sheet_name="ISLEM_LOG", index=False)
        excel_highlight(tmp)

        # Hedef dosya Excel'de açık olabilir; 30 sn kapatılmasını bekle
        for _attempt in range(30):
            try:
                shutil.move(tmp, out)
                break
            except PermissionError:
                if _attempt == 0:
                    print("⚠️  cps_matris.xlsx açık — lütfen Excel'i kapatın (30 sn bekleniyor)...")
                time.sleep(1)
        else:
            out = tmp
            print(f"⚠️  Excel kapatılmadı. Dosya şuraya kaydedildi: {out}")
        logger.info("Excel yazıldı: %s", out)
        print(f"✅ Excel: {out}")
        run_message = f"Tamamlandı. Denenen:{deneme}, Okunan:{okunan}, Fallback:{fallback}."

    except Exception as e:
        run_message = f"Kritik hata: {type(e).__name__}"
        logger.critical("Kritik hata: %s", e, exc_info=True)
        traceback.print_exc()
    finally:
        logger.info("=== Bot kapatılıyor ===")
        bot.quit()
        show_completion_popup(run_message)


if __name__ == "__main__":
    veri_topla()
