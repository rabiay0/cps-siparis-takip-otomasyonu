"""
config.py — Tüm sabitler, XPATH'ler ve ayar yükleme.
Başka modüller buradan import eder; ayarlar.json buradan okunur.

Gizli bilgiler (portal adresi, kullanıcı adı, şifre) koda YAZILMAZ.
Sırasıyla şu kaynaklardan okunur:
  1. Ortam değişkenleri: CPS_PORTAL_URL, CPS_KULLANICI_ADI, CPS_SIFRE
  2. ayarlar.json (depoya eklenmez, .gitignore içinde)
  3. ayarlar.example.json (depodaki örnek dosya, gizli bilgi içermez)
"""
import json
import logging
import os
from pathlib import Path
from urllib.parse import urlparse

# =============================================================================
# LOGGING — uygulama genelinde tek yapılandırma
# =============================================================================
logging.basicConfig(
    level=logging.DEBUG,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[
        logging.StreamHandler(),
        logging.FileHandler("cps_otomasyon.log", encoding="utf-8", mode="a"),
    ],
)
logger = logging.getLogger("cps")
logging.getLogger("selenium").setLevel(logging.WARNING)
logging.getLogger("urllib3").setLevel(logging.WARNING)

# =============================================================================
# SABITLER
# =============================================================================
SOON_DAYS  = 3
NEAR_DAYS  = {4, 5}
MAX_ORDERS = 20
LIST_WAIT  = 60
DETAIL_WAIT = 35
MENU_WAIT  = 30

UNDEFINED_STEP_TOKEN  = "X"
MISSING_PLAN_TEXT     = "PL Girilmeli"
GREEN_DONE_TOKEN      = "__GREEN_DONE__"
RED_SOON_TOKEN        = "__RED_SOON__"
BLUE_NEAR_TOKEN       = "__BLUE_NEAR__"

SONRADAN_EKLENEBILEN_STEPLER = {"CPS Yükleme Tarihi"}   # sadece okunur, actualize edilmez
YENI_SIPARIS_NOTU            = "Yeni Sipariş"
BUYER_YENI_STEP_NOTU         = "Buyer yeni step tanımlamış"
OUTLET_STEP_TANIMSIZ_NOTU    = "Outlet grubunda stepler tanımlı değil"
BUYER_STEP_ATAMA_NOTU        = "Buyer step ataması yapmalı"

# =============================================================================
# STEP TANIMI
# =============================================================================
# Adım adı → takip tablosundaki hücrenin CSS sınıfında geçen anahtar kelime.
# Sütun başlıkları veri hücrelerinde yazmadığı için adımlar sınıf adından tanınır.
STEP_CLASS_KEYWORDS = {
    "Paketleme Başlangıç Tarihi":              "paketleme-ba",
    "Paketleme Bitiş Tarihi":                  "paketleme-biti",
    "GS Onay Tarihi":                          "gs-onay-tarihi",
    "Etiket Onay Tarihi":                      "etiket-onay-tarihi",
    "Fit Onay Tarihi":                         "fit-onay",
    "Üretim Bitiş Tarihi":                     "retim-biti",
    "Üretim Başlangıç Tarihi":                 "retim-ba",
    "Mükemmel PP Test Onay Tarihi":            "pp-test-onay",
    "Mükemmel PP Onay Tarihi":                 "pp-onay-tarihi",
    "Kumaş/İplik Alım Tarihi":                 "kuma",
    "Baskıya/Nakışa/Boyaya Başlama Tarihi":    "baski",
    "CPS Yükleme Tarihi":                      "y-kleme",
}

TAKIP_KOLONLARI = [
    "Paketleme Başlangıç Tarihi",
    "Paketleme Bitiş Tarihi",
    "GS Onay Tarihi",
    "Etiket Onay Tarihi",
    "Fit Onay Tarihi",
    "Üretim Bitiş Tarihi",
    "Üretim Başlangıç Tarihi",
    "Kumaş/İplik Alım Tarihi",
    "Baskıya/Nakışa/Boyaya Başlama Tarihi",
    "Mükemmel PP Test Onay Tarihi",
    "Mükemmel PP Onay Tarihi",
    "CPS Yükleme Tarihi",
]

