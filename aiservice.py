from LLMservice import call_llm


def analyze_text(text: str) -> str:
    if not text.strip():
        raise ValueError(
            "Analiz edilecek metin boş olamaz."
        )

    prompt = f"""
Aşağıdaki PDF metnini Türkçe olarak analiz et.

Cevabını açık, düzenli ve kolay okunabilir şekilde hazırla.

Şu başlıkları kullan:

1. ANA KONU
Belgenin temel konusunu kısa şekilde açıkla.

2. ÖNEMLİ KAVRAMLAR
Belgedeki önemli kavramları ve kısa açıklamalarını yaz.

3. AYRINTILI ÖZET
Belgenin anlaşılır ve kapsamlı bir özetini hazırla.

4. SINAVDA ÇIKABİLECEK NOKTALAR
Özellikle öğrenilmesi veya ezberlenmesi gereken noktaları yaz.

5. ÇALIŞMA SORULARI
Belge hakkında beş adet çalışma sorusu hazırla.

6. ZORLUK SEVİYESİ
Kolay, orta veya zor olarak değerlendir ve kısa gerekçe yaz.

7. TAHMİNİ ÇALIŞMA SÜRESİ
Bu içeriğin öğrenilmesi için tahmini bir çalışma süresi öner.

PDF metni:
{text}
"""

    analysis = call_llm(
        messages=[
            {"role": "system", "content": "Türkçe belge analizi yapan bir eğitim uzmanısın."},
            {"role": "user", "content": prompt},
        ],
        temperature=0.2,
        max_tokens=1800,
    )

    if not analysis or not analysis.strip():
        raise ValueError(
            "Yapay zekâ boş bir analiz sonucu döndürdü."
        )

    return analysis
