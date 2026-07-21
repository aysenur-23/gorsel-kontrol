import re
import time
import config

_client = None


def _get_client():
    global _client
    if _client:
        return _client
    if not config.ANTHROPIC_API_KEY:
        return None
    try:
        import anthropic
        _client = anthropic.Anthropic(api_key=config.ANTHROPIC_API_KEY)
        return _client
    except Exception:
        return None


# Category-specific phrases: (noun_phrase, use_case, is_device)
# is_device=True → "cihazıdır", False → "çözümüdür/ürünüdür"
CATEGORY_CONTEXT = {
    "Lityum Batarya":   ("lityum enerji depolama birimi",   "güneş enerjisi sistemleri, off-grid kurulumlar ve yedek güç çözümleri"),
    "Kurşun":           ("kurşun-asit akü",                  "UPS sistemleri, solar uygulamalar ve yedek güç sistemleri"),
    "Jel Akü":          ("jel akü",                          "UPS sistemleri, solar uygulamalar ve yedek güç sistemleri"),
    "İnverter":         ("inverter ve güç dönüştürücü cihaz", "güneş enerjisi sistemleri, off-grid ve hibrit enerji çözümleri"),
    "MPPT":             ("MPPT solar şarj kontrol cihazı",   "fotovoltaik panel sistemleri ve akü şarj uygulamaları"),
    "PWM":              ("PWM solar şarj kontrolcüsü",       "küçük ölçekli güneş enerjisi sistemleri"),
    "Solar Pompa":      ("solar pompa sürücüsü",             "tarımsal sulama ve su pompaj sistemleri"),
    "Pompa":            ("pompa sürücüsü ve kontrol cihazı", "endüstriyel ve tarımsal pompa uygulamaları"),
    "Panel":            ("güneş paneli",                     "konut, ticari ve endüstriyel solar enerji sistemleri"),
    "Şarj":             ("akıllı şarj cihazı",              "akü bakımı, hızlı şarj ve enerji depolama uygulamaları"),
    "Kablo":            ("yüksek kaliteli güç kablosu",      "solar sistemler, inverter bağlantıları ve güç dağıtımı"),
    "Aksesuar":         ("sistem aksesuarı ve bileşeni",     "enerji sistemleri entegrasyonu ve genişletme uygulamaları"),
    "Sistem Bileşen":   ("sistem bileşeni",                  "enerji sistemleri entegrasyonu ve genişletme uygulamaları"),
    "Rüzgar":           ("rüzgar türbini ve aksesuarı",      "off-grid enerji üretimi ve hibrit sistemler"),
    "EV Şarj":          ("elektrikli araç şarj istasyonu",   "elektrikli araç şarj altyapısı çözümleri"),
    "İstasyon":         ("şarj istasyonu ve aksesuarı",      "elektrikli araç ve enerji şarj altyapısı çözümleri"),
}


def _get_category_ctx(category: str) -> tuple[str, str]:
    for key, val in CATEGORY_CONTEXT.items():
        if key.lower() in category.lower():
            return val
    return ("enerji sistemi ürünü", "enerji sistemleri ve elektrik uygulamaları")


def _build_variant_summary(variants: list[dict]) -> str:
    specs = []
    seen = set()
    for v in variants:
        parts = []
        if v.get("tip1") and v.get("deger1"):
            parts.append(f"{v['tip1']} {v['deger1']}")
        if v.get("tip2") and v.get("deger2"):
            parts.append(f"{v['tip2']} {v['deger2']}")
        line = ", ".join(parts)
        if line and line not in seen:
            seen.add(line)
            specs.append(line)
    return "; ".join(specs[:5])  # max 5 variant spec lines


def _strip_brand_prefix(product_name: str, brand: str) -> str:
    if product_name.lower().startswith(brand.lower()):
        return product_name[len(brand):].strip()
    return product_name


def _copula(word: str) -> str:
    """Turkish copula suffix -dır/dir/dur/dür agreeing with last vowel of word."""
    vowel_map = {'a': 'dır', 'e': 'dir', 'ı': 'dır', 'i': 'dir',
                 'o': 'dur', 'ö': 'dür', 'u': 'dur', 'ü': 'dür'}
    vowels = [c for c in word.lower() if c in vowel_map]
    suffix = vowel_map.get(vowels[-1], 'dır') if vowels else 'dır'
    if word and word[-1] in 'çfhkpstş':
        suffix = 't' + suffix[1:]
    return suffix


