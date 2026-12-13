# cps_bot.py — Tüm Selenium işlemleri tek sınıfta.
# Tarayıcı başlatma, navigasyon, tıklama ve form doldurma buradadır.

import re
import time
import logging
from pathlib import Path
from datetime import datetime, date, timedelta

from selenium import webdriver
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.common.action_chains import ActionChains
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from selenium.common.exceptions import (
    TimeoutException, InvalidSessionIdException, WebDriverException,
)

from config import (
    LIST_WAIT, DETAIL_WAIT, MENU_WAIT,
    LIST_TAB_BUTTON_XPATH, DETAIL_TAB_CLOSE_XPATH,
    CPS_YONETIM_XPATH, CPS_LIST_XPATH,
    FALLBACK_YONETIM_XPATHS, FALLBACK_LISTE_XPATHS,
    DEBUG_SCREENSHOT_DIR,
    STEP_CLASS_KEYWORDS, STEP_KEY_TO_LABEL, LABEL_TO_STEP_KEY,
    AKSIYON_ADIMLARI,
    ACTUALIZE_MODE,
    normalize_step_selector_config,
    DRIVER_PATH, KULLANICI_ADI, SIFRE,
    SUPPLIER_PORTAL_MENU_INDEX,
    PORTAL_URL, PORTAL_HOST_KEYWORD, LOGIN_ENTRY_TEXT,
    SAVE_BUTTON_CLASS, BUYER_GRUP_FILTRESI,
    STEP_OFFSETS_FROM_LOADING,
    YUKLEME_TARIHI_STEP_LABEL, ENABLE_OVERWRITE_WRONG_PL,
)
from cps_scraper import (
    parse_dt, get_real_tracking_table,
    identify_step_from_cell,
    choose_actualize_target_date,
)

logger = logging.getLogger("cps.bot")

# Düzenleme modundaki kaydet butonu (sınıf adı ayarlardan gelir)
SAVE_BTN_XPATH = f"//button[contains(@class,'{SAVE_BUTTON_CLASS}')]"

ROW_CSS  = "mat-row, tr.mat-row, .mat-mdc-row, .cdk-row, tr[class*='mat-row'], tr[class*='mdc-row']"
CELL_CSS = "mat-cell, mat-mdc-cell, cdk-cell, td"