STEP_KEY_TO_LABEL = {
    "kumas_iplik":         "Kumaş/İplik Alım Tarihi",
    "uretim_baslangic":    "Üretim Başlangıç Tarihi",
    "uretim_bitis":        "Üretim Bitiş Tarihi",
    "mukemmel_pp":         "Mükemmel PP Onay Tarihi",
    "mukemmel_pp_test":    "Mükemmel PP Test Onay Tarihi",
    "gs_onay":             "GS Onay Tarihi",
    "etiket_onay":         "Etiket Onay Tarihi",
    "fit_onay":            "Fit Onay Tarihi",
    "paketleme_bitis":     "Paketleme Bitiş Tarihi",
    "baski_nakis_boya":    "Baskıya/Nakışa/Boyaya Başlama Tarihi",
    "paketleme_baslangic": "Paketleme Başlangıç Tarihi",
}

LABEL_TO_STEP_KEY = {v: k for k, v in STEP_KEY_TO_LABEL.items()}
AKSIYON_ADIMLARI  = [s for s in TAKIP_KOLONLARI if s not in SONRADAN_EKLENEBILEN_STEPLER]

# =============================================================================
# XPATH SABİTLERİ (portalın Angular Material arayüzüne göre)
# =============================================================================
LIST_TAB_BUTTON_XPATH = "//*[@id='mat-tab-group-0-label-1']"
DETAIL_TAB_CLOSE_XPATH = "//*[@id='mat-tab-group-0-label-2']/span[2]/span/mat-icon"

CPS_YONETIM_XPATH = (
    "/html/body/app-root/section/app-main/mat-drawer-container/mat-drawer-content"
    "/section/div[1]/div[2]/div/div[2]/ul/um-sub-item[3]/li/button/span[2]"
)
CPS_LIST_XPATH = (
    "/html/body/app-root/section/app-main/mat-drawer-container/mat-drawer-content"
    "/section/div[1]/div[2]/div/div[2]/ul/um-sub-item[3]/li/ul/li[2]/button[1]/span[2]"
)
FALLBACK_YONETIM_XPATHS = [
    "//*[contains(.,'CPS') and contains(.,'Yönetim')]",
    "//*[contains(.,'CPS Yönetim')]",
]
FALLBACK_LISTE_XPATHS = [
    "//*[contains(.,'CPS Sipariş Listesi')]",
    "//*[contains(.,'Sipariş Listesi')]",
]

# =============================================================================
# AYARLAR.JSON YÜKLEME
# =============================================================================
BASE_DIR = Path(__file__).resolve().parent


def _find_config() -> Path:
    for p in (Path.cwd() / "ayarlar.json", BASE_DIR / "ayarlar.json",
              BASE_DIR / "ayarlar.example.json"):
        if p.exists():
            return p
    raise FileNotFoundError(
        "ayarlar.json bulunamadı. ayarlar.example.json dosyasını ayarlar.json "
        "adıyla kopyalayıp kendi değerlerinizi girin."
    )


CONFIG_PATH = _find_config()
with open(CONFIG_PATH, "r", encoding="utf-8") as _f:
    _cfg = json.load(_f)


def _s(key, default=""):
    return str(_cfg.get(key, default) or default).strip()


def _b(key, default=False):
    return bool(_cfg.get(key, default))


def _i(key, default=0):
    return int(_cfg.get(key, default))


# Gizli bilgiler: önce ortam değişkeni, sonra ayarlar.json
PORTAL_URL    = os.environ.get("CPS_PORTAL_URL")    or _s("portal_url")
KULLANICI_ADI = os.environ.get("CPS_KULLANICI_ADI") or _s("kullanici_adi")
SIFRE         = os.environ.get("CPS_SIFRE")         or _s("sifre")

# Doğru sekmeyi bulmak için URL'deki alan adının ilk parçası (ör. "portal")
PORTAL_HOST_KEYWORD = (urlparse(PORTAL_URL).hostname or "").split(".")[0].lower() if PORTAL_URL else ""

