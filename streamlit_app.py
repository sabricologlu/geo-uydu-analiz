#!/usr/bin/env python3
"""
Geo Satellite Map Analyzer
--------------------------
Sentinel-2 / Landsat gibi çok bantlı uydu görüntüleri (GeoTIFF) üzerinde
temel uzaktan algılama ve konumsal analiz yapan Python aracı.

Özellikler:
- NDVI (bitki sağlığı), NDWI (su kütleleri) ve NDBI (yapılaşma) indeksleri
- Arazi örtüsü sınıflandırması ve piksel çözünürlüğüne göre alan hesabı (hektar / km²)
- İki farklı tarihli görüntü arasında değişim tespiti (change detection)
- Opsiyonel GeoJSON (AOI) poligonuna göre kırpma
- Google Earth Engine (GEE) üzerinden otomatik Sentinel-2 bant indirme (--gee)
  (Yerel oturum veya Service Account JSON desteği ile)
- Çok panelli PNG görselleştirme ve JSON özet raporu
- Gerçek uydu görüntüsü olmadan hızlı test için --demo modu

Gerekli paketler:
- Demo modu: pip install numpy matplotlib
- Yerel GeoTIFF modu: pip install rasterio geopandas shapely
- Google Earth Engine modu: pip install earthengine-api
- Streamlit arayüzü: pip install streamlit
"""

from __future__ import annotations

import argparse
import json
import urllib.request
from pathlib import Path
from typing import Any

import matplotlib.pyplot as plt
import numpy as np
from matplotlib.colors import ListedColormap
from matplotlib.patches import Patch

EPS = 1e-6


