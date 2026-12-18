```python
#!/usr/bin/env python3
"""
Streamlit Geo Satellite Map Analyzer
------------------------------------
Çalıştırmak için:
    pip install streamlit numpy matplotlib rasterio geopandas shapely earthengine-api
    streamlit run streamlit_app.py
"""

from __future__ import annotations

import datetime as dt
import io
import json
import tempfile
from pathlib import Path
from typing import Any

import matplotlib.pyplot as plt
import streamlit as st

from satellite_map_analyzer import (
    build_visualization_figure,
    fetch_sentinel2_gee,
    generate_demo_scene,
    load_band,
    run_analysis,
)

st.set_page_config(
    page_title="Geo Uydu Harita Analizi",
    page_icon="🛰️",
    layout="wide",
)

st.title("🛰️ Geo Uydu Harita Analizi")
st.caption("Sentinel-2 / Landsat görüntüleri için NDVI, NDWI, arazi örtüsü ve değişim analizi.")


def _save_upload(uploaded_file, target_dir: Path) -> Path:
    dest = target_dir / uploaded_file.name
    dest.write_bytes(uploaded_file.getbuffer())
    return dest


def _get_gee_service_account() -> dict[str, Any] | None:
    """Streamlit Secrets içinde `gee_service_account` varsa sözlük olarak döndürür."""
    try:
        if "gee_service_account" in st.secrets:
            return dict(st.secrets["gee_service_account"])
    except Exception:
        return None
    return None


with st.sidebar:
    st.header("Veri Kaynağı")
    mode = st.radio(
        "Mod seçin",
        ["Demo (Sentetik Veri)", "Yerel GeoTIFF Yükle", "Google Earth Engine (Sentinel-2)"],
    )
    change_threshold = st.slider(
        "NDVI Değişim Eşiği",
        min_value=0.05,
        max_value=0.40,
        value=0.15,
        step=0.01,
    )

    if mode == "Google Earth Engine (Sentinel-2)":
        sa_info = _get_gee_service_account()
        if sa_info:
            st.success("Service Account anahtarı algılandı (bulut modu hazır).")
        else:
            st.info(
                "Bulutta çalışmak için Streamlit Secrets içine `gee_service_account` ekleyin. "
                "Yerel bilgisayarda `earthengine authenticate` oturumu otomatik kullanılır."
            )

        st.subheader("Bölge (BBox)")
        lon_min = st.number_input("Min Boylam (Lon)", value=30.40, format="%.4f")
        lat_min = st.number_input("Min Enlem (Lat)", value=39.70, format="%.4f")
        lon_max = st.number_input("Max Boylam (Lon)", value=30.65, format="%.4f")
        lat_max = st.number_input("Max Enlem (Lat)", value=39.85, format="%.4f")

        st.subheader("Tarih Aralığı")
        start_date = st.date_input("Başlangıç", value=dt.date(2025, 6, 1))
        end_date = st.date_input("Bitiş", value=dt.date(2025, 8, 31))
        max_cloud = st.slider("Maksimum Bulut Oranı (%)", 0, 80, 20)
        scale = st.selectbox("Çözünürlük (metre)", [10, 20, 30, 60], index=0)
        ee_project = st.text_input("Earth Engine Proje ID (opsiyonel)", value="")

        compare_enabled = st.checkbox("Önceki dönemle değişim analizi yap", value=False)
        if compare_enabled:
            before_start = st.date_input("Önceki Başlangıç", value=dt.date(2024, 6, 1))
            before_end = st.date_input("Önceki Bitiş", value=dt.date(2024, 8, 31))
        else:
            before_start = before_end = None

    elif mode == "Yerel GeoTIFF Yükle":
        red_file = st.file_uploader("Red (B04) GeoTIFF*", type=["tif", "tiff"])
        nir_file = st.file_uploader("NIR (B08) GeoTIFF*", type=["tif", "tiff"])
        green_file = st.file_uploader("Green (B03) GeoTIFF", type=["tif", "tiff"])
        swir_file = st.file_uploader("SWIR (B11) GeoTIFF", type=["tif", "tiff"])
        red_before_file = st.file_uploader("Önceki Red GeoTIFF", type=["tif", "tiff"])
        nir_before_file = st.file_uploader("Önceki NIR GeoTIFF", type=["tif", "tiff"])
        aoi_file = st.file_uploader("AOI Kırpma (GeoJSON)", type=["geojson", "json"])

    run_clicked = st.button("Analizi Çalıştır", type="primary", use_container_width=True)


if run_clicked:
    try:
        with st.spinner("Uydu verileri işleniyor..."):
            if mode == "Demo (Sentetik Veri)":
                scene = generate_demo_scene()
                result = run_analysis(
                    red=scene["red"],
                    nir=scene["nir"],
                    pixel_area_m2=scene["pixel_area_m2"],
                    green=scene["green"],
                    swir=scene["swir"],
                    red_before=scene["red_before"],
                    nir_before=scene["nir_before"],
                    change_threshold=change_threshold,
                )
                title = "Demo Uydu Harita Analizi (Sentetik Sentinel-2)"

            elif mode == "Google Earth Engine (Sentinel-2)":
                sa_info = _get_gee_service_account()
                with tempfile.TemporaryDirectory() as tmp:
                    tmp_path = Path(tmp)
                    bbox = (lon_min, lat_min, lon_max, lat_max)
                    bands = fetch_sentinel2_gee(
                        bbox=bbox,
                        start_date=start_date.isoformat(),
                        end_date=end_date.isoformat(),
                        out_dir=tmp_path,
                        max_cloud=max_cloud,
                        scale=scale,
                        project=ee_project.strip() or None,
                        service_account_info=sa_info,
                        prefix="after",
                    )
                    red, pixel_area_m2 = load_band(bands["red"])
                    nir, _ = load_band(bands["nir"])
                    green, _ = load_band(bands["green"])
                    swir, _ = load_band(bands["swir"])

                    red_before = nir_before = None
                    if compare_enabled and before_start and before_end:
                        bands_b = fetch_sentinel2_gee(
                            bbox=bbox,
                            start_date=before_start.isoformat(),
                            end_date=before_end.isoformat(),
                            out_dir=tmp_path,
                            max_cloud=max_cloud,
                            scale=scale,
                            project=ee_project.strip() or None,
                            service_account_info=sa_info,
                            prefix="before",
                        )
                        red_before, _ = load_band(bands_b["red"])
                        nir_before, _ = load_band(bands_b["nir"])

                    result = run_analysis(
                        red=red,
                        nir=nir,
                        pixel_area_m2=pixel_area_m2,
                        green=green,
                        swir=swir,
                        red_before=red_before,
                        nir_before=nir_before,
                        change_threshold=change_threshold,
                    )
                    title = f"Sentinel-2 Analizi ({start_date} – {end_date})"

            else:
                if red_file is None or nir_file is None:
                    st.error("Yerel GeoTIFF modu için en az Red ve NIR dosyalarını yüklemelisiniz.")
                    st.stop()

                with tempfile.TemporaryDirectory() as tmp:
                    tmp_path = Path(tmp)
                    aoi_path = _save_upload(aoi_file, tmp_path) if aoi_file else None
                    red, pixel_area_m2 = load_band(_save_upload(red_file, tmp_path), aoi_path)
                    nir, _ = load_band(_save_upload(nir_file, tmp_path), aoi_path)
                    green = (
                        load_band(_save_upload(green_file, tmp_path), aoi_path)[0]
                        if green_file
                        else None
                    )
                    swir = (
                        load_band(_save_upload(swir_file, tmp_path), aoi_path)[0]
                        if swir_file
                        else None
                    )
                    red_before = (
                        load_band(_save_upload(red_before_file, tmp_path), aoi_path)[0]
                        if red_before_file
                        else None
                    )
                    nir_before = (
                        load_band(_save_upload(nir_before_file, tmp_path), aoi_path)[0]
                        if nir_before_file
                        else None
                    )

                    result = run_analysis(
                        red=red,
                        nir=nir,
                        pixel_area_m2=pixel_area_m2,
                        green=green,
                        swir=swir,
                        red_before=red_before,
                        nir_before=nir_before,
                        change_threshold=change_threshold,
                    )
                    title = "Yerel GeoTIFF Analizi"

        report = result["report"]
        ndvi_stats = report["ndvi_ozet"]
        area_info = report["arazi_ortusu"]
        siniflar = area_info["siniflar"]

        cols = st.columns(4)
        cols[0].metric("Ortalama NDVI", f"{ndvi_stats['ortalama']:.3f}")
        cols[1].metric("Toplam Alan", f"{area_info['toplam_alan_hektar']:.1f} ha")
        cols[2].metric(
            "Su Alanı",
            f"{siniflar['Su']['alan_hektar']:.1f} ha",
            f"%{siniflar['Su']['oran_yuzde']:.1f}",
        )
        cols[3].metric(
            "Yoğun Bitki / Orman",
            f"{siniflar['Yoğun Bitki / Orman']['alan_hektar']:.1f} ha",
            f"%{siniflar['Yoğun Bitki / Orman']['oran_yuzde']:.1f}",
        )

        fig = build_visualization_figure(
            result["ndvi"],
            result["classes"],
            ndwi=result["ndwi"],
            diff=result["diff"],
            title=title,
        )
        st.pyplot(fig, use_container_width=True)

        png_buf = io.BytesIO()
        fig.savefig(png_buf, format="png", dpi=160, bbox_inches="tight")
        plt.close(fig)

        st.subheader("Özet Rapor")
        st.json(report)

        dcol1, dcol2 = st.columns(2)
        dcol1.download_button(
            label="PNG Görselini İndir",
            data=png_buf.getvalue(),
            file_name="satellite_analysis.png",
            mime="image/png",
        )
        dcol2.download_button(
            label="JSON Raporunu İndir",
            data=json.dumps(report, ensure_ascii=False, indent=2),
            file_name="analysis_report.json",
            mime="application/json",
        )

    except Exception as exc:
        st.error(f"Hata oluştu: {exc}")
else:
    st.info("Sol panelden bir veri kaynağı seçip **Analizi Çalıştır** butonuna tıklayın.")
```
