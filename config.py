import os

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

PROJECT_DIR = os.path.dirname(os.path.abspath(__file__))
# EXCEL_PATH: önce .env / ortam değişkeni; yoksa proje klasöründeki dosya
# (Windows ve Linux/Hostinger'da otomatik çalışır — sabit yol yok).
EXCEL_PATH = os.environ.get("EXCEL_PATH") or os.path.join(
    PROJECT_DIR, "ikas_import_ready_limit_uyumlu_v8_final.xlsx")
IMAGES_DIR = os.path.join(PROJECT_DIR, "downloaded_images")
CREDENTIALS_FILE = os.path.join(PROJECT_DIR, "credentials.json")
TOKEN_FILE = os.path.join(PROJECT_DIR, "token.json")
PROGRESS_FILE = os.path.join(PROJECT_DIR, "progress.json")
ERRORS_LOG = os.path.join(PROJECT_DIR, "errors.log")

DRIVE_FOLDER_NAME = os.environ.get("DRIVE_FOLDER_NAME", "Voltekno Görseller")

# Excel column indices (1-based)
COL_GRUP_ID = 1
COL_VARIANT_ID = 2
COL_ISIM = 3
COL_ACIKLAMA = 4
COL_MARKA = 11
COL_KATEGORILER = 12
COL_RESIM_URL = 14
COL_VARIANT_TIP1 = 20
COL_VARIANT_DEGER1 = 21
COL_VARIANT_TIP2 = 22
COL_VARIANT_DEGER2 = 23

MAX_IMAGES_PER_PRODUCT = 3
TEST_GROUP_COUNT = 25

# Markalar burada sıralama sonuna itilir. Önce kolay kazanımlar, sonra
# bulunması zor olanlar. Sebepler:
#  - Bataryasan: testte 3/3 başarısız (Teknovasyon'da marka yok); brand_site
#    scraper'ın doğrulanmasından sonra ayrıca koşulacak
#  - Off Grid Inverterler / Solar Sarf: BRAND_SITES[None] — üretici sitesi de yok
DEFERRED_BRANDS = {
    # Bataryasan kaldırıldı: bataryasan.com WordPress, /?s= çalışıyor
    "Off Grid Inverterler",
    "Solar Sarf",
}

ANTHROPIC_API_KEY = os.environ.get("ANTHROPIC_API_KEY", "")
DESCRIPTION_MODEL = "claude-haiku-4-5-20251001"

# Brand → official website mapping for direct image search
BRAND_SITES = {
    "Victron": "victronenergy.com",
    "TommaTech": "cw-enerji.com",
    "Pylontech": "pylontech.com.cn",
    "Deye": "deye.com.cn",
    "Frecon": "frecon.com.tr",
    "Lexron": "lexron.com.tr",
    "Mexxsun": "mexxsun.com",
    "SAKO": "sako-solar.com",
    "Orbus": "orbus.com.tr",
    "Apex": "apexenerji.com.tr",
    "Alpex": "alpex.com.tr",
    "Altech": "altech.com.tr",
    "Bataryasan": "bataryasan.com",
    "Prismacell": "prismacell.com",
    "Havensis": "havensis.com",
    "İstabreeze": "istabreeze.com",
    "Venta": "venta-air.com.tr",
    "NP Power": "nppower.com.tr",
    "Ortec": "ortec.com.tr",
    "Uretech": "uretech.com.tr",
    "Exelon": "exelon.com.tr",
    "Teknik Solar": "tekniksolar.com.tr",
    # HIMS için ek Elektromarketim taraması: primer kaynak da Elektromarketim
    # (image_finder.ELEKTRO_BRANDS) ama farklı spesifik aramalar yetmediğinde
    # /b/hims marka sayfası tüm HIMS ürünlerini tek listede veriyor.
    # (hims.com.tr "HİMS MOBİLYA & AKSESUAR" — yanlış marka, kullanılmıyor.)
    "HIMS": "www.elektromarketim.com",
    "Electrozirve": "electrozirve.com",
    "Off Grid Inverterler": None,
    "Solar Sarf": None,
}