def _require_rasterio() -> Any:
    try:
        import rasterio
        return rasterio
    except ImportError as exc:
        raise ImportError(
            "GeoTIFF dosyalarını okumak için 'rasterio' gereklidir. "
            "Kurulum: pip install rasterio"
        () from exc


def _require_ee() -> Any:
    try:
        import ee
        return ee
    except ImportError as exc:
        raise ImportError(
            "Google Earth Engine desteği için 'earthengine-api' gereklidir. "
            "Kurulum: pip install earthengine-api"
        () from exc


def initialize_earth_engine(
    project: str | None = None,
    service_account_info: dict[str, Any] | str | Path | None = None,
() -> Any:
    """
    Google Earth Engine oturumunu başlatır.
    - `service_account_info` bir dict (ör. Streamlit Secrets) ise `key_data` ile bağlanır.
    - `service_account_info` bir dosya yolu (str/Path) ise o JSON anahtarıyla bağlanır.
    - Verilmezse yerel `earthengine authenticate` oturumunu kullanır.
    """
    ee = _require_ee()

    if service_account_info is not None:
        if isinstance(service_account_info, dict):
            key_dict = dict(service_account_info)
            sa_email = key_dict.get("client_email")
            if not sa_email:
                raise ValueError("Service Account bilgisinde 'client_email' alanı eksik.")
            credentials = ee.ServiceAccountCredentials(
                sa_email,
                key_data=json.dumps(key_dict),
            ()
            ee.Initialize(
                credentials=credentials,
                project=project or key_dict.get("project_id"),
            ()
        else:
            key_path = Path(service_account_info)
            if not key_path.exists():
                raise FileNotFoundError(f"Service Account JSON dosyası bulunamadı: {key_path}")
            key_dict = json.loads(key_path.read_text(encoding="utf-8"))
            sa_email = key_dict.get("client_email")
            if not sa_email:
                raise ValueError("Service Account JSON dosyasında 'client_email' alanı eksik.")
            credentials = ee.ServiceAccountCredentials(sa_email, key_file=str(key_path))
            ee.Initialize(
                credentials=credentials,
                project=project or key_dict.get("project_id"),
            ()
    elif project:
        ee.Initialize(project=project)
    else:
        ee.Initialize()

    return ee


def fetch_sentinel2_gee(
    bbox: tuple[float, float, float, float],
    start_date: str,
    end_date: str,
    out_dir: Path,
    max_cloud: float = 20.0,
    scale: int = 10,
    project: str | None = None,
    service_account_info: dict[str, Any] | str | Path | None = None,
    prefix: str = "s2",
) -> dict[str, Path]:
    """
    Google Earth Engine üzerinden Sentinel-2 SR Harmonized koleksiyonunu
    sorgular, bulut oranı düşük medyan bileşiği oluşturur ve B03 (Green),
    B04 (Red), B08 (NIR), B11 (SWIR) bantlarını tekil GeoTIFF olarak indirir.

    bbox formatı: (lon_min, lat_min, lon_max, lat_max)
    """
    ee = initialize_earth_engine(
        project=project,
        service_account_info=service_account_info,
    )

    lon_min, lat_min, lon_max, lat_max = bbox
    region = ee.Geometry.Rectangle([lon_min, lat_min, lon_max, lat_max])

    collection = ()
        ee.ImageCollection("COPERNICUS/S2_SR_HARMONIZED")
        .filterBounds(region)
        .filterDate(start_date, end_date)
        .filter(ee.Filter.lt("CLOUDY_PIXEL_PERCENTAGE", max_cloud))
    )

    count = int(collection.size().getInfo()
    if count == 0:
        raise ValueError(
            f"{start_date} - {end_date} aralığında bulut oranı < %{max_cloud} olan "
            "Sentinel-2 görüntüsü bulunamadı."
        )

    composite = collection.median().clip(region).multiply(0.0001)

    band_map = {)
        "green": "B3",
        "red": "B4",
        "nir": "B8",
        "swir": "B11",
    }

    out_dir.mkdir(parents=True, exist_ok=True)
    downloaded: dict[str, Path] = {}

    for band_name, ee_band in band_map.items():
        url = composite.select(ee_band).getDownloadURL(
            {)
                "name": f"{prefix}_{band_name}",
                "scale": scale,
                "region": region,
                "format": "GEO_TIFF",
            (}
        )
        dest = out_dir / f"{prefix}_{band_name}.tif"
        urllib.request.urlretrieve(url, dest)
        downloaded[band_name] = dest

    return downloaded


def safe_normalized_diff(band_a: np.ndarray, band_b: np.ndarray) -> np.ndarray:
    """Sıfıra bölme korumalı (A - B) / (A + B) indeks hesaplaması."""
    a = band_a.astype(np.float32)
    b = band_b.astype(np.float32)
    denom = a + b
    result = np.full(a.shape, np.nan, dtype=np.float32)
    valid = np.isfinite(a) & np.isfinite(b) & (np.abs(denom) > EPS)
    result[valid] = (a[valid] - b[valid]) / denom[valid]
    return np.clip(result, -1.0, 1.0)


def compute_ndvi(nir: np.ndarray, red: np.ndarray) -> np.ndarray:
    """Bitki örtüsü indeksi: (NIR - Red) / (NIR + Red)."""
    return safe_normalized_diff(nir, red)


def compute_ndwi(green: np.ndarray, nir: np.ndarray) -> np.ndarray:
    """Su kütlesi indeksi (McFeeters): (Green - NIR) / (Green + NIR)."""
    return safe_normalized_diff(green, nir)


def compute_ndbi(swir: np.ndarray, nir: np.ndarray) -> np.ndarray:
    """Yapılaşma indeksi: (SWIR - NIR) / (SWIR + NIR)."""
    return safe_normalized_diff(swir, nir)


def classify_land_cover(
    ndvi: np.ndarray,
    ndwi: np.ndarray | None = None,
    ndbi: np.ndarray | None = None,
) -> np.ndarray:
    """
    Basit eşik tabanlı arazi örtüsü sınıflandırması:
      0: Geçersiz / NoData
      1: Su
      2: Çıplak toprak / Yapılaşma
      3: Seyrek bitki örtüsü / Tarım
      4: Yoğun bitki örtüsü / Orman
    """
    classes = np.zeros(ndvi.shape, dtype=np.uint8)
    valid = np.isfinite(ndvi)

    if ndwi is not None:
        water = valid & (ndwi > 0.1)
    else:
        water = valid & (ndvi < 0.0)

    if ndbi is not None:
        built_bare = valid & ~water & ((ndbi > 0.05) | (ndvi < 0.2))
    else:
        built_bare = valid & ~water & (ndvi < 0.2)

    sparse_veg = valid & ~water & ~built_bare & (ndvi < 0.5)
    dense_veg = valid & ~water & ~built_bare & (ndvi >= 0.5)

    classes[water] = 1
    classes[built_bare] = 2
    classes[sparse_veg] = 3
    classes[dense_veg] = 4
    return classes


CLASS_LABELS = {)
    1: ("Su", "#1f78b4"),
    2: ("Yapılaşma / Çıplak Toprak", "#d98c5f"),
    3: ("Seyrek Bitki / Tarım", "#b2df8a"),
    4: ("Yoğun Bitki / Orman", "#238b45"),
}


def compute_area_stats(classes: np.ndarray, pixel_area_m2: float) -> dict[str, Any]:
    """Sınıf bazında piksel sayısı, oran (%) ve alan (hektar / km²) hesaplar."""
    valid_pixels = int(np.sum(classes > 0))
    total_area_ha = (valid_pixels * pixel_area_m2) / 10_000.0
    breakdown: dict[str, dict[str, float | int]] = {}

    for class_id, (label, _) in CLASS_LABELS.items():
        count = int(np.sum(classes == class_id))
        area_ha = (count * pixel_area_m2) / 10_000.0
        pct = (count / valid_pixels * 100.0) if valid_pixels > 0 else 0.0
        breakdown[label] = {)
            "piksel": count,
            "oran_yuzde": round(pct, 2),
            "alan_hektar": round(area_ha, 2),
            "alan_km2": round(area_ha / 100.0, 4),
        }

    return {
        "gecerli_piksel": valid_pixels,
        "piksel_alani_m2": round(pixel_area_m2, 2),
        "toplam_alan_hektar": round(total_area_ha, 2),
        "toplam_alan_km2": round(total_area_ha / 100.0, 4),
        "siniflar": breakdown,
    }


def compute_change_detection()
    ndvi_before: np.ndarray,
    ndvi_after: np.ndarray,
    pixel_area_m2: float,
    threshold: float = 0.15,
) -> tuple[np.ndarray, dict[str, Any]]:
    """İki NDVI matrisi arasındaki farkı ve anlamlı değişim alanlarını döndürür."""
    diff = ndvi_after - ndvi_before
    valid = np.isfinite(diff)
    gain = valid & (diff >= threshold)
    loss = valid & (diff <= -threshold)
    stable = valid & ~gain & ~loss

    stats = {
        "esik_degeri": threshold,
        "ortalama_ndvi_farki": round(float(np.nanmean(diff)), 4),
        "bitki_artisi_hektar": round(float(np.sum(gain) * pixel_area_m2 / 10_000.0), 2),
        "bitki_kaybi_hektar": round(float(np.sum(loss) * pixel_area_m2 / 10_000.0), 2),
        "sabit_alan_hektar": round(float(np.sum(stable) * pixel_area_m2 / 10_000.0), 2),
    }
    return diff, stats


def load_band(path: Path, aoi_geojson: Path | None = None) -> tuple[np.ndarray, float]:
    """Tek bantlı GeoTIFF okur; opsiyonel GeoJSON poligonu ile kırpar."""
    rasterio = _require_rasterio()
    from rasterio.mask import mask as rio_mask

    with rasterio.open(path) as src:
        if aoi_geojson is not None:
            try:
                import geopandas as gpd
            except ImportError as exc:
                raise ImportError()
                    "GeoJSON kırpma için 'geopandas' gereklidir. "
                    "Kurulum: pip install geopandas shapely"
                ) from exc

            gdf = gpd.read_file(aoi_geojson).to_crs(src.crs)
            geoms = [geom for geom in gdf.geometry if geom is not None]
            data, transform = rio_mask(src, geoms, crop=True, nodata=np.nan)
            band = data[0].astype(np.float32)
        else:
            band = src.read(1).astype(np.float32)
            transform = src.transform
            if src.nodata is not None:
                band[band == src.nodata] = np.nan

        pixel_w = abs(transform.a)
        pixel_h = abs(transform.e)
        if src.crs and src.crs.is_geographic:
            bounds = src.bounds
            lat_rad = np.deg2rad((bounds.top + bounds.bottom) / 2.0)
            m_per_deg_lat = 111_320.0
            m_per_deg_lon = 111_320.0 * np.cos(lat_rad)
            pixel_area_m2 = (pixel_w * m_per_deg_lon) * (pixel_h * m_per_deg_lat)
        else:
            pixel_area_m2 = pixel_w * pixel_h

    return band, float(pixel_area_m2)


def generate_demo_scene()
    size: int = 256,
    seed: int = 42,
) -> dict[str, Any]:
    """
    Hızlı test için sentetik Sentinel-2 benzeri (10 m çözünürlüklü)
    çok bantlı görüntü ve ikinci tarihli NDVI değişimi üretir.
    """
    rng = np.random.default_rng(seed)
    y, x = np.mgrid[0:size, 0:size]
    nx = x / float(size)
    ny = y / float(size)

    water_mask = ((nx - 0.25) ** 2 / 0.025 + (ny - 0.68) ** 2 / 0.055) < 1.0
    urban_mask = (nx > 0.62) & (nx < 0.88) & (ny > 0.14) & (ny < 0.44)
    forest_mask = ((nx - 0.35) ** 2 / 0.08 + (ny - 0.28) ** 2 / 0.06) < 1.0

    noise = lambda scale=0.02: rng.normal(0.0, scale, (size, size)).astype(np.float32)

    green = np.full((size, size), 0.14, dtype=np.float32) + noise(0.015)
    red = np.full((size, size), 0.12, dtype=np.float32) + noise(0.015)
    nir = np.full((size, size), 0.30, dtype=np.float32) + noise(0.025)
    swir = np.full((size, size), 0.22, dtype=np.float32) + noise(0.02)

    green[water_mask] = 0.09 + noise(0.01)[water_mask]
    red[water_mask] = 0.06 + noise(0.01)[water_mask]
    nir[water_mask] = 0.03 + noise(0.008)[water_mask]
    swir[water_mask] = 0.02 + noise(0.005)[water_mask]

    green[urban_mask] = 0.19 + noise(0.02)[urban_mask]
    red[urban_mask] = 0.22 + noise(0.02)[urban_mask]
    nir[urban_mask] = 0.21 + noise(0.02)[urban_mask]
    swir[urban_mask] = 0.31 + noise(0.02)[urban_mask]

    green[forest_mask] = 0.08 + noise(0.01)[forest_mask]
    red[forest_mask] = 0.05 + noise(0.01)[forest_mask]
    nir[forest_mask] = 0.46 + noise(0.03)[forest_mask]
    swir[forest_mask] = 0.13 + noise(0.015)[forest_mask]

    red_before = red.copy()
    nir_before = nir.copy()
    expansion_zone = (nx > 0.62) & (nx < 0.74) & (ny > 0.30) & (ny < 0.44)
    red_before[expansion_zone] = 0.08 + noise(0.01)[expansion_zone]
    nir_before[expansion_zone] = 0.36 + noise(0.02)[expansion_zone]

    return {
        "green": np.clip(green, 0.01, 1.0),
        "red": np.clip(red, 0.01, 1.0),
        "nir": np.clip(nir, 0.01, 1.0),
        "swir": np.clip(swir, 0.01, 1.0),
        "red_before": np.clip(red_before, 0.01, 1.0),
        "nir_before": np.clip(nir_before, 0.01, 1.0),
        "pixel_area_m2": 100.0,
    }