class CPSBot:
    """
    Tüm tarayıcı işlemlerini kapsülleyen sınıf.
    - driver, iframe indeksleri ve selector cache instance'a aittir.
    - Her public metot kendi bağlamını (context) başta doğrular.
    """

    # ── Başlatma ──────────────────────────────────────────────────────────────

    def __init__(self, headless: bool = True):
        self._headless         = headless
        self._cps_iframe_idx   = None
        self._track_iframe_idx = None
        self._selector_cache   = {}
        self.driver            = self._build_driver()

    def _build_driver(self) -> webdriver.Chrome:
        opts = webdriver.ChromeOptions()
        opts.add_argument("--start-maximized")
        opts.add_argument("--disable-blink-features=AutomationControlled")
        opts.add_experimental_option("excludeSwitches", ["enable-automation"])
        opts.add_argument("--disable-notifications")
        opts.add_argument("--window-size=1920,1080")
        opts.add_experimental_option("prefs", {"profile.managed_default_content_settings.images": 2})
        opts.page_load_strategy = "eager"
        if self._headless:
            opts.add_argument("--headless=new")
            opts.add_argument("--disable-gpu")

        if DRIVER_PATH and Path(DRIVER_PATH).exists():
            return webdriver.Chrome(service=Service(DRIVER_PATH), options=opts)

        # webdriver-manager ile otomatik ChromeDriver indir
        try:
            from webdriver_manager.chrome import ChromeDriverManager
            return webdriver.Chrome(service=Service(ChromeDriverManager().install()), options=opts)
        except Exception as e:
            logger.debug("webdriver-manager başarısız: %s", e)

        # Son çare: Selenium Manager
        return webdriver.Chrome(options=opts)

    def quit(self):
        try:
            if self.is_alive():
                self.driver.quit()
        except Exception as e:
            logger.debug("quit hatası: %s", e)

    # ── Temel yardımcılar ─────────────────────────────────────────────────────

    def is_alive(self) -> bool:
        try:
            _ = self.driver.window_handles
            _ = self.driver.current_url
            return True
        except (InvalidSessionIdException, WebDriverException):
            return False

    def _ensure_portal_tab(self):
        if not self.is_alive():
            raise InvalidSessionIdException("Browser session aktif değil")
        handles = self.driver.window_handles
        if PORTAL_HOST_KEYWORD:
            for h in handles:
                self.driver.switch_to.window(h)
                if PORTAL_HOST_KEYWORD in (self.driver.current_url or "").lower():
                    return
        if handles:
            self.driver.switch_to.window(handles[0])

    def robust_click(self, el, tries: int = 3) -> bool:
        last = None
        for _ in range(tries):
            try:
                self.driver.execute_script("arguments[0].scrollIntoView({block:'center'});", el)
                ActionChains(self.driver).move_to_element(el).pause(0.1).click(el).perform()
                return True
            except Exception as e:
                last = e
                try:
                    self.driver.execute_script("arguments[0].click();", el)
                    return True
                except Exception as e2:
                    last = e2
                    time.sleep(0.3)
        logger.debug("robust_click başarısız: %s", last)
        raise last

    def set_input_value(self, inp, value: str):
        self.driver.execute_script("arguments[0].scrollIntoView({block:'center'});", inp)
        inp.clear()
        inp.send_keys(Keys.CONTROL, "a")
        inp.send_keys(Keys.BACKSPACE)
        inp.send_keys(value)
        self.driver.execute_script("arguments[0].dispatchEvent(new Event('input', {bubbles:true}));", inp)
        self.driver.execute_script("arguments[0].dispatchEvent(new Event('change', {bubbles:true}));", inp)

    def debug_screenshot(self, tag: str) -> str:
        try:
            DEBUG_SCREENSHOT_DIR.mkdir(parents=True, exist_ok=True)
            ts        = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
            clean_tag = re.sub(r"[^a-zA-Z0-9_-]+", "_", tag)[:80]
            path      = DEBUG_SCREENSHOT_DIR / f"{ts}_{clean_tag}.png"
            self.driver.save_screenshot(str(path))
            return str(path)
        except Exception as e:
            logger.debug("screenshot hatası: %s", e)
            return ""

    def _wait_dom_stable(self, timeout: float = 2.0):
        """document.readyState == 'complete' olana kadar bekle."""
        try:
            WebDriverWait(self.driver, timeout).until(
                lambda d: d.execute_script("return document.readyState") == "complete"
            )
        except TimeoutException:
            pass

    # ── Self-healing element bulma ────────────────────────────────────────────

    def find_element_resilient(self, context, action_name: str, strategies: list, timeout: float = 5):
        """
        Aynı elementi bulmak için birden fazla stratejiyi sırayla dener.
        Çalışan strateji hatırlanır ve bir sonraki çağrıda ilk sırada denenir.
        """
        cached  = self._selector_cache.get(action_name)
        ordered = list(strategies)
        if cached:
            idx = next((i for i, s in enumerate(ordered)
                        if s.get("value") == cached or s.get("text") == cached), None)
            if idx is not None and idx > 0:
                ordered.insert(0, ordered.pop(idx))

        for strat in ordered:
            try:
                if strat.get("by") == "semantic":
                    el = self._semantic_find(context, strat, timeout)
                else:
                    el = WebDriverWait(context, timeout).until(
                        EC.presence_of_element_located((strat["by"], strat["value"]))
                    )
                cache_val = strat.get("value") or strat.get("text")
                # Angular'ın her render'da değiştirdiği id'leri önbelleğe alma
                if cache_val and not re.search(
                    r"@id=['\"]mat-(?:select|option|tab|chip|radio|checkbox|slide|toggle)-\d+", cache_val
                ):
                    self._selector_cache[action_name] = cache_val
                return el
            except Exception:
                continue

        logger.warning("[UI-FAIL] %s — tüm stratejiler denendi", action_name)
        self.debug_screenshot(f"resilient_fail_{action_name}")
        return None

    def _semantic_find(self, context, strat: dict, timeout: float = 5):
        text  = strat.get("text", "")
        tag   = strat.get("tag", "*")
        attrs = strat.get("attrs", {})
        conds = []
        if text:
            conds.append(f"contains(normalize-space(.), '{text.replace(chr(39), chr(92)+chr(39))}')")
        for attr_name, attr_val in attrs.items():
            conds.append(f"contains(@{attr_name}, '{str(attr_val).replace(chr(39), chr(92)+chr(39))}')")
        xpath = f"//{tag}[{' and '.join(conds)}]" if conds else f"//{tag}"
        end   = time.time() + timeout
        while time.time() < end:
            els = context.find_elements(By.XPATH, xpath)
            if els:
                for el in els:
                    try:
                        if el.is_displayed():
                            return el
                    except Exception:
                        continue
                return els[0]
            time.sleep(0.3)
        raise TimeoutException(f"Semantic find failed: {xpath}")

    def find_row_by_component_and_step(self, komponent: str, step_key: str):
        """
        Tracking tablosunda belirtilen komponent + step sütununa ait hücreyi döndürür.
        Tüm satır değil, sadece ilgili hücre — böylece içindeki input'lar o adıma ait olur.
        """
        _label = STEP_KEY_TO_LABEL.get(step_key, step_key)
        kw = STEP_CLASS_KEYWORDS.get(_label, "")
        try:
            table = get_real_tracking_table(self.driver)
            if not table:
                return None
            for row in table.find_elements(By.CSS_SELECTOR, ROW_CSS):
                try:
                    cells = row.find_elements(By.CSS_SELECTOR, CELL_CSS)
                    comp_text = ""
                    for c in cells:
                        if "cdk-column-component" in (c.get_attribute("class") or "").lower():
                            comp_text = (c.text or c.get_attribute("innerText") or "").strip().split("\n")[0].strip()
                            break
                    if komponent not in comp_text:
                        continue
                    if not kw:
                        return row
                    for c in cells:
                        cls      = (c.get_attribute("class") or "").lower()
                        data_col = (c.get_attribute("data-column") or "").lower()
                        if kw.lower() in f"{cls} {data_col}":
                            return c
                        if identify_step_from_cell(c) == _label:
                            return c
                except Exception:
                    continue
        except Exception as e:
            logger.debug("find_row_by_component_and_step hatası: %s", e)
        return None

    def find_step_container_by_label(self, step_label: str, timeout: float = 6, komponent: str = ""):
        safe = (step_label or "").replace('"', "")
        safe_comp = (komponent or "").replace('"', "'")
        xp_templates = []
        if safe_comp:
            xp_templates += [
                f"//mat-row[./mat-cell[contains(normalize-space(.),'{safe_comp}')]][.//*[contains(normalize-space(.), '{safe}')]]",
                f"//tr[./td[contains(normalize-space(.),'{safe_comp}')]][.//*[contains(normalize-space(.), '{safe}')]]",
                f"//*[contains(@class,'row') and .//*[contains(normalize-space(.),'{safe_comp}')] and .//*[contains(normalize-space(.), '{safe}')]]",
            ]
        xp_templates += [
            f"//mat-row[.//*[contains(normalize-space(.), '{safe}')]][1]",
            f"//tr[.//*[contains(normalize-space(.), '{safe}')]][1]",
            f"//*[contains(@class,'component') and .//*[contains(normalize-space(.), '{safe}')]][1]",
            f"//*[contains(@class,'row') and .//*[contains(normalize-space(.), '{safe}')]][1]",
        ]
        for xp in xp_templates:
            try:
                el = WebDriverWait(self.driver, timeout).until(
                    EC.presence_of_element_located((By.XPATH, xp))
                )
                self.driver.execute_script("arguments[0].scrollIntoView({block:'center'});", el)
                return el
            except Exception as e:
                logger.debug("find_step_container_by_label miss: %s", e)
        return None

    # ── Navigasyon ────────────────────────────────────────────────────────────

    def login(self):
        if not PORTAL_URL:
            raise RuntimeError("portal_url tanımlı değil (ayarlar.json veya CPS_PORTAL_URL).")
        if not KULLANICI_ADI or not SIFRE:
            raise RuntimeError("Kullanıcı adı / şifre tanımlı değil (CPS_KULLANICI_ADI, CPS_SIFRE).")

        self.driver.get(PORTAL_URL)

        if LOGIN_ENTRY_TEXT:
            WebDriverWait(self.driver, 30).until(
                EC.element_to_be_clickable((By.XPATH, f"//span[contains(text(),'{LOGIN_ENTRY_TEXT}')]"))
            ).click()

        user_inp = WebDriverWait(self.driver, 30).until(
            EC.visibility_of_element_located((By.XPATH, "//input[@placeholder='Kullanıcı Adı']"))
        )
        user_inp.clear()
        user_inp.send_keys(KULLANICI_ADI)

        pass_inp = WebDriverWait(self.driver, 30).until(
            EC.visibility_of_element_located((By.XPATH, "//input[@placeholder='Şifre']"))
        )
        pass_inp.clear()
        pass_inp.send_keys(SIFRE)

        login_btn = WebDriverWait(self.driver, 30).until(
            EC.element_to_be_clickable((By.ID, "loginBtn"))
        )
        self.driver.execute_script("arguments[0].click();", login_btn)

        # Uygulama menüsünü açan ikon
        apps_icon_xpath = (
            "/html/body/app-root/section/app-main/mat-drawer-container/mat-drawer-content"
            "/section/div[1]/div[1]/div[1]/img"
        )
        WebDriverWait(self.driver, 60).until(
            EC.presence_of_element_located((By.XPATH, apps_icon_xpath))
        )
        print("✅ Giriş BAŞARILI")
        logger.info("Giriş başarılı")

        WebDriverWait(self.driver, 30).until(
            EC.element_to_be_clickable((By.XPATH, apps_icon_xpath))
        ).click()

        _sp_xpath = (
            "/html/body/app-root/section/app-main/mat-drawer-container/mat-drawer-content"
            f"/section/div[1]/div[1]/div[2]/ul/li[{SUPPLIER_PORTAL_MENU_INDEX}]/button/span[2]"
        )
        WebDriverWait(self.driver, 30).until(
            EC.element_to_be_clickable((By.XPATH, _sp_xpath))
        ).click()

        # Tedarikçi modülünün yüklenmesini bekle (spinner/lazy route)
        WebDriverWait(self.driver, 10).until(
            lambda d: (PORTAL_HOST_KEYWORD and PORTAL_HOST_KEYWORD in (d.current_url or "").lower())
            or d.find_elements(By.CSS_SELECTOR, "sp-cps-orders")
            or d.find_elements(By.TAG_NAME, "sp-root")
        )

    def switch_to_cps_list_context(self) -> bool:
        """Sipariş listesi ana sayfada veya bir iframe içinde olabilir; doğru çerçeveyi bulur."""
        self._ensure_portal_tab()
        self.driver.switch_to.default_content()
        wl = WebDriverWait(self.driver, 30)

        if self.driver.find_elements(By.CSS_SELECTOR, "sp-cps-orders"):
            wl.until(EC.presence_of_element_located((By.CSS_SELECTOR, "sp-cps-orders mat-row")))
            return True

        frames = self.driver.find_elements(By.TAG_NAME, "iframe")
        if not frames:
            return False

        candidates = []
        if self._cps_iframe_idx is not None and self._cps_iframe_idx < len(frames):
            candidates.append(self._cps_iframe_idx)
        candidates.extend(i for i in range(len(frames)) if i not in candidates)

        for idx in candidates:
            try:
                self.driver.switch_to.default_content()
                WebDriverWait(self.driver, 8).until(
                    EC.frame_to_be_available_and_switch_to_it(frames[idx])
                )
                if self.driver.find_elements(By.CSS_SELECTOR, "sp-cps-orders"):
                    self._cps_iframe_idx = idx
                    wl.until(EC.presence_of_element_located((By.CSS_SELECTOR, "sp-cps-orders mat-row")))
                    return True
            except Exception as e:
                logger.debug("cps list iframe %d miss: %s", idx, e)
        return False

    def cps_listesine_git_menu(self):
        last_err = None
        for _ in range(3):
            try:
                self.driver.switch_to.default_content()
                btn1 = WebDriverWait(self.driver, MENU_WAIT).until(
                    EC.element_to_be_clickable((By.XPATH, CPS_YONETIM_XPATH))
                )
                self.driver.execute_script("arguments[0].click();", btn1)

                WebDriverWait(self.driver, MENU_WAIT).until(
                    EC.element_to_be_clickable((By.XPATH, CPS_LIST_XPATH))
                ).click()

                if self.switch_to_cps_list_context():
                    WebDriverWait(self.driver, LIST_WAIT).until(
                        EC.presence_of_element_located((By.CSS_SELECTOR, "sp-cps-orders mat-row"))
                    )
                    return
            except Exception as e:
                last_err = e
                logger.debug("cps_listesine_git_menu birinci deneme: %s", e)

            # Metin bazlı fallback
            try:
                self.driver.switch_to.default_content()
                for xp in FALLBACK_YONETIM_XPATHS:
                    els = self.driver.find_elements(By.XPATH, xp)
                    if els:
                        self.driver.execute_script("arguments[0].click();", els[0])
                        break
                else:
                    logger.warning("Hiçbir Yönetim fallback XPath eleman bulamadı.")
                for xp in FALLBACK_LISTE_XPATHS:
                    els = self.driver.find_elements(By.XPATH, xp)
                    if els:
                        self.driver.execute_script("arguments[0].click();", els[0])
                        break
                else:
                    logger.warning("Hiçbir Liste fallback XPath eleman bulamadı.")
                if self.switch_to_cps_list_context():
                    WebDriverWait(self.driver, LIST_WAIT).until(
                        EC.presence_of_element_located((By.CSS_SELECTOR, "sp-cps-orders mat-row"))
                    )
                    return
            except Exception as e:
                last_err = e
                logger.debug("cps_listesine_git_menu fallback: %s", e)

        raise RuntimeError(f"CPS listesi açılamadı: {last_err}")

    def switch_to_tracking_context(self, timeout: float = DETAIL_WAIT) -> bool:
        end = time.time() + timeout
        self._ensure_portal_tab()

        while time.time() < end:
            self.driver.switch_to.default_content()
            if get_real_tracking_table(self.driver):
                return True

            frames = self.driver.find_elements(By.TAG_NAME, "iframe")
            if not frames:
                try:
                    WebDriverWait(self.driver, max(0.1, min(2.0, end - time.time()))).until(
                        lambda d: d.find_elements(By.TAG_NAME, "iframe") or get_real_tracking_table(d)
                    )
                except TimeoutException:
                    pass
                continue

            candidates = []
            if self._track_iframe_idx is not None and self._track_iframe_idx < len(frames):
                candidates.append(self._track_iframe_idx)
            candidates.extend(i for i in range(len(frames)) if i not in candidates)

            for idx in candidates:
                try:
                    self.driver.switch_to.default_content()
                    WebDriverWait(self.driver, 3).until(
                        EC.frame_to_be_available_and_switch_to_it(frames[idx])
                    )
                    if get_real_tracking_table(self.driver):
                        self._track_iframe_idx = idx
                        return True
                except Exception as e:
                    logger.debug("tracking iframe %d miss: %s", idx, e)

        self.debug_screenshot("tracking_context_not_found")
        try:
            self.driver.switch_to.default_content()
        except Exception:
            pass
        return False

    def listeye_don(self) -> bool:
        self._track_iframe_idx = None
        try:
            try:
                self.driver.switch_to.default_content()
                WebDriverWait(self.driver, 8).until(
                    EC.element_to_be_clickable((By.XPATH, DETAIL_TAB_CLOSE_XPATH))
                ).click()
            except Exception as e:
                logger.debug("tab kapatma: %s", e)

            self.driver.switch_to.default_content()
            WebDriverWait(self.driver, 8).until(
                EC.element_to_be_clickable((By.XPATH, LIST_TAB_BUTTON_XPATH))
            ).click()

            if self.switch_to_cps_list_context():
                return True

            self._cps_iframe_idx = None
            self.cps_listesine_git_menu()
            return self.switch_to_cps_list_context()
        except Exception as e:
            logger.error("listeye_don hatası: %s", e, exc_info=True)
            return False

    def uygula_siparis_filtresi(self):
        """
        Sipariş listesine Buyer Grup filtresi uygular (grup adı ayarlardan gelir).
        ayarlar.json'da "enable_buyer_grup_filtresi": true ise main.py tarafından çağrılır.
        """
        logger.info("Sipariş filtresi uygulanıyor (Buyer Grup → %s)...", BUYER_GRUP_FILTRESI)

        # 1. Sipariş Filtrele butonu
        WebDriverWait(self.driver, 15).until(
            EC.element_to_be_clickable((By.XPATH,
                "/html/body/sp-root/sp-home/div/div/sp-cps-orders/mat-drawer-container"
                "/mat-drawer-content/div/div[3]/button[2]/span/i"
            ))
        ).click()
        time.sleep(1.5)

        # 2. Buyer Grup dropdown'ı
        WebDriverWait(self.driver, 10).until(
            EC.element_to_be_clickable((By.XPATH, '//*[@id="mat-select-3"]/div/div[1]/span'))
        ).click()
        time.sleep(1.5)

        # 3. Görünen seçenekler arasından grubu JS ile bul ve tıkla
        sonuc = self.driver.execute_script("""
            var hedef = (arguments[0] || '').toLocaleLowerCase('tr');
            var opts = document.querySelectorAll('mat-option');
            for (var opt of opts) {
                var txt = (opt.innerText || opt.textContent || '').trim();
                if (txt.toLocaleLowerCase('tr') === hedef) {
                    opt.click();
                    return 'found:' + txt;
                }
            }
            return 'not_found';
        """, BUYER_GRUP_FILTRESI)
        logger.debug("Buyer grup JS click sonucu: %s", sonuc)
        if sonuc == "not_found":
            raise RuntimeError(f"'{BUYER_GRUP_FILTRESI}' seçeneği listede bulunamadı.")

        # 4. Dropdown overlay'ini kapat (boş alana tıkla)
        time.sleep(0.5)
        try:
            overlay = self.driver.find_elements(By.XPATH, '/html/body/div[3]/div[3]')
            if overlay:
                self.driver.execute_script("arguments[0].click();", overlay[0])
        except Exception:
            pass
        time.sleep(0.5)

        # 5. Uygula — önce ID bazlı, olmazsa metin bazlı
        try:
            uygula = WebDriverWait(self.driver, 8).until(
                EC.element_to_be_clickable((By.XPATH,
                    '//*[@id="mat-dialog-0"]/cps-orders-filter/div/div[3]/button[2]/span'))
            )
        except Exception:
            uygula = WebDriverWait(self.driver, 8).until(
                EC.element_to_be_clickable((By.XPATH,
                    '//button[contains(@class,"mat-primary")]//span[contains(text(),"Uygula")]'))
            )
        self.driver.execute_script("arguments[0].click();", uygula)

        WebDriverWait(self.driver, LIST_WAIT).until(
            EC.presence_of_element_located((By.CSS_SELECTOR, "sp-cps-orders mat-row"))
        )

        # 6. Filtre diyaloğunu kapat
        try:
            WebDriverWait(self.driver, 5).until(
                EC.element_to_be_clickable((By.XPATH,
                    '//*[@id="mat-dialog-0"]/cps-orders-filter/div/div[1]/button/span/i'))
            ).click()
        except Exception:
            pass

        logger.info("Sipariş filtresi uygulandı.")

    def sonraki_sayfa(self) -> bool:
        if not self.switch_to_cps_list_context():
            return False
        for sel in ["button.mat-mdc-paginator-navigation-next", "button.mat-paginator-navigation-next"]:
            btns = self.driver.find_elements(By.CSS_SELECTOR, sel)
            if not btns:
                continue
            btn = btns[0]
            cls = btn.get_attribute("class") or ""
            if (btn.get_attribute("disabled") is not None
                    or btn.get_attribute("aria-disabled") == "true"
                    or "disabled" in cls):
                return False
            self.robust_click(btn)
            WebDriverWait(self.driver, LIST_WAIT).until(
                EC.presence_of_element_located((By.CSS_SELECTOR, "sp-cps-orders mat-row"))
            )
            return True
        return False

    # ── Actualize (GE yazma) ──────────────────────────────────────────────────

    def actualize_all_steps(self, records: list, today, siparis_no: str = "", model_name: str = "") -> dict:
        """
        Her (komponent, step) çifti için bağımsız actualize dener.
        records: cps_scraper.read_tracking_records_for_order() çıktısı.
        """
        sonuc = {"success": [], "failed": [], "suspicious": [], "skipped": []}

        seen: set = set()
        deduped   = []
        for rec in records:
            k = (rec.get("Komponent", ""), rec.get("Step", ""))
            if k not in seen:
                seen.add(k)
                deduped.append(rec)

        # Aynı step_key içinde context switch maliyetinden kaçın.
        prev_step_key: str = ""
        ctx_ok: bool = False

        for rec in deduped:
            step_label = rec.get("Step", "")
            if step_label not in AKSIYON_ADIMLARI:
                continue

            komponent = rec.get("Komponent", "")
            pl_d      = parse_dt(rec.get("PL_raw", ""))
            ge_d      = parse_dt(rec.get("GE_raw", ""))
            target_date, reason = choose_actualize_target_date(pl_d, ge_d, today, mode=ACTUALIZE_MODE)
            step_key  = LABEL_TO_STEP_KEY.get(step_label)

            if target_date is None:
                logger.debug("atlandı: %s [%s] | %s", step_label, komponent, reason)
                sonuc["skipped"].append({"step": step_label, "komponent": komponent, "reason": reason})
                if "Şüpheli" in reason:
                    sonuc["suspicious"].append({"step": step_label, "komponent": komponent, "reason": reason})
                continue

            if not step_key:
                logger.warning("step_key yok: %s [%s]", step_label, komponent)
                sonuc["failed"].append({"step": step_label, "komponent": komponent, "reason": "step key yok"})
                continue

            if step_key != prev_step_key:
                self._selector_cache.clear()
                ctx_ok = self.switch_to_tracking_context(timeout=15)
                if not ctx_ok:
                    time.sleep(3.0)
                    ctx_ok = self.switch_to_tracking_context(timeout=15)
                prev_step_key = step_key
            elif not self.is_alive():
                ctx_ok = False

            if not ctx_ok:
                logger.warning("tracking context yok, atlanıyor: %s [%s]", step_label, komponent)
                sonuc["failed"].append({"step": step_label, "komponent": komponent, "reason": "tracking context yok"})
                prev_step_key = ""
                continue

            actual_txt = target_date.strftime("%d.%m.%Y")
            pl_txt = pl_d.strftime("%d.%m.%Y") if pl_d else None
            ok = self._write_actual(step_key, actual_txt, step_label=step_label,
                                    komponent=komponent, pl_date_txt=pl_txt)

            # İlk deneme başarısız → 3 sn bekle ve bir kez daha dene
            if ok is False:
                self._selector_cache.clear()
                prev_step_key = ""
                time.sleep(3.0)
                if self.switch_to_tracking_context(timeout=15):
                    ok = self._write_actual(step_key, actual_txt, step_label=step_label,
                                            komponent=komponent, pl_date_txt=pl_txt)

            if ok:
                print(f"    ✅ Actual yazıldı | {step_label} [{komponent}] -> {actual_txt}")
                sonuc["success"].append({
                    "siparis_no": siparis_no, "model": model_name,
                    "komponent": komponent, "step": step_label, "date": actual_txt,
                })
            else:
                print(f"    ❌ Actual yazılamadı | {step_label} [{komponent}] -> {actual_txt}")
                logger.warning("actualize başarısız: %s [%s] → %s", step_label, komponent, actual_txt)
                sonuc["failed"].append({
                    "siparis_no": siparis_no, "model": model_name,
                    "komponent": komponent, "step": step_label,
                    "date": actual_txt, "reason": "ui_write_failed",
                })
        return sonuc

    def _find_save_button(self, container, pfx: str, cfg: dict):
        """Kaydet butonu: önce sayfa genelinde, sonra hücre/satır içinde aranır."""
        page_save_strats = [
            {"by": By.XPATH, "value": f"({SAVE_BTN_XPATH})[1]", "label": "mini-fab-first"},
            {"by": By.XPATH, "value": SAVE_BTN_XPATH, "label": "mini-fab"},
            {"by": By.XPATH, "value": "//button[.//mat-icon[normalize-space(text())='check']]", "label": "page-check-icon"},
            {"by": By.XPATH, "value": "//button[.//mat-icon[normalize-space(text())='done']]", "label": "page-done-icon"},
            {"by": By.XPATH, "value": "//button[@aria-label='Save' or @aria-label='Kaydet' or @aria-label='Onayla']", "label": "page-aria-save"},
        ]
        save_btn = self.find_element_resilient(self.driver, f"{pfx}/save_page", page_save_strats, timeout=5)
        if save_btn is not None:
            return save_btn

        save_strats = [{"by": By.XPATH, "value": sv, "label": "cfg"} for sv in cfg.get("save_xpaths", [])]
        save_strats += [
            {"by": By.XPATH, "value": f".{SAVE_BTN_XPATH}", "label": "mini-fab"},
            {"by": By.XPATH, "value": ".//button[.//*[local-name()='mat-icon' and normalize-space(text())='save']]", "label": "mat-icon-save"},
            {"by": By.XPATH, "value": ".//button[@aria-label='Save' or @aria-label='Kaydet']", "label": "aria-save"},
        ]
        save_btn = self.find_element_resilient(container, f"{pfx}/save_cont", save_strats, timeout=2)
        if save_btn is None:
            try:
                parent_row = container.find_element(
                    By.XPATH, "ancestor::mat-row[1] | ancestor::tr[1] | ancestor::*[contains(@class,'cdk-row')][1]")
                save_btn = self.find_element_resilient(parent_row, f"{pfx}/save_row", save_strats, timeout=2)
            except Exception as e:
                logger.debug("parent row save: %s", e)
        return save_btn

    def _write_actual(self, step_key: str, actual_date_txt: str,
                      step_label: str = None, komponent: str = None,
                      pl_date_txt: str = None) -> bool:
        """
        Belirtilen step için durum seçimi + actual (GE) tarih girişi + kayıt.

        Sıralama önemli: portal bir GE alanının en fazla 2 kez değiştirilmesine izin veriyor.
          1. "Onaylandı" seçilir → portal GE'ye bugünü yazar  (1. değişiklik)
          2. Doğru tarih GE'ye yazılır                         (2. değişiklik)
          3. Kaydet
        Bu, elle yapılan akışla aynıdır ve limiti aşmaz.
        """
        if not actual_date_txt:
            return False

        _safe_k = re.sub(r"[^a-zA-Z0-9_]", "_", komponent or "")
        _pfx    = f"{step_key}/{_safe_k}" if _safe_k else step_key

        for ck in [f"{_pfx}/container", f"{_pfx}/status", f"{_pfx}/container_reacquire"]:
            self._selector_cache.pop(ck, None)

        cfg        = normalize_step_selector_config(step_key)
        step_label = step_label or STEP_KEY_TO_LABEL.get(step_key, step_key)

        if not self.switch_to_tracking_context(timeout=15):
            logger.warning("write_actual: tracking context yok — %s [%s]", step_key, komponent)
            return False

        safe_label = (step_label or "").replace('"', "'")
        safe_comp  = (komponent or "").replace('"', "'")

        # ── Container stratejileri (komponent bazlı → genel) ──────────────────
        container_strats = [{"by": By.XPATH, "value": cx, "label": "cfg"} for cx in cfg["container_xpaths"]]
        if komponent and step_label:
            kw = STEP_CLASS_KEYWORDS.get(step_label, "")
            if kw:
                for tmpl in [
                    f".//mat-row[./mat-cell[contains(@class,'cdk-column-component')][contains(normalize-space(.),'{safe_comp}')]][./mat-cell[contains(@class,'{kw}')][.//mat-select]]",
                    f".//*[contains(@class,'mdc-row') or contains(@class,'cdk-row')][.//*[contains(@class,'cdk-column-component')][contains(normalize-space(.),'{safe_comp}')]][.//*[contains(@class,'{kw}')][.//mat-select]]",
                    f".//tr[./td[contains(@class,'cdk-column-component')][contains(normalize-space(.),'{safe_comp}')]][./td[contains(@class,'{kw}')][.//mat-select]]",
                    f".//mat-row[./mat-cell[contains(@class,'cdk-column-component')][contains(normalize-space(.),'{safe_comp}')]][./mat-cell[contains(@class,'{kw}')]]",
                ]:
                    container_strats.append({"by": By.XPATH, "value": tmpl, "label": "comp+kw"})
            for tmpl in [
                f".//tr[./td[contains(normalize-space(.), '{safe_comp}')]][./td[contains(normalize-space(.), \"{safe_label}\")]]",
                f".//mat-row[./mat-cell[contains(normalize-space(.), '{safe_comp}')]][./mat-cell[contains(normalize-space(.), \"{safe_label}\")]]",
            ]:
                container_strats.append({"by": By.XPATH, "value": tmpl, "label": "comp+label"})
        for tmpl in [
            f".//mat-cell[contains(normalize-space(.), \"{safe_label}\")]/ancestor::mat-row[1][.//mat-select]",
            f".//*[contains(@class,'mdc-row') or contains(@class,'cdk-row')][.//*[contains(normalize-space(.), \"{safe_label}\")]][.//mat-select][1]",
            f".//td[contains(normalize-space(.), \"{safe_label}\")]/ancestor::tr[1][.//mat-select]",
            f".//mat-cell[contains(normalize-space(.), \"{safe_label}\")]/ancestor::mat-row[1]",
        ]:
            container_strats.append({"by": By.XPATH, "value": tmpl, "label": "general"})

        # Önce Python döngüsüyle kesin bul (scraper mantığıyla), sonra XPath stratejileri
        container = self.find_row_by_component_and_step(komponent, step_key) if komponent else None
        if container is None:
            container = self.find_element_resilient(self.driver, f"{_pfx}/container", container_strats, timeout=8)
        if container is None:
            container = self.find_step_container_by_label(step_label, timeout=4, komponent=komponent)
        if container is None:
            logger.warning("container bulunamadı: %s [%s]", step_key, komponent)
            return False

        def _has_select(el):
            try:
                return bool(el.find_elements(By.XPATH, ".//mat-select"))
            except Exception:
                return False

        # Hücre düzenleme moduna girmediyse tıkla veya üst elemana çık
        if not _has_select(container):
            try:
                self.robust_click(container)
            except Exception as e:
                logger.debug("click-to-reveal: %s", e)
            if not _has_select(container):
                for _ in range(2):
                    try:
                        container = container.find_element(By.XPATH, "..")
                        if _has_select(container):
                            break
                    except Exception:
                        break

        if not _has_select(container):
            try:
                xp = f"//*[.//*[normalize-space(.)=\"{safe_label}\"] and .//mat-select]"
                wraps = self.driver.find_elements(By.XPATH, xp)
                if wraps:
                    container = min(wraps, key=lambda w: len(w.get_attribute("innerHTML") or ""))
            except Exception as e:
                logger.debug("wrapper search: %s", e)

        if not _has_select(container):
            logger.warning("mat-select bulunamadı: %s [%s]", step_key, komponent)
            self.debug_screenshot(f"no_select_{step_key}")
            return False

        # mat-select-N id'leri her render'da değiştiği için id bazlı seçici kullanılmıyor.
        status_strats  = [{"by": By.XPATH, "value": sx, "label": "cfg"} for sx in cfg["status_select_xpaths"]]
        status_strats += [{"by": By.XPATH, "value": ".//mat-select", "label": "mat-select-direct"}]

        _OVERLAY = (
            "div.cdk-overlay-container mat-option, "
            "div.cdk-overlay-container .mat-mdc-option, "
            "div.cdk-overlay-pane mat-option, "
            "div.cdk-overlay-pane .mat-mdc-option"
        )

        def _open_overlay(wait: float) -> bool:
            for ctx in ["current", "default"]:
                if ctx == "default":
                    self.driver.switch_to.default_content()
                try:
                    WebDriverWait(self.driver, wait).until(
                        EC.visibility_of_element_located((By.CSS_SELECTOR, _OVERLAY))
                    )
                    return True
                except TimeoutException:
                    pass
            return False

        actual_strats = [
            {"by": By.XPATH, "value": ".//input[contains(@id,'actualdateinput') or contains(@formcontrolname,'actual') or contains(@formcontrolname,'Actual')]", "label": "relative-actual"},
            # Hücrede PL (1.) ve GE (son) input var
            {"by": By.XPATH, "value": "(.//input[@type='text' or @matInput])[last()]", "label": "last-input"},
            {"by": By.XPATH, "value": "(.//input[@type='text' or @matInput])[2]", "label": "second-input"},
            {"by": By.XPATH, "value": ".//input[contains(@class,'mat-date') or @matDatepicker][last()]", "label": "mat-datepicker-last"},
        ]
        for ax in cfg.get("actual_input_xpaths", []):
            if ax and "actualdateinput" not in ax.lower():
                actual_strats.append({"by": By.XPATH, "value": ax, "label": "cfg-safe"})

        try:
            # ── 1. Durum: "Onaylandı" ─────────────────────────────────────────
            # Hücreye tıklamak dropdown'u zaten açmış olabilir; tekrar tıklamak kapatır.
            # Çerçeve değiştirmek edit modundan çıkarabildiği için anlık kontrol yapılır.
            try:
                overlay_ok = bool(self.driver.find_elements(By.CSS_SELECTOR, _OVERLAY))
            except Exception:
                overlay_ok = False

            if not overlay_ok:
                try:
                    _direct = container.find_elements(By.XPATH, ".//mat-select")
                except Exception:
                    _direct = []

                if not _direct:
                    _fresh_c = self.find_row_by_component_and_step(komponent, step_key) if komponent else None
                    if _fresh_c is not None:
                        container = _fresh_c
                    try:
                        _direct = container.find_elements(By.XPATH, ".//mat-select")
                    except Exception:
                        _direct = []
                    if not _direct:
                        try:
                            self.driver.execute_script("arguments[0].scrollIntoView({block:'center'});", container)
                            time.sleep(0.2)
                            self.driver.execute_script("arguments[0].click();", container)
                            time.sleep(0.5)
                            _direct = container.find_elements(By.XPATH, ".//mat-select")
                        except Exception as _ce:
                            logger.debug("click-to-reveal (status): %s", _ce)
                            _direct = []

                status_el = _direct[0] if _direct else None
                if status_el is None:
                    status_el = self.find_element_resilient(container, f"{_pfx}/status", status_strats, timeout=2)
                if status_el is None:
                    # Sayfa geneli fallback: adım sınıfı + komponent satırı
                    _kw = STEP_CLASS_KEYWORDS.get(step_label, "")
                    _page_xpaths = []
                    if _kw and safe_comp:
                        _page_xpaths.append(
                            f"//mat-row[.//*[contains(normalize-space(.),'{safe_comp}')]]"
                            f"//*[contains(@class,'{_kw}')]//mat-select")
                    if _kw:
                        _page_xpaths.append(f"//*[contains(@class,'{_kw}')]//mat-select")
                    for _pxp in _page_xpaths:
                        _els = self.driver.find_elements(By.XPATH, _pxp)
                        if _els:
                            status_el = _els[0]
                            break
                if status_el is None:
                    return False
                self.driver.execute_script("arguments[0].scrollIntoView({block:'center'});", status_el)
                time.sleep(0.4)
                try:
                    ActionChains(self.driver).move_to_element(status_el).click().perform()
                except Exception:
                    self.driver.execute_script("arguments[0].click();", status_el)
                overlay_ok = _open_overlay(4.0)

            if not overlay_ok:
                self._selector_cache.pop(f"{_pfx}/status", None)
                logger.warning("overlay açılmadı, retry: %s [%s]", step_key, komponent)
                self.switch_to_tracking_context(timeout=15)
                _rc = (self.find_row_by_component_and_step(komponent, step_key) if komponent else None) \
                    or self.find_step_container_by_label(step_label, timeout=4, komponent=komponent or "") \
                    or container
                for _retry_xp in [
                    ".//mat-select//div[contains(@class,'mat-select-trigger') or contains(@class,'mdc-select')]",
                    ".//mat-select",
                    ".//*[contains(@class,'mat-select-trigger')]",
                ]:
                    try:
                        els = _rc.find_elements(By.XPATH, _retry_xp)
                        if els:
                            self.driver.execute_script("arguments[0].scrollIntoView({block:'center'});", els[0])
                            time.sleep(0.2)
                            try:
                                ActionChains(self.driver).move_to_element(els[0]).click().perform()
                            except Exception:
                                self.driver.execute_script("arguments[0].click();", els[0])
                            if _open_overlay(3.0):
                                overlay_ok = True
                                break
                    except Exception as e:
                        logger.debug("overlay retry (%s): %s", _retry_xp, e)

            onay_xpaths = list(cfg["onaylandi_xpaths"]) + [
                "//div[contains(@class,'cdk-overlay-container')]//mat-option[contains(normalize-space(.),'Onaylandı')]",
                "//div[contains(@class,'cdk-overlay-container')]//*[contains(@class,'mat-mdc-option')][contains(normalize-space(.),'Onaylandı')]",
                "//div[contains(@class,'cdk-overlay-pane')]//mat-option[contains(normalize-space(.),'Onaylandı')]",
            ]
            onay_el = None
            for xp in onay_xpaths:
                try:
                    for el in self.driver.find_elements(By.XPATH, xp):
                        if el.is_displayed():
                            onay_el = el
                            break
                    if onay_el:
                        break
                except Exception as e:
                    logger.debug("onay xpath: %s", e)

            if onay_el is None:
                for opt in self.driver.find_elements(By.CSS_SELECTOR, _OVERLAY):
                    txt = (opt.get_attribute("textContent") or "").strip().lower()
                    if "onaylandi" in txt or "onaylandı" in txt:
                        onay_el = opt
                        break

            if onay_el is None:
                logger.warning("Onaylandı bulunamadı: %s [%s]", step_key, komponent)
                self.debug_screenshot(f"onaylandi_not_found_{step_key}")
                return False

            self.driver.execute_script("arguments[0].scrollIntoView({block:'center'});", onay_el)
            self.driver.execute_script("arguments[0].click();", onay_el)
            try:
                WebDriverWait(self.driver, 4).until_not(
                    EC.presence_of_element_located((By.CSS_SELECTOR, _OVERLAY))
                )
            except TimeoutException:
                pass

            # Overlay sonrası tracking context'e dön ve hücreyi yeniden bul
            self.switch_to_tracking_context(timeout=15)
            container = (self.find_row_by_component_and_step(komponent, step_key) if komponent else None) \
                or self.find_element_resilient(self.driver, f"{_pfx}/container_reacquire", container_strats, timeout=2) \
                or self.find_step_container_by_label(step_label, timeout=4, komponent=komponent)
            if container is None:
                logger.warning("container_reacquire başarısız: %s [%s]", step_key, komponent)
                return False

            # ── 2. PL koruma: "Onaylandı" seçilince portal PL'yi de değiştirebiliyor ──
            if pl_date_txt:
                plan_strats = [
                    {"by": By.XPATH, "value": ".//input[contains(@id,'plandateinput') or contains(@formcontrolname,'plan') or contains(@formcontrolname,'Plan')]", "label": "relative-plan"},
                    {"by": By.XPATH, "value": "(.//input[@type='text' or @matInput])[1]", "label": "first-input"},
                ]
                plan_inp = self.find_element_resilient(container, f"{_pfx}/plan_input", plan_strats, timeout=2)
                if plan_inp:
                    try:
                        current_pl_raw = (plan_inp.get_attribute("value") or "").strip()
                        if parse_dt(current_pl_raw) != parse_dt(pl_date_txt):
                            logger.info("PL değişmiş (%s → %s), geri yazılıyor: %s [%s]",
                                        current_pl_raw, pl_date_txt, step_key, komponent)
                            self.set_input_value(plan_inp, pl_date_txt)
                            plan_inp.send_keys(Keys.TAB)
                            self._wait_dom_stable(1.0)
                    except Exception as e:
                        logger.debug("PL geri yazma hatası: %s", e)

            # ── 3. Doğru GE tarihini yaz (portalın yazdığı bugünün üzerine) ──
            actual_inp = self.find_element_resilient(container, f"{_pfx}/actual_input", actual_strats, timeout=3)
            if actual_inp is None:
                return False

            self.set_input_value(actual_inp, actual_date_txt)
            actual_inp.send_keys(Keys.TAB)
            self.driver.execute_script("arguments[0].dispatchEvent(new Event('blur', {bubbles:true}));", actual_inp)
            self._wait_dom_stable(2.0)

            try:
                written_raw = (actual_inp.get_attribute("value") or "").strip()
                if parse_dt(written_raw) != parse_dt(actual_date_txt):
                    logger.warning("Input tarihi eşleşmiyor (%s != %s), tekrar yazılıyor.", written_raw, actual_date_txt)
                    self.set_input_value(actual_inp, actual_date_txt)
                    actual_inp.send_keys(Keys.TAB)
                    self._wait_dom_stable(1.5)
            except Exception as e:
                logger.debug("Input doğrulama: %s", e)

            # ── 4. Kaydet ────────────────────────────────────────────────────
            save_btn = self._find_save_button(container, _pfx, cfg)
            if save_btn is None:
                logger.warning("Kaydet butonu bulunamadı: %s [%s]", step_key, komponent)
                self.debug_screenshot(f"save_btn_not_found_{step_key}")
                try:
                    actual_inp.send_keys(Keys.ESCAPE)
                except Exception:
                    pass
                return False

            # Gerçek tıklama Angular (click) binding'ini daha güvenilir tetikler
            try:
                self.driver.execute_script("arguments[0].scrollIntoView({block:'center'});", save_btn)
                time.sleep(0.3)
                ActionChains(self.driver).move_to_element(save_btn).click().perform()
            except Exception:
                self.driver.execute_script("arguments[0].click();", save_btn)

            # Kayıt başarılıysa düzenleme butonları kaybolur (en fazla ~10 sn)
            edit_exited = self._wait_edit_mode_exit(20)
            if not edit_exited:
                logger.warning("Edit mode çıkılmadı, kaydet retry: %s [%s]", step_key, komponent)
                try:
                    _retry = self.driver.find_elements(By.XPATH, f"({SAVE_BTN_XPATH})[1]")
                    if _retry:
                        ActionChains(self.driver).move_to_element(_retry[0]).click().perform()
                        time.sleep(5.0)
                        edit_exited = not self.driver.find_elements(By.XPATH, SAVE_BTN_XPATH)
                except Exception as _re:
                    logger.debug("Edit mode retry hatası: %s", _re)
            if not edit_exited:
                self.debug_screenshot(f"save_stuck_editmode_{step_key}")
                return False

            time.sleep(0.5)

            # ── 5. Bildirim (toast) kontrolü: ret mesajını yakala ────────────
            toast_txt = self._read_toast()
            if toast_txt:
                low = toast_txt.lower()
                if any(k in low for k in ["değiştirilemez", "cannot", "hata", "error",
                                          "izin", "permission", "denied", "reddedildi"]):
                    logger.warning("Save reddedildi: %s [%s] — '%s'", step_key, komponent, toast_txt)
                    print(f"    ⛔ Sunucu reddi: {toast_txt}")
                    self.debug_screenshot(f"save_rejected_{step_key}")
                    return False

            time.sleep(1.0)
            self._wait_dom_stable(1.5)

            # ── 6. Tabloyu yeniden okuyarak doğrula ──────────────────────────
            return self._verify_ge_written(komponent=komponent, step_label=step_label,
                                           expected_date=actual_date_txt)

        except Exception as e:
            logger.error("_write_actual hatası: %s [%s] — %s", step_key, komponent, e, exc_info=True)
            self.debug_screenshot(f"write_actual_exc_{step_key}")
            return False

    def _wait_edit_mode_exit(self, tries: int) -> bool:
        for _ in range(tries):
            time.sleep(0.5)
            try:
                fab_btns = self.driver.find_elements(By.XPATH, SAVE_BTN_XPATH)
                if not fab_btns:
                    return True
                _ = fab_btns[0].is_displayed()  # stale kontrolü
            except Exception:
                return True
        return False

    def _read_toast(self) -> str:
        css = (".mat-snack-bar-container, snack-bar-container, [class*='snack-bar'], "
               "[class*='toast'], [class*='notification'][class*='error'], [class*='alert']")
        txt = ""
        try:
            for t in self.driver.find_elements(By.CSS_SELECTOR, css):
                v = (t.get_attribute("textContent") or t.text or "").strip()
                if v:
                    txt = v
        except Exception as e:
            logger.debug("Toast kontrol hata: %s", e)
        return txt

    def _verify_ge_written(self, komponent: str, step_label: str, expected_date: str) -> bool:
        """
        Kayıt sonrası tabloyu yeniden tarar ve GE hücresinde BEKLENEN tarihin
        göründüğünü doğrular. Sunucu gecikmesine karşı 30 sn'ye kadar yoklar.
        """
        expected_d = parse_dt(expected_date)
        if not komponent or not step_label or expected_d is None:
            return False

        def _scan_table() -> str:
            if self.driver.find_elements(By.XPATH, SAVE_BTN_XPATH):
                return ""  # hâlâ düzenleme modunda, okunan değer güvenilmez
            try:
                self.switch_to_tracking_context(timeout=15)
                table = get_real_tracking_table(self.driver)
                if not table:
                    return ""
                for row in table.find_elements(By.CSS_SELECTOR, ROW_CSS):
                    if komponent not in (row.text or row.get_attribute("textContent") or ""):
                        continue
                    for c in row.find_elements(By.CSS_SELECTOR, CELL_CSS):
                        if identify_step_from_cell(c) != step_label:
                            continue
                        for ge_el in c.find_elements(By.CSS_SELECTOR, ".component__actual-date .data"):
                            raw = (ge_el.get_attribute("textContent") or ge_el.text or "")
                            for line in raw.splitlines():
                                if parse_dt(line):
                                    return line.strip()
            except Exception as e:
                logger.debug("_scan_table: %s", e)
            return ""

        seen = ""
        for attempt in range(7):  # hemen + 6 × 5 sn
            if attempt:
                time.sleep(5.0)
                self._wait_dom_stable(1.0)
            seen = _scan_table()
            if parse_dt(seen) == expected_d:
                print(f"    ✔ Doğrulama OK: GE = {seen}")
                return True

        logger.warning("Doğrulama BAŞARISIZ: beklenen=%s, okunan=%s | %s [%s]",
                       expected_date, seen or "boş", step_label, komponent)
        print(f"    ❌ Doğrulama BAŞARISIZ: beklenen {expected_date}, okunan {seen or 'boş'}")
        return False

    # ── PL (planlanan tarih) yazma ────────────────────────────────────────────

    def _write_plan(self, step_key: str, plan_date_txt: str,
                    step_label: str = None, komponent: str = None) -> bool:
        """Belirtilen step için yalnızca plan (PL) tarihini yazar; durum seçmez."""
        if not plan_date_txt:
            return False

        _safe_k = re.sub(r"[^a-zA-Z0-9_]", "_", komponent or "")
        _pfx    = f"pl_{step_key}/{_safe_k}" if _safe_k else f"pl_{step_key}"
        step_label = step_label or STEP_KEY_TO_LABEL.get(step_key, step_key)

        if not self.switch_to_tracking_context(timeout=15):
            return False

        container = (self.find_row_by_component_and_step(komponent, step_key) if komponent else None) \
            or self.find_step_container_by_label(step_label, timeout=4, komponent=komponent)
        if container is None:
            logger.warning("_write_plan container bulunamadı: %s [%s]", step_key, komponent)
            return False

        plan_strats = [
            {"by": By.XPATH, "value": ".//input[contains(@id,'plandateinput') or contains(@formcontrolname,'plan') or contains(@formcontrolname,'Plan')]", "label": "plan-id"},
            {"by": By.XPATH, "value": "(.//input[@type='text' or @matInput])[1]", "label": "first-input"},
        ]

        # Düzenleme modunu aç
        try:
            sel_els = container.find_elements(By.XPATH, ".//mat-select")
            if sel_els:
                self.driver.execute_script("arguments[0].scrollIntoView({block:'center'});", sel_els[0])
                time.sleep(0.2)
                self.driver.execute_script("arguments[0].click();", sel_els[0])
                time.sleep(0.5)
            else:
                self.robust_click(container)
                time.sleep(0.3)
        except Exception as e:
            logger.debug("_write_plan: edit mode açma hatası: %s", e)

        container = self.find_row_by_component_and_step(komponent, step_key) if komponent else container
        plan_inp = self.find_element_resilient(container, f"{_pfx}/plan_inp", plan_strats, timeout=3) if container else None
        if plan_inp is None:
            try:
                self.driver.find_element(By.TAG_NAME, "body").send_keys(Keys.ESCAPE)
                time.sleep(0.4)
            except Exception:
                pass
            container = self.find_row_by_component_and_step(komponent, step_key) if komponent else None
            if container:
                plan_inp = self.find_element_resilient(container, f"{_pfx}/plan_inp2", plan_strats, timeout=3)
        if plan_inp is None:
            logger.warning("_write_plan: plan input bulunamadı: %s [%s]", step_key, komponent)
            return False

        # Zaten doğruysa dokunma
        current = (plan_inp.get_attribute("value") or "").strip()
        if parse_dt(current) == parse_dt(plan_date_txt):
            try:
                self.driver.find_element(By.TAG_NAME, "body").send_keys(Keys.ESCAPE)
            except Exception:
                pass
            return True

        self.set_input_value(plan_inp, plan_date_txt)
        plan_inp.send_keys(Keys.TAB)
        self._wait_dom_stable(1.5)
        if parse_dt((plan_inp.get_attribute("value") or "").strip()) != parse_dt(plan_date_txt):
            self.set_input_value(plan_inp, plan_date_txt)
            plan_inp.send_keys(Keys.TAB)
            self._wait_dom_stable(1.0)

        save_btn = self._find_save_button(container, _pfx, {})
        if save_btn is None:
            logger.warning("_write_plan: save butonu bulunamadı: %s [%s]", step_key, komponent)
            try:
                self.driver.find_element(By.TAG_NAME, "body").send_keys(Keys.ESCAPE)
            except Exception:
                pass
            return False

        try:
            ActionChains(self.driver).move_to_element(save_btn).click(save_btn).perform()
        except Exception:
            self.driver.execute_script("arguments[0].click();", save_btn)

        if not self._wait_edit_mode_exit(20):
            logger.warning("_write_plan: kayıt sonrası düzenleme modu kapanmadı: %s [%s]", step_key, komponent)
            return False
        toast_txt = self._read_toast().lower()
        if any(k in toast_txt for k in ["değiştirilemez", "hata", "error", "reddedildi"]):
            logger.warning("_write_plan reddedildi: %s [%s] — %s", step_key, komponent, toast_txt)
            return False
        return True

    def fill_missing_plan_dates(self, records: list, today):
        """
        PL tarihi eksik (veya ayar açıksa yanlış) olan (komponent, step) çiftleri için
        PL'yi CPS Yükleme Tarihi'nden geriye sayarak hesaplar ve yazar.
        Yükleme tarihi tablodan okunamazsa hiçbir şey yazmaz (yanlış yıl riski).
        Dönüş: (güncellenmiş records, pl_results)
        """
        loading_date = None
        for rec in records:
            if rec.get("Step") == YUKLEME_TARIHI_STEP_LABEL:
                loading_date = parse_dt(rec.get("PL_raw", "")) or parse_dt(rec.get("GE_raw", ""))
                if loading_date:
                    break

        if loading_date is None:
            logger.warning("CPS Yükleme Tarihi okunamadı → PL yazımı atlandı (yanlış yıl riski).")
            return records, []

        target_records = []
        for rec in records:
            step_label = rec.get("Step", "")
            if step_label not in AKSIYON_ADIMLARI:
                continue
            step_key = LABEL_TO_STEP_KEY.get(step_label)
            if not step_key or step_key not in STEP_OFFSETS_FROM_LOADING:
                continue
            expected = beklenen_pl_tarihi(loading_date, step_key)
            pl_d = parse_dt(rec.get("PL_raw", ""))
            if not pl_d:
                target_records.append((rec, expected, False))
            elif ENABLE_OVERWRITE_WRONG_PL and pl_d != expected:
                target_records.append((rec, expected, True))

        if not target_records:
            return records, []

        logger.info("Plan insert: %d kayıt | Yükleme tarihi: %s",
                    len(target_records), loading_date.strftime("%d.%m.%Y"))

        prev_step_key = ""
        ctx_ok        = False
        updated_pls: dict = {}
        pl_results: list  = []

        for rec, pl_date, already_has_pl in target_records:
            step_label = rec.get("Step", "")
            komponent  = rec.get("Komponent", "")
            step_key   = LABEL_TO_STEP_KEY.get(step_label)

            if pl_date > loading_date:
                continue  # hiçbir adım yüklemeden sonra olamaz

            pl_txt = pl_date.strftime("%d.%m.%Y")
            if step_key != prev_step_key:
                ctx_ok = self.switch_to_tracking_context(timeout=15)
                prev_step_key = step_key
            if not ctx_ok:
                pl_results.append({"ok": False, "komponent": komponent, "step": step_label,
                                   "date": pl_txt, "reason": "context_yok"})
                continue

            ok = self._write_plan(step_key, pl_txt, step_label=step_label, komponent=komponent)
            if ok:
                tag = "Güncellendi" if already_has_pl else "Yazıldı"
                print(f"    ✅ Plan {tag} | {step_label} [{komponent}] -> {pl_txt}")
                updated_pls[(komponent, step_label)] = pl_txt
            else:
                print(f"    ❌ Plan yazılamadı | {step_label} [{komponent}]")
            pl_results.append({"ok": ok, "komponent": komponent, "step": step_label,
                               "date": pl_txt, "reason": "" if ok else "plan_yazilamadi"})

        # Aynı çalışmada actualize de yeni PL'leri görsün
        for rec in records:
            key = (rec.get("Komponent"), rec.get("Step"))
            if key in updated_pls:
                rec["PL_raw"] = updated_pls[key]

        return records, pl_results

    # ── Deneysel: yeni sipariş akışı (varsayılan kapalı) ─────────────────────

    def try_download_po(self) -> bool:
        strats = [
            {"by": By.XPATH, "value": '//*[@id="download1"]/div[1]', "label": "id"},
            {"by": "semantic", "text": "PO İndir", "tag": "button", "attrs": {}},
        ]
        el = self.find_element_resilient(self.driver, "po_download", strats, timeout=5)
        if el:
            self.robust_click(el)
            return True
        return False

    def try_assign_supplier(self) -> bool:
        adimlar = [
            ("supplier_assign_open", [{"by": "semantic", "text": "Ata", "tag": "button", "attrs": {}}]),
            ("renk_select",          [{"by": "semantic", "text": "Renk", "tag": "mat-select", "attrs": {}}]),
            ("renk_tumu",            [{"by": "semantic", "text": "Tümü", "tag": "mat-option", "attrs": {}}]),
            ("komponent_select",     [{"by": "semantic", "text": "Komponent", "tag": "mat-select", "attrs": {}}]),
            ("komponent_tumu",       [{"by": "semantic", "text": "Tümü", "tag": "mat-option", "attrs": {}}]),
            ("surec_select",         [{"by": "semantic", "text": "Süreç", "tag": "mat-select", "attrs": {}}]),
            ("alt_uretici_select",   [{"by": "semantic", "text": "Alt Üretici", "tag": "mat-select", "attrs": {}}]),
            ("supplier_assign_save", [{"by": "semantic", "text": "Kaydet", "tag": "button", "attrs": {}}]),
        ]
        any_ok = False
        for name, strats in adimlar:
            el = self.find_element_resilient(self.driver, f"supplier/{name}", strats, timeout=4)
            if el:
                self.robust_click(el)
                any_ok = True
                self._wait_dom_stable(2.0)
        return any_ok


def beklenen_pl_tarihi(loading_date: date, step_key: str) -> date:
    """Bir adımın PL tarihi = CPS Yükleme Tarihi − adımın gün offset'i."""
    return loading_date - timedelta(days=int(STEP_OFFSETS_FROM_LOADING[step_key]))
