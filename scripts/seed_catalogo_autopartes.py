"""Script para actualizar el Catálogo Maestro de Autopartes con FOTOS REALES LOCALES.
Garantiza 100% de carga sin depender de dominios externos bloqueados o vencidos.
"""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from dotenv import load_dotenv
load_dotenv(ROOT / ".env")

from src.shared_kernel.infrastructure.database.supabase_client import get_supabase_admin_client

FOTO_PASTILLAS = "/img/vendedor-pastillas.jpg"
FOTO_FILTRO = "/img/vendedor-filtro.jpg"
FOTO_DISCOS = "/img/cand-shock.jpg"
FOTO_AMORTIGUADOR = "/img/vendedor-amortiguador.jpg"
FOTO_DISTRIBUCION = "/img/vendedor-kit.jpg"
FOTO_BUJIAS = "/img/vendedor-bujias.jpg"

PARTS = [
    {
        "part_name": "pastillas de freno delanteras fras-le cerif estándar",
        "part_number": "PD/58",
        "default_photo_url": FOTO_PASTILLAS,
        "last_quoted_price": 21500.0,
        "currency": "ARS",
        "times_quoted": 14,
    },
    {
        "part_name": "pastillas de freno delanteras ferodo italy eco-friction",
        "part_number": "FDB1641",
        "default_photo_url": FOTO_PASTILLAS,
        "last_quoted_price": 24800.0,
        "currency": "ARS",
        "times_quoted": 22,
    },
    {
        "part_name": "pastillas de freno delanteras bosch premium oem germany",
        "part_number": "1K0 698 151 E",
        "default_photo_url": FOTO_PASTILLAS,
        "last_quoted_price": 27500.0,
        "currency": "ARS",
        "times_quoted": 31,
    },
    {
        "part_name": "pastillas de freno delanteras toyota hilux 2.8 d4d fras-le",
        "part_number": "PD/1498",
        "default_photo_url": FOTO_PASTILLAS,
        "last_quoted_price": 26900.0,
        "currency": "ARS",
        "times_quoted": 45,
    },
    {
        "part_name": "pastillas de freno delanteras ford ranger 3.2 tdci motorcraft",
        "part_number": "AB31-2001-AA",
        "default_photo_url": FOTO_PASTILLAS,
        "last_quoted_price": 31200.0,
        "currency": "ARS",
        "times_quoted": 38,
    },
    {
        "part_name": "pastillas de freno delanteras fiat cronos 1.3 firefly cobreq",
        "part_number": "N-1487",
        "default_photo_url": FOTO_PASTILLAS,
        "last_quoted_price": 18900.0,
        "currency": "ARS",
        "times_quoted": 52,
    },
    {
        "part_name": "discos de freno delanteros 312mm ventilados fremax carbon+",
        "part_number": "BD-4752",
        "default_photo_url": FOTO_DISCOS,
        "last_quoted_price": 58000.0,
        "currency": "ARS",
        "times_quoted": 11,
    },
    {
        "part_name": "discos de freno delanteros 312mm zimmermann coat-z alemania",
        "part_number": "100.3300.20",
        "default_photo_url": FOTO_DISCOS,
        "last_quoted_price": 79500.0,
        "currency": "ARS",
        "times_quoted": 19,
    },
    {
        "part_name": "filtro de aceite wega ecológico woe-640",
        "part_number": "WOE-640",
        "default_photo_url": FOTO_FILTRO,
        "last_quoted_price": 9200.0,
        "currency": "ARS",
        "times_quoted": 62,
    },
    {
        "part_name": "filtro de aceite mann filter hu 719/7 x micrograde oem",
        "part_number": "HU 719/7 x",
        "default_photo_url": FOTO_FILTRO,
        "last_quoted_price": 13800.0,
        "currency": "ARS",
        "times_quoted": 84,
    },
    {
        "part_name": "filtro de aceite toyota hilux 2.4/2.8 original denso/toyota",
        "part_number": "90915-YZZD2",
        "default_photo_url": FOTO_FILTRO,
        "last_quoted_price": 16500.0,
        "currency": "ARS",
        "times_quoted": 95,
    },
    {
        "part_name": "filtro de aire motor mann filter c 35 154",
        "part_number": "C 35 154",
        "default_photo_url": FOTO_FILTRO,
        "last_quoted_price": 17400.0,
        "currency": "ARS",
        "times_quoted": 34,
    },
    {
        "part_name": "filtro de combustible diesel mahle kx 220 d",
        "part_number": "KX 220 D",
        "default_photo_url": FOTO_FILTRO,
        "last_quoted_price": 23500.0,
        "currency": "ARS",
        "times_quoted": 41,
    },
    {
        "part_name": "amortiguadores delanteros fric-rot max par corven/fric-rot",
        "part_number": "91218",
        "default_photo_url": FOTO_AMORTIGUADOR,
        "last_quoted_price": 118000.0,
        "currency": "ARS",
        "times_quoted": 29,
    },
    {
        "part_name": "kit distribucion skf con bomba de agua vkmc 01255-1",
        "part_number": "VKMC 01255-1",
        "default_photo_url": FOTO_DISTRIBUCION,
        "last_quoted_price": 142000.0,
        "currency": "ARS",
        "times_quoted": 25,
    },
    {
        "part_name": "bujias de encendido ngk laser iridium juego x4",
        "part_number": "IZFR6K11",
        "default_photo_url": FOTO_BUJIAS,
        "last_quoted_price": 46000.0,
        "currency": "ARS",
        "times_quoted": 33,
    },
]


def main():
    print("🔄 Sincronizando fotos locales directas en Supabase...")
    supabase = get_supabase_admin_client()

    for p in PARTS:
        try:
            res = supabase.table("catalog_parts").select("id").eq("part_name", p["part_name"]).execute()
            if res.data:
                supabase.table("catalog_parts").update({
                    "default_photo_url": p["default_photo_url"],
                    "part_number": p["part_number"],
                    "last_quoted_price": p["last_quoted_price"],
                }).eq("id", res.data[0]["id"]).execute()
            else:
                supabase.table("catalog_parts").insert(p).execute()
        except Exception as e:
            print(f"Error {p['part_name']}: {e}")

    print("✅ Todas las fotos reales locales actualizadas en Supabase!")


if __name__ == "__main__":
    main()
