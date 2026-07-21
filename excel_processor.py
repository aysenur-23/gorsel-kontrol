import os
import shutil
from collections import defaultdict
from openpyxl import load_workbook
import config


def backup_excel():
    backup_path = config.EXCEL_PATH.replace(".xlsx", "_backup.xlsx")
    if not os.path.exists(backup_path):
        shutil.copy2(config.EXCEL_PATH, backup_path)
        print(f"Backup alındı: {backup_path}")
    return backup_path


def load_product_groups(include_ungrouped: bool = False) -> dict[str, list[dict]]:
    """
    Load Excel and return products grouped by Ürün Grup ID.
    Each row dict contains all relevant fields + row_index (1-based, including header).
    """
    wb = load_workbook(config.EXCEL_PATH, read_only=True, data_only=True)
    ws = wb.active

    groups = defaultdict(list)
    for row_idx, row in enumerate(ws.iter_rows(min_row=2, values_only=True), start=2):
        grup_id = str(row[config.COL_GRUP_ID - 1] or "").strip()
        if not grup_id:
            if not include_ungrouped:
                continue
            grup_id = f"UNGROUPED-ROW-{row_idx}"

        # Ek opsiyonel kolonlar (varsa) — index out of range'i tolere et
        def _col(idx):
            try: return row[idx - 1]
            except IndexError: return None
        def _s(idx):
            v = _col(idx)
            return str(v).strip() if v is not None else ""

        groups[grup_id].append({
            "row_index": row_idx,
            "grup_id": grup_id,
            "variant_id": row[config.COL_VARIANT_ID - 1],
            "isim": str(row[config.COL_ISIM - 1] or "").strip(),
            "aciklama": str(row[config.COL_ACIKLAMA - 1] or "").strip(),
            "marka": str(row[config.COL_MARKA - 1] or "").strip(),
            "kategori": str(row[config.COL_KATEGORILER - 1] or "").strip(),
            "resim_url": str(row[config.COL_RESIM_URL - 1] or "").strip(),
            "variant_tip1": str(row[config.COL_VARIANT_TIP1 - 1] or "").strip(),
            "variant_deger1": str(row[config.COL_VARIANT_DEGER1 - 1] or "").strip(),
            "variant_tip2": str(row[config.COL_VARIANT_TIP2 - 1] or "").strip(),
            "variant_deger2": str(row[config.COL_VARIANT_DEGER2 - 1] or "").strip(),
            # Ek bilgiler (UI detay paneli için)
            "satis_fiyati": _s(5),
            "indirimli_fiyat": _s(6),
            "alis_fiyati": _s(7),
            "barkod": _s(8),
            "sku": _s(9),
            "etiketler": _s(13),
        })

    wb.close()
    return dict(groups)


def write_group_results(
    grup_id: str,
    drive_links: list[str],
    descriptions: dict[int, str],
):
    """
    Write image URLs and descriptions for a product group into the Excel file.
    drive_links: list of Drive URLs → joined with ';'
    descriptions: {row_index: description_text}
    Writes to a temp file first then replaces the original to avoid corruption.
    """
    image_url_str = ";".join(drive_links)

    wb = load_workbook(config.EXCEL_PATH)
    ws = wb.active

    for row_idx, desc_text in descriptions.items():
        if image_url_str:
            ws.cell(row=row_idx, column=config.COL_RESIM_URL).value = image_url_str
        if desc_text:
            ws.cell(row=row_idx, column=config.COL_ACIKLAMA).value = desc_text

    # Write to temp file first, then atomically replace
    tmp_path = config.EXCEL_PATH + ".tmp"
    wb.save(tmp_path)
    wb.close()
    os.replace(tmp_path, config.EXCEL_PATH)


def get_group_ids_ordered(groups: dict) -> list[str]:
    """Return group IDs in original Excel order."""
    return list(groups.keys())
