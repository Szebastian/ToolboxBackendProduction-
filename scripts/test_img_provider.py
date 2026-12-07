import httpx
import re

def search_real_part_photo(query: str):
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    }
    with httpx.Client(headers=headers, timeout=6.0, follow_redirects=True) as client:
        # 1. Obtener token VQD de DuckDuckGo
        res = client.get("https://duckduckgo.com/", params={"q": f"{query} repuesto autoparte"})
        match = re.search(r'vqd=([0-9-]+)&', res.text) or re.search(r'vqd=["\']([0-9-]+)["\']', res.text)
        if not match:
            # Buscar en headers
            vqd = res.headers.get("x-vqd-4")
        else:
            vqd = match.group(1)
            
        if not vqd:
            print("No vqd found, headers:", dict(res.headers))
            return None
            
        # 2. Consultar endpoint de imágenes
        img_res = client.get(
            "https://duckduckgo.com/i.js",
            params={"l": "es-ar", "o": "json", "q": f"{query} repuesto auto", "vqd": vqd, "f": ",,,", "p": "1"}
        )
        if img_res.status_code == 200:
            results = img_res.json().get("results", [])
            print(f"Fotos encontradas para '{query}': {len(results)}")
            for i in results[:3]:
                print("-", i.get("title")[:40], "->", i.get("image"))
            return results[0].get("image") if results else None
        else:
            print("Error img_res:", img_res.status_code)
            return None

if __name__ == "__main__":
    search_real_part_photo("pastillas de freno passat")
    search_real_part_photo("filtro de aceite hilux")
    search_real_part_photo("amortiguador delantero gol")