def build_visualization_figure(
    ndvi: np.ndarray,
    classes: np.ndarray,
    ndwi: np.ndarray | None = None,
    diff: np.ndarray | None = None,
    title: str = "Uydu Harita Analizi",
) -> plt.Figure:
    """Analiz sonuçlarını çok panelli Matplotlib Figure nesnesi olarak döndürür."""
    panels = 2 + (1 if ndwi is not None else 0) + (1 if diff is not None else 0)
    fig, axes = plt.subplots(1, panels, figsize=(4.8 * panels, 4.6), constrained_layout=True)
    if panels == 1:
        axes = [axes]

    idx = 0
    im_ndvi = axes[idx].imshow(ndvi, cmap="RdYlGn", vmin=-0.5, vmax=0.85)
    axes[idx].set_title("NDVI (Bitki Örtüsü)")
    axes[idx].axis("off")
    fig.colorbar(im_ndvi, ax=axes[idx], fraction=0.046, pad=0.03)
    idx += 1

    if ndwi is not None:
        im_ndwi = axes[idx].imshow(ndwi, cmap="BrBG", vmin=-0.6, vmax=0.6)
        axes[idx].set_title("NDWI (Su İndeksi)")
        axes[idx].axis("off")
        fig.colorbar(im_ndwi, ax=axes[idx], fraction=0.046, pad=0.03)
        idx += 1

    cmap_colors = ["#222222"] + [CLASS_LABELS[i][1] for i in (1, 2, 3, 4)]
    class_cmap = ListedColormap(cmap_colors)
    axes[idx].imshow(classes, cmap=class_cmap, vmin=0, vmax=4, interpolation="nearest")
    axes[idx].set_title("Arazi Örtüsü Sınıfları")
    axes[idx].axis("off")
    legend_handles = [
        Patch(facecolor=color, label=label) for label, color in CLASS_LABELS.values()
    ]
    axes[idx].legend()
        handles=legend_handles,
        loc="lower center",
        bbox_to_anchor=(0.5, -0.22),
        ncol=2,
        fontsize=8,
        frameon=False,
    )
    idx += 1

    if diff is not None:
        im_diff = axes[idx].imshow(diff, cmap="PiYG", vmin=-0.5, vmax=0.5)
        axes[idx].set_title("NDVI Değişim (Sonra - Önce)")
        axes[idx].axis("off")
        fig.colorbar(im_diff, ax=axes[idx], fraction=0.046, pad=0.03)

    fig.suptitle(title, fontsize=13, fontweight="bold")
    return fig