def _template_description(product_name: str, brand: str, category: str, variants: list[dict]) -> str:
    ctx_noun, ctx_use = _get_category_ctx(category)
    spec_summary = _build_variant_summary(variants)

    clean_name = re.sub(r'\s+', ' ', product_name).strip()
    short_name = _strip_brand_prefix(clean_name, brand)
    cat_short = category.split(">")[-1].strip() if ">" in category else category
    copula = _copula(ctx_noun)

    desc = (
        f"{brand} {short_name}, {ctx_use} için tasarlanmış profesyonel bir {ctx_noun}{copula}. "
        f"{brand} markasının köklü mühendislik deneyimi ve yüksek üretim kalitesiyle hayata geçirilen bu ürün, "
        f"endüstriyel standartları karşılayan teknik özellikleri sayesinde hem profesyonel sistem kurucularının "
        f"hem de bireysel kullanıcıların güvenle tercih ettiği bir çözümdür. "
    )

    if spec_summary:
        desc += (
            f"Ürün; {spec_summary} seçenekleriyle farklı kapasite ve konfigürasyonlarda sunulmaktadır. "
            f"Projenizin gereksinimlerine göre en uygun modeli kolayca belirleyebilir, "
            f"sisteminize entegre edebilirsiniz. "
        )

    desc += (
        f"{cat_short} kategorisinde öne çıkan {brand} {short_name}, yüksek verimlilik, uzun servis ömrü "
        f"ve kolay kurulum avantajlarıyla fark yaratır. "
        f"CE, IEC ve ilgili uluslararası kalite standartlarına uygun olarak üretilen bu ürün, "
        f"enerji sisteminizde kesintisiz ve güvenilir performans sunar. "
        f"Voltekno güvencesiyle orijinal ve garantili temin edilen {brand} {short_name} için "
        f"satış sonrası teknik destek hizmetlerimizden yararlanabilirsiniz."
    )

    return desc


def _claude_description(product_name: str, brand: str, category: str, variants: list[dict]) -> str | None:
    client = _get_client()
    if not client:
        return None

    spec_summary = _build_variant_summary(variants)
    variant_text = f"\nMevcut varyantlar: {spec_summary}" if spec_summary else ""

    prompt = (
        f"Aşağıdaki ürün için profesyonel Türkçe ürün açıklaması yaz.\n\n"
        f"Ürün: {product_name}\nMarka: {brand}\nKategori: {category}{variant_text}\n\n"
        f"150-200 kelime, düz metin, HTML yok. Teknik özellikler + kullanım alanı + avantajlar. "
        f"Solar/enerji sektörü hedef kitlesi. Satış odaklı."
    )

    import anthropic
    rate_backoff = [10, 30, 90]
    server_backoff = [15, 45]
    rate_attempt = 0
    server_attempt = 0

    while True:
        try:
            response = client.messages.create(
                model=config.DESCRIPTION_MODEL,
                max_tokens=500,
                messages=[{"role": "user", "content": prompt}],
            )
            return response.content[0].text.strip()
        except anthropic.RateLimitError as e:
            if rate_attempt >= len(rate_backoff):
                print(f"  Claude rate limit retry tükendi, şablon kullanılıyor: {e}")
                return None
            wait = rate_backoff[rate_attempt]
            print(f"  Claude rate limit, {wait}s bekleniyor (deneme {rate_attempt+1}/{len(rate_backoff)})")
            time.sleep(wait)
            rate_attempt += 1
        except anthropic.APIStatusError as e:
            if server_attempt >= len(server_backoff) or e.status_code < 500:
                print(f"  Claude API hatası ({getattr(e, 'status_code', '?')}), şablon kullanılıyor: {e}")
                return None
            wait = server_backoff[server_attempt]
            print(f"  Claude 5xx, {wait}s bekleniyor (deneme {server_attempt+1}/{len(server_backoff)})")
            time.sleep(wait)
            server_attempt += 1
        except Exception as e:
            print(f"  Claude API hatası, şablon kullanılıyor: {e}")
            return None


def generate_description(product_name: str, brand: str, category: str, variants: list[dict]) -> str:
    result = _claude_description(product_name, brand, category, variants)
    if result:
        return result
    return _template_description(product_name, brand, category, variants)


def generate_descriptions_for_group(group_rows: list[dict]) -> dict[int, str]:
    if not group_rows:
        return {}

    first = group_rows[0]
    all_variants = [
        {
            "tip1": r.get("variant_tip1", ""),
            "deger1": r.get("variant_deger1", ""),
            "tip2": r.get("variant_tip2", ""),
            "deger2": r.get("variant_deger2", ""),
        }
        for r in group_rows
    ]

    base_desc = generate_description(
        product_name=first["isim"],
        brand=first["marka"],
        category=first["kategori"],
        variants=all_variants,
    )
    time.sleep(0.3)
    return {r["row_index"]: base_desc for r in group_rows}
