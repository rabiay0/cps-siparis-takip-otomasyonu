"""
cps_scraper.py — Sadece DOM okuma / tablo parse işlemleri ve iş kuralları.
Selenium driver'a dokunur ama tıklama / form doldurma yapmaz.
"""
import re
import logging
from datetime import date
from selenium.webdriver.common.by import By
from selenium.common.exceptions import StaleElementReferenceException

from config import (
    STEP_CLASS_KEYWORDS, TAKIP_KOLONLARI, AKSIYON_ADIMLARI,
    SONRADAN_EKLENEBILEN_STEPLER, SOON_DAYS,
    YENI_SIPARIS_NOTU, BUYER_YENI_STEP_NOTU,
    OUTLET_STEP_TANIMSIZ_NOTU, BUYER_STEP_ATAMA_NOTU,
    UNDEFINED_STEP_TOKEN, DEBUG_PRINT_RECORDS,
    BUYER_GRUP_FILTRESI,
)

logger = logging.getLogger("cps.scraper")

# ── Tarih ayrıştırma ─────────────────────────────────────────────────────────

def parse_dt(s: str):
    txt = (s or "").strip().replace("/", ".")
    m = re.search(r"(\d{1,2})\.(\d{1,2})\.(\d{4})", txt)
    if not m:
        return None
    try:
        return date(int(m.group(3)), int(m.group(2)), int(m.group(1)))
    except Exception:
        return None


_CELL_DATE_RE = re.compile(r"^\d{1,2}\.\d{1,2}\.\d{4}$")


def _extract_date_text_from_el(el) -> str:
    raw = (el.get_attribute("textContent") or el.text or el.get_attribute("innerText") or "").strip()
    for line in raw.splitlines():
        line = line.strip()
        if line and _CELL_DATE_RE.match(line):
            return line
    return ""


def read_pl_ge_from_cell(cell) -> tuple:
    pl, ge = "", ""
    try:
        els = cell.find_elements(By.CSS_SELECTOR, ".component__planned-date .data")
        if els:
            pl = _extract_date_text_from_el(els[0])
    except Exception as e:
        logger.debug("planned-date okuma hatası: %s", e)
    try:
        els = cell.find_elements(By.CSS_SELECTOR, ".component__actual-date .data")
        if els:
            ge = _extract_date_text_from_el(els[0])
    except Exception as e:
        logger.debug("actual-date okuma hatası: %s", e)

    # PL fallback: sadece PL boşsa dene.
    # GE için regex fallback YOK — hücre metnindeki 2. tarihi GE saymak HATALI.
    # Komşu hücrelerden tarih sızıyor, 1. komponentin GE'si herkese yansıyor.
    if not pl:
        try:
            raw_txt = (cell.text or cell.get_attribute("innerText") or "").replace("/", ".")
            dates = re.findall(r"\d{1,2}\.\d{1,2}\.\d{4}", raw_txt)
            if dates:
                pl = dates[0]
        except Exception as e:
            logger.debug("PL regex fallback: %s", e)
    return pl, ge


def identify_step_from_cell(cell):
    cls      = (cell.get_attribute("class") or "").lower()
    data_col = (cell.get_attribute("data-column") or "").lower()
    haystack = f"{cls} {data_col}"
    matches  = [(name, kw) for name, kw in STEP_CLASS_KEYWORDS.items() if kw.lower() in haystack]
    if not matches:
        return None
    if len(matches) > 1:
        if "pp-test-onay" in cls:
            return "Mükemmel PP Test Onay Tarihi"
        pp_non_test = [m for m in matches if "Test" not in m[0] and "pp" in m[1]]
        if pp_non_test:
            return pp_non_test[0][0]
    matches.sort(key=lambda x: len(x[1]), reverse=True)
    return matches[0][0]


def identify_step_from_label_text(cell) -> str:
    """CSS class eşleşmediğinde hücre metninden step adını bulmaya çalışır."""
    try:
        txt = (cell.text or cell.get_attribute("innerText") or "").strip().lower()
    except Exception:
        return None
    label_map = {
        "baskıya": "Baskıya/Nakışa/Boyaya Başlama Tarihi",
        "nakışa":  "Baskıya/Nakışa/Boyaya Başlama Tarihi",
        "boyaya":  "Baskıya/Nakışa/Boyaya Başlama Tarihi",
        "kumaş":   "Kumaş/İplik Alım Tarihi",
        "iplik":   "Kumaş/İplik Alım Tarihi",
        "paketleme başlangıç": "Paketleme Başlangıç Tarihi",
        "paketleme bitiş":     "Paketleme Bitiş Tarihi",
        "gs onay":             "GS Onay Tarihi",
        "etiket onay":         "Etiket Onay Tarihi",
        "fit onay":            "Fit Onay Tarihi",
        "üretim başlangıç":    "Üretim Başlangıç Tarihi",
        "üretim bitiş":        "Üretim Bitiş Tarihi",
        "pp test":             "Mükemmel PP Test Onay Tarihi",
        "pp onay":             "Mükemmel PP Onay Tarihi",
        "yükleme":             "CPS Yükleme Tarihi",
        "cps yükleme":         "CPS Yükleme Tarihi",
    }
    for keyword, step_name in label_map.items():
        if keyword in txt:
            return step_name
    return None