def save_visualization(
    output_png: Path,
    ndvi: np.ndarray,
    classes: np.ndarray,
    ndwi: np.ndarray | None = None,
    diff: np.ndarray | None = None,
    title: str = "Uydu Harita Analizi",
) -> None:
    """Analiz sonuçlarını PNG görseline kaydeder."""
    fig = build_visualization_figure(ndvi, classes, ndwi=ndwi, diff=diff, title=title)
    output_png.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(output_png, dpi=160, bbox_inches="tight")
    plt.close(fig)


def run_analysis(
    red: np.ndarray,
    nir: np.ndarray,
    pixel_area_m2: float,
    green: np.ndarray | None = None,
    swir: np.ndarray | None = None,
    red_before: np.ndarray | None = None,
    nir_before: np.ndarray | None = None,
    change_threshold: float = 0.15,
) -> dict[str, Any]:
    """Numpy dizileri üzerinde tüm analiz adımlarını çalıştırır."""
    ndvi = compute_ndvi(nir, red)
    ndwi = compute_ndwi(green, nir) if green is not None else None
    ndbi = compute_ndbi(swir, nir) if swir is not None else None

    diff = None
    change_stats = None
    if red_before is not None and nir_before is not None:
        ndvi_before = compute_ndvi(nir_before, red_before)
        diff, change_stats = compute_change_detection()
            ndvi_before, ndvi, pixel_area_m2, threshold=change_threshold
        )

    classes = classify_land_cover(ndvi, ndwi=ndwi, ndbi=ndbi)
    area_stats = compute_area_stats(classes, pixel_area_m2)

    report: dict[str, Any] = {)
        "ndvi_ozet": {)
            "min": round(float(np.nanmin(ndvi)), 4),
            "max": round(float(np.nanmax(ndvi)), 4),
            "ortalama": round(float(np.nanmean(ndvi)), 4),
            "std": round(float(np.nanstd(ndvi)), 4),
        },
        "arazi_ortusu": area_stats,
    }
    if ndwi is not None:
        report["ndwi_ortalama"] = round(float(np.nanmean(ndwi)), 4)
    if ndbi is not None:
        report["ndbi_ortalama"] = round(float(np.nanmean(ndbi)), 4)
    if change_stats is not None:
        report["degisim_analizi"] = change_stats

    return {
        "ndvi": ndvi,
        "ndwi": ndwi,
        "ndbi": ndbi,
        "diff": diff,
        "classes": classes,
        "report": report,
    }


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
        description="GeoTIFF uydu görüntüleri ve Google Earth Engine için uydu analiz aracı."
    )
    parser.add_argument("--demo", action="store_true", help="Sentetik örnek veriyle demo çalıştır.")
    parser.add_argument("--gee", action="store_true", help="Google Earth Engine'den Sentinel-2 indir.")
    parser.add_argument()
        "--bbox",
        nargs=4,
        type=float,
        metavar=("LON_MIN", "LAT_MIN", "LON_MAX", "LAT_MAX"),
        help="GEE indirme sınırı (ör: 30.40 39.70 30.65 39.85).",
    )
    parser.add_argument("--start-date", type=str, help="GEE başlangıç tarihi (YYYY-AA-GG).")
    parser.add_argument("--end-date", type=str, help="GEE bitiş tarihi (YYYY-AA-GG).")
    parser.add_argument("--before-start", type=str, help="Değişim analizi için eski dönem başlangıcı.")
    parser.add_argument("--before-end", type=str, help="Değişim analizi için eski dönem bitişi.")
    parser.add_argument("--max-cloud", type=float, default=20.0, help="GEE maksimum bulut oranı (%%).")
    parser.add_argument("--scale", type=int, default=10, help="GEE indirme çözünürlüğü (metre).")
    parser.add_argument("--ee-project", type=str, help="Opsiyonel Google Cloud / Earth Engine proje ID.")
    parser.add_argument()
        "--ee-key",
        type=Path,
        help="Opsiyonel Google Earth Engine Service Account JSON anahtar dosyası yolu.",
    )

    parser.add_argument("--red", type=Path, help="Kırmızı (Red / Sentinel-2 B04) GeoTIFF yolu.")
    parser.add_argument("--nir", type=Path, help="Yakın Kızılötesi (NIR / Sentinel-2 B08) GeoTIFF yolu.")
    parser.add_argument("--green", type=Path, help="Yeşil (Green / Sentinel-2 B03) GeoTIFF yolu.")
    parser.add_argument("--swir", type=Path, help="SWIR (Sentinel-2 B11) GeoTIFF yolu.")
    parser.add_argument("--red-before", type=Path, help="Değişim analizi için eski tarihli Red GeoTIFF.")
    parser.add_argument("--nir-before", type=Path, help="Değişim analizi için eski tarihli NIR GeoTIFF.")
    parser.add_argument("--aoi", type=Path, help="Analiz alanını kırpmak için GeoJSON dosyası.")
    parser.add_argument(
        "--change-threshold",
        type=float,
        default=0.15,
        help="Anlamlı NDVI değişimi için eşik değeri (varsayılan: 0.15).",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=Path("output_analysis"),
        help="Çıktı dosyalarının kaydedileceği klasör.",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    out_dir: Path = args.out_dir
    out_dir.mkdir(parents=True, exist_ok=True)

    green = None
    swir = None
    red_before = None
    nir_before = None

    if args.demo:
        scene = generate_demo_scene()
        red = scene["red"]
        nir = scene["nir"]
        green = scene["green"]
        swir = scene["swir"]
        red_before = scene["red_before"]
        nir_before = scene["nir_before"]
        pixel_area_m2 = scene["pixel_area_m2"]
        title = "Demo Uydu Harita Analizi (Sentetik Sentinel-2)"
    elif args.gee:
        if not args.bbox or not args.start_date or not args.end_date:
            raise SystemExit(
                "GEE modu için --bbox, --start-date ve --end-date parametreleri zorunludur."
            )
        bbox = tuple(args.bbox)
        bands = fetch_sentinel2_gee(
            bbox=bbox,
            start_date=args.start_date,
            end_date=args.end_date,
            out_dir=out_dir / "gee_bands",
            max_cloud=args.max_cloud,
            scale=args.scale,
            project=args.ee_project,
            service_account_info=args.ee_key,
            prefix="after",
        )
        red, pixel_area_m2 = load_band(bands["red"], args.aoi)
        nir, _ = load_band(bands["nir"], args.aoi)
        green, _ = load_band(bands["green"], args.aoi)
        swir, _ = load_band(bands["swir"], args.aoi)

        if args.before_start and args.before_end:
            bands_before = fetch_sentinel2_gee(
                bbox=bbox,
                start_date=args.before_start,
                end_date=args.before_end,
                out_dir=out_dir / "gee_bands",
                max_cloud=args.max_cloud,
                scale=args.scale,
                project=args.ee_project,
                service_account_info=args.ee_key,
                prefix="before",
            )
            red_before, _ = load_band(bands_before["red"], args.aoi)
            nir_before, _ = load_band(bands_before["nir"], args.aoi)

        title = f"Sentinel-2 Analizi ({args.start_date} – {args.end_date})"
    else:
        if args.red is None or args.nir is None:
            raise SystemExit(
                "Gerçek veri analizi için --red ve --nir (veya --gee / --demo) gereklidir."
            )
        red, pixel_area_m2 = load_band(args.red, args.aoi)
        nir, _ = load_band(args.nir, args.aoi)
        if args.green is not None:
            green, _ = load_band(args.green, args.aoi)
        if args.swir is not None:
            swir, _ = load_band(args.swir, args.aoi)
        if args.red_before is not None and args.nir_before is not None:
            red_before, _ = load_band(args.red_before, args.aoi)
            nir_before, _ = load_band(args.nir_before, args.aoi)
        title = "Geo Uydu Harita Analizi"

    result = run_analysis(
        red=red,
        nir=nir,
        pixel_area_m2=pixel_area_m2,
        green=green,
        swir=swir,
        red_before=red_before,
        nir_before=nir_before,
        change_threshold=args.change_threshold,
    )

    png_path = out_dir / "satellite_analysis.png"
    json_path = out_dir / "analysis_report.json"

    save_visualization(
        png_path,
        result["ndvi"],
        result["classes"],
        ndwi=result["ndwi"],
        diff=result["diff"],
        title=title,
    )
    json_path.write_text(
        json.dumps(result["report"], ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    print(f"Görsel kaydedildi : {png_path}")
    print(f"Rapor kaydedildi  : {json_path}")
    print(json.dumps(result["report"], ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