# Giriş sayfasında kullanıcı tipini seçen butonun metni (yoksa boş bırakın)
LOGIN_ENTRY_TEXT  = _s("login_entry_text")
# Düzenleme modundaki kaydet butonunun CSS sınıfında geçen parça
SAVE_BUTTON_CLASS = _s("save_button_class", "button__mini-fab")

DRIVER_PATH                = _s("driver_path")
TEST_OTOMASYON_SIPARIS_NO  = _s("test_otomasyon_siparis_no") or None

# Supplier Portal sol menüdeki sıra numarası (kullanıcıya göre değişebilir)
SUPPLIER_PORTAL_MENU_INDEX = _i("supplier_portal_menu_index", 2)

# Açılışta sipariş listesine Buyer Grup filtresi uygulansın mı, hangi grup?
ENABLE_BUYER_GRUP_FILTRESI = _b("enable_buyer_grup_filtresi", False)
BUYER_GRUP_FILTRESI        = _s("buyer_grup_filtresi", "Çorap")

ENABLE_AUTO_PLAN_INSERT      = _b("enable_auto_plan_insert")
ENABLE_OVERWRITE_WRONG_PL    = _b("enable_overwrite_wrong_pl")
ENABLE_AUTO_PO_FLOW          = _b("enable_auto_po_flow")
ENABLE_SOON_TO_ACTUAL_WRITE  = _b("enable_soon_to_actual_write")
AUTO_FALLBACK_TO_FIRST_NEW_ORDER = _b("auto_fallback_to_first_new_order", True)

AUTO_PLAN_DAYS_AHEAD       = _i("auto_plan_days_ahead", 14)
MAX_ORDERS                 = _cfg.get("max_orders", MAX_ORDERS)
ACTUALIZE_MODE             = _s("actualize_mode", "strict").lower()
ACTUALIZE_MAX_PAST_DAYS    = _i("actualize_max_past_days", 0)   # 0 = sınırsız
ACTUALIZE_MAX_FUTURE_DAYS  = _i("actualize_max_future_days", SOON_DAYS)
SUSPECT_ACTUAL_MAX_AGE_DAYS = _i("suspect_actual_max_age_days", 30)

DEBUG_SCREENSHOT_DIR       = BASE_DIR / _s("debug_screenshot_dir", "debug_shots")
AUTOMATION_SELECTORS       = _cfg.get("automation_selectors", {})
STEP_OFFSETS_FROM_LOADING  = _cfg.get("step_offsets_from_loading", {})
YUKLEME_TARIHI_STEP_LABEL  = _s("yukleme_tarihi_step_label", "CPS Yükleme Tarihi")

DEBUG_PRINT_RECORDS        = False
DEBUG_PRINT_TERMINAL_RAPOR = True


def get_selector_list(key: str, defaults: list) -> list:
    """automation_selectors'dan liste okur, yoksa defaults döner."""
    vals = AUTOMATION_SELECTORS.get(key)
    if isinstance(vals, list) and vals:
        return vals
    return defaults


def normalize_step_selector_config(step_key: str) -> dict:
    """ayarlar.json'dan step'e özel selector setini normalize eder."""
    step_obj = AUTOMATION_SELECTORS.get(step_key, {})
    if isinstance(step_obj, dict):
        return {
            "container_xpaths":     step_obj.get("container_xpaths", []),
            "status_select_xpaths": step_obj.get("status_select_xpaths", []),
            "onaylandi_xpaths":     step_obj.get("onaylandi_xpaths", []),
            "actual_input_xpaths":  step_obj.get("actual_input_xpaths", []),
            "save_xpaths":          step_obj.get("save_xpaths", []),
        }
    return {
        "container_xpaths":     get_selector_list(f"{step_key}_container_xpaths", []),
        "status_select_xpaths": get_selector_list(f"{step_key}_status_select_xpaths", []),
        "onaylandi_xpaths":     get_selector_list(f"{step_key}_onaylandi_xpaths", []),
        "actual_input_xpaths":  get_selector_list(f"{step_key}_actual_input_xpaths", []),
        "save_xpaths":          get_selector_list(f"{step_key}_save_xpaths", []),
    }