# ── Tracking tablosu okuma ────────────────────────────────────────────────────

def get_real_tracking_table(driver):
    tables = driver.find_elements(By.CSS_SELECTOR, "mat-table, mat-mdc-table, table")
    for t in tables:
        cells = t.find_elements(By.CSS_SELECTOR, "mat-cell, mat-mdc-cell, cdk-cell, td")
        for c in cells:
            cls      = (c.get_attribute("class") or "").lower()
            data_col = (c.get_attribute("data-column") or "").lower()
            haystack = f"{cls} {data_col}"
            for kw in STEP_CLASS_KEYWORDS.values():
                if kw.lower() in haystack:
                    return t
    return None


def _read_loading_date_fallback(cell) -> str:
    """CPS Yükleme Tarihi hücresi farklı yapıda olabilir: <a>, <span> veya <div> içindeki tek tarih."""
    try:
        for a_el in cell.find_elements(By.TAG_NAME, "a"):
            t = _extract_date_text_from_el(a_el)
            if t:
                return t
    except Exception as e:
        logger.debug("CPS Yükleme <a> okuma: %s", e)
    try:
        for tag in ("span", "div"):
            for el in cell.find_elements(By.TAG_NAME, tag):
                t = _extract_date_text_from_el(el)
                if t:
                    return t
    except Exception as e:
        logger.debug("CPS Yükleme span/div okuma: %s", e)
    return ""


def read_tracking_records_for_order(driver, siparis_no: str, table=None):
    """
    Tracking tablosundan tüm komponent × step kayıtlarını okur.

    Mimari not:
    - Komponent bazlı dict kullanılır; aynı komponentin birden fazla
      satırda bulunması durumunda veriler birleştirilir (break yok).
    - Her satır okunurken StaleElement hatası yakalanır ve retry yapılır.

    Döndürür:
        (records: list[dict], meta: dict)
        records — [{"Siparis_No", "Komponent", "Step", "PL_raw", "GE_raw"}, ...]
    """
    if table is None:
        table = get_real_tracking_table(driver)
    if not table:
        logger.warning("Tracking tablosu bulunamadı: %s", siparis_no)
        return [], {"tracking_opened": False, "reason": "table_not_found"}

    ROW_CSS = "mat-row, tr.mat-row, .mat-mdc-row, .cdk-row, tr[class*='mat-row'], tr[class*='mdc-row']"
    CELL_CSS = "mat-cell, mat-mdc-cell, cdk-cell, td"

    data_rows = table.find_elements(By.CSS_SELECTOR, ROW_CSS)
    logger.debug("Tablo satır sayısı: %d (%s)", len(data_rows), siparis_no)
    print(f"    🔍 Tablo satır sayısı: {len(data_rows)}")

    # komponent_data[comp][step_label] = {"PL_raw": ..., "GE_raw": ...}
    # Bu yapı sayesinde aynı komponentin farklı satırlardaki stepleri birleşir.
    komponent_data: dict = {}

    for row_idx, r in enumerate(data_rows):
        for _attempt in range(2):
            try:
                cells = r.find_elements(By.CSS_SELECTOR, CELL_CSS)

                # Komponent adını bul
                comp = ""
                for c in cells:
                    if "cdk-column-component" in (c.get_attribute("class") or "").lower():
                        comp = (c.text or c.get_attribute("innerText") or "").strip().split("\n")[0].strip()
                        break

                if not comp:
                    # Komponent hücresi yok — CPS Yükleme Tarihi gibi özel adımlar bu satırda olabilir
                    for c in cells:
                        step = identify_step_from_cell(c) or identify_step_from_label_text(c)
                        if not step or step not in SONRADAN_EKLENEBILEN_STEPLER:
                            continue
                        pl, ge = read_pl_ge_from_cell(c)
                        if step == "CPS Yükleme Tarihi" and not pl and not ge:
                            ge = _read_loading_date_fallback(c)
                        if pl or ge:
                            _scomp = "__yukleme__"
                            komponent_data.setdefault(_scomp, {})
                            _existing = komponent_data[_scomp].get(step, {})
                            komponent_data[_scomp][step] = {
                                "PL_raw": _existing.get("PL_raw") or pl,
                                "GE_raw": _existing.get("GE_raw") or ge,
                            }
                    break

                komponent_data.setdefault(comp, {})

                # Satırdaki tüm step hücrelerini oku — yeni step ise ekle,
                # zaten varsa yalnızca eksik alanı tamamla (dolu veriyi ezme)
                for c in cells:
                    step = identify_step_from_cell(c) or identify_step_from_label_text(c)
                    if not step:
                        continue
                    pl, ge = read_pl_ge_from_cell(c)

                    # CPS Yükleme Tarihi özel okuma: tek tarih, PL/GE yapısı olmayabilir.
                    if step == "CPS Yükleme Tarihi" and not pl and not ge:
                        ge = _read_loading_date_fallback(c)

                    existing = komponent_data[comp].get(step, {})
                    komponent_data[comp][step] = {
                        "PL_raw": existing.get("PL_raw") or pl,
                        "GE_raw": existing.get("GE_raw") or ge,
                    }

                break  # Bu satır başarıyla işlendi, retry döngüsünden çık

            except StaleElementReferenceException:
                if _attempt == 0:
                    try:
                        refreshed = table.find_elements(By.CSS_SELECTOR, ROW_CSS)
                        if row_idx < len(refreshed):
                            r = refreshed[row_idx]
                            continue  # retry
                        break
                    except Exception as e:
                        logger.debug("Stale refresh hatası satır %d: %s", row_idx, e)
                        break
                logger.warning("Stale element satır %d ikinci denemede başarısız: %s", row_idx, siparis_no)
                break

    # dict → list dönüşümü
    records = []
    for comp, steps in komponent_data.items():
        for step_label, dates in steps.items():
            records.append({
                "Siparis_No": siparis_no,
                "Komponent":  comp,
                "Step":       step_label,
                "PL_raw":     dates["PL_raw"],
                "GE_raw":     dates["GE_raw"],
            })

    logger.debug("%d kayıt okundu: %s", len(records), siparis_no)
    print(f"    ✔️ {len(records)} kayıt okundu")
    if DEBUG_PRINT_RECORDS:
        for rec in records:
            print(f"       • {rec['Komponent']} | {rec['Step']} | PL:{rec['PL_raw']} | GE:{rec['GE_raw']}")

    return records, {"tracking_opened": True, "reason": "ok", "record_count": len(records)}


# ── Veri işleme (tarayıcı gerektirmez, tests/ altında test edilir) ───────────

def step_status(pl_txt: str, ge_txt: str, today: date) -> str:
    ge = parse_dt(ge_txt)
    if ge:
        return "OK"
    pl = parse_dt(pl_txt)
    if not pl:
        return ""
    diff = (pl - today).days
    if diff < 0:
        return "LATE"
    if 0 <= diff <= SOON_DAYS:
        return "SOON"
    return ""


def aggregate_order(records: list, today: date):
    priority = {"LATE": 3, "SOON": 2, "OK": 1, "": 0}
    step_stat    = {s: "" for s in TAKIP_KOLONLARI}
    step_pl      = {s: None for s in TAKIP_KOLONLARI}
    step_ge      = {s: None for s in TAKIP_KOLONLARI}
    step_defined = {s: False for s in TAKIP_KOLONLARI}
    model_name   = ""

    # Komponent bazlı GE takibi: {step: {"dolu": [komp,...], "bos": [komp,...]}}
    komp_ge_durum: dict = {s: {"dolu": [], "bos": []} for s in TAKIP_KOLONLARI}

    for rec in records:
        comp = rec.get("Komponent", "").strip()
        if not model_name and comp:
            model_name = comp.split(" - ")[0].strip()

        step = rec.get("Step", "")
        if step not in TAKIP_KOLONLARI:
            continue

        step_defined[step] = True
        pl_d = parse_dt(rec.get("PL_raw", ""))
        ge_d = parse_dt(rec.get("GE_raw", ""))

        if comp:
            bucket = "dolu" if ge_d is not None else "bos"
            if comp not in komp_ge_durum[step][bucket]:
                komp_ge_durum[step][bucket].append(comp)

        st = step_status(rec.get("PL_raw", ""), rec.get("GE_raw", ""), today)
        if priority[st] > priority[step_stat[step]]:
            step_stat[step] = st
            step_pl[step]   = pl_d
            step_ge[step]   = ge_d
        if step_pl[step] is None and pl_d is not None:
            step_pl[step] = pl_d
        if step_ge[step] is None and ge_d is not None:
            step_ge[step] = ge_d

    return model_name, step_stat, step_pl, step_ge, step_defined, komp_ge_durum


def classify_step_eksigi(step_defined: dict, step_pl: dict, step_ge: dict):
    aksiyon_step_list = [s for s in AKSIYON_ADIMLARI if step_defined.get(s)]
    eksik = [
        s for s in aksiyon_step_list
        if step_pl.get(s) is None and step_ge.get(s) is None
    ]
    if len(eksik) >= 3:
        return YENI_SIPARIS_NOTU, True
    if len(eksik) == 1:
        return BUYER_YENI_STEP_NOTU, False
    return "", False


def detect_model_from_row(row) -> str:
    """Liste satırında ürün grubu adını (ör. 'Çorap') içeren ilk hücreyi model adı kabul eder."""
    anahtar = (BUYER_GRUP_FILTRESI or "").lower()
    if not anahtar:
        return ""
    try:
        cells = row.find_elements(By.CSS_SELECTOR, "mat-cell, td")
    except Exception as e:
        logger.debug("detect_model_from_row hatası: %s", e)
        return ""
    for c in cells:
        txt = (c.text or c.get_attribute("innerText") or "").strip()
        if not txt:
            continue
        first = txt.split("\n")[0].strip()
        if anahtar in first.lower():
            return first
    return ""


def detect_merch_alt_grup_from_row(row) -> str:
    try:
        cells = row.find_elements(By.CSS_SELECTOR, "mat-cell, td")
    except Exception as e:
        logger.debug("detect_merch_alt_grup_from_row hatası: %s", e)
        return ""
    adaylar = []
    for c in cells:
        txt = (c.text or c.get_attribute("innerText") or "").strip()
        if not txt:
            continue
        first = txt.split("\n")[0].strip().upper()
        if not re.fullmatch(r"[A-Z0-9]{2,6}", first) or first.isdigit():
            continue
        adaylar.append(first)
    for a in adaylar:
        if a.endswith("O"):
            return a
    return ""


# Tracking açılamayan siparişler için özel not
TRACKING_ACILAMADI_NOTU = "CPS takip ekranı açılamadı — manuel kontrol"


def build_tanimsiz_step_row(siparis_no: str, model_name: str, merch_alt_grup: str,
                            neden: str = "step_tanimsiz") -> dict:
    """
    neden:
      "step_tanimsiz"     → buyer/outlet step ataması gerekiyor (normal durum)
      "tracking_acilmadi" → tracking ekranı yüklenemedi (geçici hata)
    """
    if neden == "tracking_acilmadi":
        not_mesaji = TRACKING_ACILAMADI_NOTU
    else:
        is_outlet  = (merch_alt_grup or "").strip().upper().endswith("O")
        not_mesaji = OUTLET_STEP_TANIMSIZ_NOTU if is_outlet else BUYER_STEP_ATAMA_NOTU
    row_dict = {
        "Siparis_No":     siparis_no,
        "Model":          model_name or "(bilinmiyor)",
        "Merch_Alt_Grup": merch_alt_grup,
        "Durum_Notu":     not_mesaji,
    }
    for step in TAKIP_KOLONLARI:
        row_dict[step] = UNDEFINED_STEP_TOKEN
    return row_dict


def choose_actualize_target_date(pl_d, ge_d, today, mode: str = "strict"):
    """
    Gerçekleşen (GE) tarih seçim kuralı:
    - GE doluysa → None (dokunma). Şüpheli GE strict modda atlanır; aggressive modda üzerine yazılır.
    - PL yoksa → None
    - PL <= bugün (geçmiş veya bugün) ve GE boş → GE = PL tarihi yaz
      - ACTUALIZE_MAX_PAST_DAYS > 0 ise çok eski tarihler atlanır
      - ACTUALIZE_MAX_PAST_DAYS = 0 (varsayılan) → sınırsız
    - PL > bugün (gelecekte) → YAZMA
    """
    from config import SUSPECT_ACTUAL_MAX_AGE_DAYS, ACTUALIZE_MAX_PAST_DAYS
    if pl_d is None:
        return None, "PL yok"
    diff = (pl_d - today).days
    if ge_d is not None:
        gap = abs((pl_d - ge_d).days)
        if gap > SUSPECT_ACTUAL_MAX_AGE_DAYS:
            if mode == "aggressive" and diff <= 0:
                return pl_d, f"Şüpheli GE (fark:{gap}g) → aggressive: GE=PL yazılıyor"
            return None, f"Şüpheli GE (PL-GE farkı: {gap}g) — dokunulmadı"
        return None, "GE dolu"
    if diff <= 0:
        past_days = -diff
        if ACTUALIZE_MAX_PAST_DAYS > 0 and past_days > ACTUALIZE_MAX_PAST_DAYS:
            return None, f"PL çok eski ({past_days}g > max {ACTUALIZE_MAX_PAST_DAYS}g) — atlandı"
        return pl_d, f"PL geçmiş/bugün (diff={diff}) → GE=PL yazılıyor"
    return None, f"PL gelecekte (diff={diff}) — yazılmıyor"
